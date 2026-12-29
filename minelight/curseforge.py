"""CurseForge 整合包的文件解析与下载。

CurseForge 的 manifest.json 只给 projectID / fileID，正规接口要私有 API Key。
这里走社区公开的 cfwidget 站拿「文件 id → 文件名」，再拼官方 CDN 直链：
    https://edge.forgecdn.net/files/<id 前 4 位>/<id 后 3 位>/<文件名>
链路实测可用；查不到的老文件会被记成「缺失」，安装完提示用户手动补。
"""

from __future__ import annotations

import json
import os
import threading
import time
import urllib.parse
from concurrent.futures import ThreadPoolExecutor, as_completed

from . import net

WIDGET_URL = "https://api.cfwidget.com/{project_id}"
CDN_HOST = "https://edge.forgecdn.net/files/{head}/{tail}/{name}"
CACHE_TTL = 12 * 3600  # 12 小时内的缓存直接复用
_MAX_CACHE_FILES = 400


def _cache_path(cache_dir: str, project_id: str) -> str:
    return os.path.join(cache_dir, f"{project_id}.json")


def _read_cache(path: str, ttl: int = CACHE_TTL) -> dict | None:
    try:
        if time.time() - os.path.getmtime(path) > ttl:
            return None
        with open(path, "r", encoding="utf-8") as handle:
            data = json.load(handle)
        return data if isinstance(data, dict) else None
    except (OSError, ValueError):
        return None


def project_data(project_id: str, cache_dir: str, cancel=None,
                 force: bool = False) -> dict:
    """拿一个 CurseForge 项目的文件列表（带本地缓存）。"""
    os.makedirs(cache_dir, exist_ok=True)
    path = _cache_path(cache_dir, str(project_id))
    if not force:
        cached = _read_cache(path)
        if cached:
            return cached
    data = net.fetch_json(WIDGET_URL.format(project_id=project_id),
                          headers={"Accept": "application/json"}, retries=3,
                          timeout=60, cancel=cancel)
    if not isinstance(data, dict) or "files" not in data:
        raise net.DownloadError(f"CurseForge 项目 {project_id} 没有返回文件列表")
    try:
        features = data.get("files") or []
        data["files"] = features
        if len(json.dumps(features, ensure_ascii=False).encode("utf-8")) > 6 * 1024 * 1024:
            data["files"] = features[:6000]
        with open(path, "w", encoding="utf-8") as handle:
            json.dump(data, handle, ensure_ascii=False)
    except OSError:
        pass
    _trim_cache(cache_dir)
    return data


def _trim_cache(cache_dir: str) -> None:
    try:
        entries = [os.path.join(cache_dir, name) for name in os.listdir(cache_dir)
                   if name.endswith(".json")]
        if len(entries) <= _MAX_CACHE_FILES:
            return
        entries.sort(key=os.path.getmtime)
        for path in entries[:len(entries) - _MAX_CACHE_FILES]:
            os.remove(path)
    except OSError:
        pass


def cdn_url(file_id, name: str) -> str:
    head = str(file_id)[:4]
    tail = str(file_id)[4:]
    return CDN_HOST.format(head=head, tail=tail, name=urllib.parse.quote(name))


def _find_file(data: dict, file_id) -> dict | None:
    wanted = str(file_id)
    for item in data.get("files") or []:
        if str(item.get("id")) == wanted:
            return item
    return None


def resolve_file(project_id: str, file_id, cache_dir: str, cancel=None) -> dict | None:
    """projectID + fileID → {name, url, size}；查不到返回 None。"""
    data = project_data(str(project_id), cache_dir, cancel)
    entry = _find_file(data, file_id)
    if entry is None:
        # 可能是缓存太旧，强制重取一次
        data = project_data(str(project_id), cache_dir, cancel, force=True)
        entry = _find_file(data, file_id)
    if entry is None:
        return None
    name = os.path.basename(str(entry.get("name") or ""))
    if not name:
        return None
    return {"project_id": str(project_id), "file_id": str(file_id), "name": name,
            "url": cdn_url(file_id, name), "size": int(entry.get("filesize") or 0)}


def resolve_many(pairs, cache_dir: str, cancel=None, on_progress=None,
                 workers: int = 4) -> tuple[list[dict], list[tuple[str, str]]]:
    """把 (projectID, fileID) 列表解析成可下载条目，返回 (找到的, 找不到的)。"""
    pairs = list(pairs)
    total = len(pairs)
    found: list[dict] = []
    missing: list[tuple[str, str]] = []
    done = {"n": 0}
    lock = threading.Lock()
    # 同一个项目只拉一次文件表，靠请求合并省时间
    project_locks: dict[str, threading.Lock] = {}

    def worker(pair) -> dict | None:
        project_id, file_id = str(pair[0]), str(pair[1])
        with lock:
            gate = project_locks.setdefault(project_id, threading.Lock())
        with gate:
            try:
                return resolve_file(project_id, file_id, cache_dir, cancel)
            except Exception:  # noqa: BLE001 - 单个项目失败不能拖垮整包
                return None

    with ThreadPoolExecutor(max_workers=max(1, workers)) as pool:
        futures = {pool.submit(worker, pair): pair for pair in pairs}
        for future in as_completed(futures):
            pair = futures[future]
            try:
                item = future.result()
            except Exception:  # noqa: BLE001
                item = None
            if item:
                found.append(item)
            else:
                missing.append((str(pair[0]), str(pair[1])))
            with lock:
                done["n"] += 1
                count = done["n"]
            if on_progress is not None:
                on_progress(count, total, (item or {}).get("name") or f"项目 {pair[0]}")
    return found, missing


def download_all(items: list[dict], dest_dir: str, cache_dir: str, cancel=None,
                 on_progress=None, log=None, workers: int = 6,
                 source: str = "official") -> tuple[list[str], list[str]]:
    """把解析好的文件下载进 mods 目录，返回 (成功, 失败文件名)。"""
    say = log or (lambda *args, **kwargs: None)
    os.makedirs(dest_dir, exist_ok=True)
    # 不同项目的文件可能同名；同名同时写一个目标会互相踩，先按文件名去重
    unique: list[dict] = []
    seen: set[str] = set()
    for item in items:
        name = str(item.get("name") or "")
        if not name or name in seen:
            continue
        seen.add(name)
        unique.append(item)
    items = unique
    total = len(items)
    ok: list[str] = []
    bad: list[str] = []
    done = {"n": 0}
    lock = threading.Lock()

    def worker(item: dict) -> None:
        target = os.path.join(dest_dir, item["name"])
        if item.get("size") and os.path.exists(target) \
                and os.path.getsize(target) == item["size"]:
            # 已存在就直接算成功，不要把名字塞进 ok，外层 future.result() 成功后还会再加一次
            return
        net.download_file(item["url"], target, size=item.get("size") or None,
                          source=source, cancel=cancel, retries=4)

    with ThreadPoolExecutor(max_workers=max(1, workers)) as pool:
        futures = {pool.submit(worker, item): item for item in items}
        for future in as_completed(futures):
            item = futures[future]
            with lock:
                done["n"] += 1
                count = done["n"]
            try:
                future.result()
                with lock:
                    ok.append(item["name"])
            except Exception as error:  # noqa: BLE001
                with lock:
                    bad.append(item["name"])
                say(f"这个文件没下来：{item['name']}（{error}）")
            if on_progress is not None:
                on_progress(count, total, item["name"])
    return ok, bad
