"""模组更新检查（对齐 PCL 的「检查模组更新」）。

做法：把本版本 mods 里的模组读出来（modId / 名称 / 版本），逐个找它在 Modrinth
上的项目，再取该项目适配当前游戏版本 + 加载器的最新文件，跟本地版本比一比。
只做检查，不自动下载；要更新由界面调用 modsearch.plan / download。

找项目按三级来（Modrinth 的 slug 并不总等于 modId，例如 lambdynlights）：
1. 直接按 modId 当 slug 查项目（最快最准）；
2. 用 mod 的显示名搜（"LambDynamicLights"）；
3. 用 modId 搜（会搜出一堆无关的，靠打分只认高度相似的）。
"""

from __future__ import annotations

import re
import threading
import time
import urllib.parse
from concurrent.futures import ThreadPoolExecutor, as_completed

from . import mods, modsearch, net

MAX_MODS = 80          # 一次最多查这么多个，太多了接口扛不住也不必要
MAX_WORKERS = 4        # 同时几个模组一起查（Modrinth 限速 300 次/分钟，4 个很安全）
_RETRY_SLEEP = 1.2
_NUM_RE = re.compile(r"\d+")


def parse_version(text: str) -> tuple[int, ...]:
    """把版本号拆成数字元组："1.20.1-forge-47.1.0" -> (1,20,1,47,1,0)。"""
    if not text:
        return ()
    return tuple(int(one) for one in _NUM_RE.findall(text)[:8])


def compare_versions(left: str, right: str) -> int:
    """返回 -1 / 0 / 1；任一侧没有数字就返回 2 表示「比不了」。"""
    one, two = parse_version(left), parse_version(right)
    if not one or not two:
        return 2
    width = max(len(one), len(two))
    filled_one = one + (0,) * (width - len(one))
    filled_two = two + (0,) * (width - len(two))
    if abs(filled_one[0] - filled_two[0]) > 50:
        # 2001.3.1（FTB 把 MC 版本编进号里）对 1.0.2 这种，比了也没意义
        return 2
    if filled_one == filled_two:
        return 0
    return 1 if filled_one > filled_two else -1


def clean_version(version: str, mc_version: str = "", loader: str = "") -> str:
    """去掉版本号里的加载器和 MC 版本前缀："fabric-1.20.1-1.47.0" -> "1.47.0"。"""
    text = version or ""
    if mc_version:
        text = text.replace(mc_version, "-")
    text = re.sub(r"fabric|forge|neoforge|quilt", "-", text, flags=re.I)
    return text


def _norm(text: str) -> str:
    return re.sub(r"[^a-z0-9]", "", (text or "").lower())


def _match_project(hits: list[dict], mod_id: str, name: str) -> dict | None:
    """在搜索结果里挑「就是这个模组」的那个，挑不到就返回 None（宁可漏报也不认错）。

    打分的做法：slug 完全相同 100，标题完全相同 90，互相包含 60。
    取分最高的那个——只按「包含」先到先得会把 sodium-extra 认成 sodium。
    """
    want_id = _norm(mod_id)
    want_name = _norm(name)
    best = None
    best_score = 0
    for item in hits:
        slug = _norm(item.get("slug") or item.get("project_id") or "")
        title = _norm(item.get("title") or "")
        score = 0
        if want_id and slug == want_id:
            score = 100
        elif want_name and title and title == want_name:
            score = 90
        elif want_id and len(want_id) >= 3 and slug and (
                want_id in slug or (len(slug) >= 3 and slug in want_id)):
            score = 60
        elif want_name and len(want_name) >= 3 and title and want_name in title:
            score = 50
        if score > best_score:
            best, best_score = item, score
    return best


def _retry(func, *args, **kwargs):
    """接口偶尔会「连上了不回数据」，同样的请求再试一次基本都能过。"""
    try:
        return func(*args, **kwargs)
    except net.Cancelled:
        raise
    except Exception:  # noqa: BLE001 - 第一次失败就看第二遍
        time.sleep(_RETRY_SLEEP)
        return func(*args, **kwargs)


def _project_by_slug(mod_id: str, cancel=None) -> dict | None:
    """modId 恰好就是 Modrinth 的 slug 时，一条请求就能拿到项目。"""
    if not mod_id:
        return None
    url = modsearch.API + "/project/" + urllib.parse.quote(mod_id)
    try:
        data = modsearch._fetch(url, cancel=cancel)
    except net.Cancelled:
        raise
    except Exception:  # noqa: BLE001 - 404 是常态（slug 和 modId 不同的模组很多）
        return None
    if not isinstance(data, dict) or not data.get("id"):
        return None
    return {"project_id": data.get("id"), "slug": data.get("slug") or mod_id,
            "title": data.get("title") or mod_id}


def _project_by_search(mod_id: str, name: str, mc_version: str, loader: str,
                       cancel=None) -> dict | None:
    for query in (name, mod_id):
        if not query:
            continue
        try:
            found = _retry(modsearch.search, query, mc_version or None, loader or None,
                           limit=8, cancel=cancel)
        except net.Cancelled:
            raise
        except Exception:  # noqa: BLE001 - 换个关键词再试
            continue
        hit = _match_project(found.get("hits") or [], mod_id, name)
        if hit:
            return {"project_id": hit.get("project_id") or hit.get("slug") or "",
                    "slug": hit.get("slug") or "",
                    "title": hit.get("title") or ""}
    return None


def candidates(game_dir: str) -> list[dict]:
    """mods 里能查更新的模组（同 modId 只留一份，跳过没有 modId 的）。"""
    rows: list[dict] = []
    seen: set[str] = set()
    for item in mods.scan(game_dir):
        if not item.get("enabled", True):
            continue
        mod_id = (item.get("mod_id") or "").strip()
        if not mod_id or mod_id in seen:
            continue
        seen.add(mod_id)
        rows.append(item)
    return rows


def check_one(row: dict, mc_version: str, loader: str, cancel=None) -> dict:
    """查一个模组，把结果写回 row（state / latest / project_id / error）。"""
    mod_id = row.get("mod_id") or ""
    project = _project_by_slug(mod_id, cancel=cancel)
    if project is None and "_" in mod_id:
        project = _project_by_slug(mod_id.replace("_", "-"), cancel=cancel)
    if project is None:
        project = _project_by_search(mod_id, row.get("name") or "", mc_version, loader,
                                     cancel=cancel)
    if project is None:
        row["state"] = "missing"
        return row
    row["project_id"] = project["project_id"]
    items = _retry(modsearch.versions, project["project_id"], mc_version or None,
                   loader or None, cancel=cancel)
    chosen = modsearch.pick_version(items)
    if not chosen:
        # 项目找到了，但没有适配这个游戏版本/加载器的文件：算「查不到能用的版本」
        row["state"] = "missing"
        row["error"] = "没有适配这个版本的文件"
        return row
    row["latest"] = chosen.get("version_number") or chosen.get("name") or ""
    verdict = compare_versions(clean_version(row.get("installed") or "", mc_version, loader),
                               clean_version(row["latest"], mc_version, loader))
    if verdict == -1:
        row["state"] = "update"
    elif verdict == 2:
        row["state"] = "unknown"
    else:
        row["state"] = "latest"
    return row


def check(game_dir: str, mc_version: str, loader: str,
          cancel: threading.Event | None = None, on_item=None,
          on_progress=None, limit: int = MAX_MODS,
          workers: int = MAX_WORKERS) -> list[dict]:
    """并发查更新，返回 [{"file","name","mod_id","installed","latest","project_id","state"}]。

    state: update（有新版本）/ latest / unknown（比不了版本号）/ missing（Modrinth 上没对上）
    一秒钟一个请求太慢（75 个模组要十几分钟），这里开几个线程一起查；
    返回顺序仍按 mods 目录里的顺序，界面上看起来是稳定的。
    on_item(row) 每查完一个回调一次；on_progress(done, total) 报进度。
    """
    rows = candidates(game_dir)[:max(1, int(limit))]
    total = len(rows)
    if not rows:
        return []

    result: list[dict | None] = [None] * total
    counter = {"done": 0}
    lock = threading.Lock()

    def work(position: int, item: dict) -> tuple[int, dict]:
        row = {
            "file": item.get("file") or "",
            "path": item.get("path") or "",
            "name": item.get("name") or item.get("mod_id") or "",
            "mod_id": item.get("mod_id") or "",
            "installed": item.get("version") or "",
            "latest": "",
            "project_id": "",
            "state": "missing",
            "error": "",
        }
        try:
            check_one(row, mc_version, loader, cancel=cancel)
        except net.Cancelled:
            raise
        except Exception as error:  # noqa: BLE001 - 单个模组查不动不影响别的
            row["state"] = "missing"
            row["error"] = str(error)[:160]
        return position, row

    pool = ThreadPoolExecutor(max_workers=max(1, int(workers)))
    try:
        futures = [pool.submit(work, position, item) for position, item in enumerate(rows)]
        for future in as_completed(futures):
            if cancel is not None and cancel.is_set():
                raise net.Cancelled()
            position, row = future.result()
            result[position] = row
            with lock:
                counter["done"] += 1
                done = counter["done"]
            if on_item is not None:
                on_item(row)
            if on_progress is not None:
                on_progress(done, total)
    finally:
        if cancel is not None and cancel.is_set():
            pool.shutdown(wait=False, cancel_futures=True)
        else:
            pool.shutdown(wait=True)
    return [row for row in result if row is not None]


def summarize(rows: list[dict]) -> dict:
    counts = {"update": 0, "latest": 0, "unknown": 0, "missing": 0}
    for row in rows:
        key = row.get("state") or "missing"
        counts[key] = counts.get(key, 0) + 1
    counts["total"] = len(rows)
    return counts