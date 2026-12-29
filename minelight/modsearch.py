"""模组搜索与下载：走 Modrinth 公开 API（免 API Key，官方源）。

只做三件事：
1. 按关键词 + 游戏版本 + 加载器搜索模组；
2. 挑出与当前版本兼容的那一版 jar；
3. 把 jar（连同必需的前置模组）下载进 mods 目录。
"""

from __future__ import annotations

import json
import os
import threading
import urllib.parse

from . import net
from . import mods

API = "https://api.modrinth.com/v2"
UA = "MineLight/2.0.6 (self-built Minecraft launcher; local use)"

# Modrinth 的加载器名（categories 里用这一套）
LOADERS = ("fabric", "forge", "neoforge", "quilt")
# 搜索排序：这几项能直接当 index 传给接口
SORTS = ("relevance", "downloads", "updated", "newest", "follows")
_MAX_DEPENDENCY_DEPTH = 3


def _fetch(url: str, cancel: threading.Event | None = None):
    # api.modrinth.com 在国内偶尔会在「连上了但不回数据」上卡住几十秒，
    # 与其干等 40 秒一次，不如缩短单次超时、多试几次
    text = net.fetch_text(url, source="official", cancel=cancel,
                          retries=3, timeout=20)
    try:
        return json.loads(text)
    except ValueError as error:
        raise net.DownloadError(f"接口返回的不是 JSON：{error}") from error


def _facets(mc_version: str | None, loader: str | None,
            category: str | None = None, project_type: str = "mod") -> str:
    groups = [[f"project_type:{project_type or 'mod'}"]]
    if mc_version:
        groups.append([f"versions:{mc_version}"])
    if loader and loader != "any":
        groups.append([f"categories:{loader}"])
    if category:
        groups.append([f"categories:{category}"])
    return json.dumps(groups, separators=(",", ":"))


def search(query: str, mc_version: str | None = None, loader: str | None = None,
           limit: int = 20, offset: int = 0, sort: str = "relevance",
           category: str | None = None, project_type: str = "mod",
           cancel: threading.Event | None = None) -> dict:
    """搜模组（project_type="mod"）或整合包（project_type="modpack"）。

    返回 {"total": int, "hits": [...]}。hits 已整理成扁平结构。
    sort 取 relevance / downloads / updated / newest / follows；没给关键词时
    relevance 自动退化成 downloads（不然搜出来的顺序没意义）。
    """
    index = sort if sort in SORTS else "relevance"
    if index == "relevance" and not query:
        index = "downloads"
    params = {
        "query": query or "",
        "limit": int(limit),
        "offset": int(offset),
        "index": index,
    }
    if mc_version or (loader and loader != "any") or category or project_type != "mod":
        params["facets"] = _facets(mc_version, loader, category, project_type)
    data = _fetch(API + "/search?" + urllib.parse.urlencode(params), cancel=cancel)
    hits = []
    for item in data.get("hits") or []:
        categories = [str(one).lower() for one in (item.get("categories") or [])]
        hits.append({
            "project_id": item.get("project_id") or item.get("slug") or "",
            "slug": item.get("slug") or "",
            "title": item.get("title") or "",
            "description": item.get("description") or "",
            "author": item.get("author") or "",
            "downloads": int(item.get("downloads") or 0),
            "updated": (item.get("date_modified") or "")[:10],
            "icon": item.get("icon_url") or "",
            "loaders": [one for one in categories if one in LOADERS],
            "game_versions": list(item.get("versions") or []),
            "project_type": project_type,
        })
    return {"total": int(data.get("total_hits") or 0), "hits": hits}


def search_packs(query: str, mc_version: str | None = None, limit: int = 20,
                 offset: int = 0, sort: str = "downloads",
                 cancel: threading.Event | None = None) -> dict:
    """搜整合包：只按游戏版本过滤，加载器不限（整合包自带加载器）。"""
    return search(query, mc_version, None, limit, offset, sort,
                  project_type="modpack", cancel=cancel)


def versions(project_id: str, mc_version: str | None = None, loader: str | None = None,
             cancel: threading.Event | None = None) -> list[dict]:
    """列出某个模组项目的所有版本文件。"""
    params = {}
    if loader and loader != "any":
        params["loaders"] = json.dumps([loader])
    if mc_version:
        params["game_versions"] = json.dumps([mc_version])
    url = f"{API}/project/{project_id}/version"
    if params:
        url += "?" + urllib.parse.urlencode(params)
    data = _fetch(url, cancel=cancel)
    return data if isinstance(data, list) else []


def pick_version(items: list[dict]) -> dict | None:
    """优先 featured，其次第一个。"""
    if not items:
        return None
    for item in items:
        if item.get("featured"):
            return item
    return items[0]


def _primary_file(version: dict) -> dict | None:
    files = version.get("files") or []
    for item in files:
        if item.get("primary"):
            return item
    return files[0] if files else None


def plan(project_id: str, mc_version: str | None, loader: str | None,
         with_required: bool = True, cancel: threading.Event | None = None) -> list[dict]:
    """算出要下载的文件清单（含必需前置模组，最多三层，去重）。

    返回 [{"project_id","title","filename","url","sha1","size","reason"}]
    """
    queue: list[tuple[str, int, str]] = [(project_id, 0, "主模组")]
    seen: set[str] = set()
    result: list[dict] = []
    while queue:
        current, depth, reason = queue.pop(0)
        if current in seen or not current:
            continue
        seen.add(current)
        chosen = pick_version(versions(current, mc_version, loader, cancel=cancel))
        if not chosen:
            if depth == 0:
                raise net.DownloadError(f"{current} 没有适配 {mc_version or '当前版本'} 的 {loader or ''} 版本")
            continue
        file_info = _primary_file(chosen)
        if not file_info:
            if depth == 0:
                raise net.DownloadError(f"{chosen.get('name') or current} 没有可下载的文件")
            continue
        result.append({
            "project_id": current,
            "title": chosen.get("name") or file_info.get("filename") or current,
            "filename": file_info.get("filename") or "",
            "url": file_info.get("url") or "",
            "sha1": (file_info.get("hashes") or {}).get("sha1") or "",
            "size": int(file_info.get("size") or 0),
            "reason": reason,
        })
        if not with_required or depth >= _MAX_DEPENDENCY_DEPTH:
            continue
        for dep in chosen.get("dependencies") or []:
            if dep.get("dependency_type") != "required":
                continue
            dep_project = dep.get("project_id")
            if dep_project:
                queue.append((dep_project, depth + 1, dep.get("file_name") or "前置"))

    # 同名文件只保留一个，避免重复写
    unique: list[dict] = []
    names: set[str] = set()
    for item in result:
        name = item["filename"].lower()
        if not name or name in names:
            continue
        names.add(name)
        unique.append(item)
    return unique


def _pack_entry(item: dict) -> dict:
    """把一个 Modrinth 版本对象整理成详情页要用的扁平结构。"""
    info = _primary_file(item) or {}
    return {
        "version_id": item.get("id") or "",
        "version_name": item.get("name") or info.get("filename") or "",
        "version_number": item.get("version_number") or "",
        "mc_versions": list(item.get("game_versions") or []),
        "loaders": [str(one).lower() for one in (item.get("loaders") or [])],
        "channel": item.get("version_type") or "",
        "date": (item.get("date_published") or "")[:10],
        "downloads": int(item.get("downloads") or 0),
        "featured": bool(item.get("featured")),
        "filename": info.get("filename") or "pack.mrpack",
        "url": info.get("url") or "",
        "sha1": (info.get("hashes") or {}).get("sha1") or "",
        "size": int(info.get("size") or 0),
        "has_file": bool(info.get("url")),
    }


def pack_versions(project_id: str, mc_version: str | None = None,
                  cancel: threading.Event | None = None) -> list[dict]:
    """列出整合包的所有版本文件（详情页的「可选版本」下拉用它）。

    先按游戏版本过滤；没有匹配的就退回全部版本，让用户自己挑。
    """
    items = versions(project_id, mc_version, None, cancel=cancel)
    if not items:
        items = versions(project_id, None, None, cancel=cancel)
    entries = [_pack_entry(item) for item in items if _primary_file(item)]
    return entries


def plan_pack_item(item: dict) -> dict:
    """把详情页选中的那一条版本（pack_versions 的返回值）转成下载计划。"""
    if not item.get("url"):
        raise net.DownloadError(f"{item.get('version_name') or '这个版本'} 没有可下载的文件")
    return {
        "version_name": item.get("version_name") or "",
        "version_number": item.get("version_number") or "",
        "mc_versions": list(item.get("mc_versions") or []),
        "loaders": list(item.get("loaders") or []),
        "filename": item.get("filename") or "pack.mrpack",
        "url": item.get("url") or "",
        "sha1": item.get("sha1") or "",
        "size": int(item.get("size") or 0),
    }


def latest_pack(project_id: str, mc_version: str | None = None,
                loader: str | None = None, cancel: threading.Event | None = None,
                exclude_id: str = "") -> dict | None:
    """整合包最新版本（更新检查用）。按发布日期排序，最新的排第一。"""
    items = versions(project_id, mc_version, loader, cancel=cancel)
    if not items and mc_version:
        items = versions(project_id, None, loader, cancel=cancel)
    entries = [_pack_entry(item) for item in items if _primary_file(item)]
    entries.sort(key=lambda one: (one.get("date") or ""), reverse=True)
    for entry in entries:
        if entry.get("version_id") and entry["version_id"] == exclude_id:
            continue
        return entry
    return entries[0] if entries else None


def plan_pack(project_id: str, mc_version: str | None = None,
              cancel: threading.Event | None = None,
              version: dict | None = None) -> dict:
    """挑一个整合包版本文件（.mrpack）。给了 version 就用它，否则挑最新/匹配的。"""
    if version:
        return plan_pack_item(version)
    entries = pack_versions(project_id, mc_version, cancel)
    if not entries:
        raise net.DownloadError("这个整合包没有可下载的版本")
    for entry in entries:
        if entry.get("featured"):
            return plan_pack_item(entry)
    return plan_pack_item(entries[0])


def download(items: list[dict], game_dir: str, cancel: threading.Event | None = None,
             on_progress=None) -> tuple[list[str], list[str], list[str]]:
    """把清单里的文件下载进 mods 目录，返回 (新装, 同名覆盖, 顶掉的旧版本)。

    第 3 个返回值是「同一个模组的旧 jar」：同一个 modId 已经有别的文件名在 mods 里时，
    先删掉旧的再放新的，否则 NeoForge / Fabric 会因为重复 modId 直接拒绝启动。
    """
    folder = mods.ensure_mods_dir(game_dir)
    added: list[str] = []
    replaced: list[str] = []
    removed: list[str] = []

    # 先给现有 jar 建「modId -> 文件名」索引，一次扫描，后面直接查表
    by_mod: dict[str, list[str]] = {}
    try:
        existing = sorted(os.listdir(folder), key=str.lower)
    except OSError:
        existing = []
    for name in existing:
        if not mods.is_mod_file(name):
            continue
        try:
            mod_id = mods.read_meta(os.path.join(folder, name)).get("mod_id") or ""
        except Exception:  # noqa: BLE001 - 单个坏 jar 不影响整体
            mod_id = ""
        if mod_id:
            by_mod.setdefault(mod_id, []).append(name)

    total = len(items)
    for position, item in enumerate(items, start=1):
        filename = os.path.basename(str(item.get("filename") or "").replace("\\", "/"))
        if not filename or filename in (".", "..") or not filename.lower().endswith(".jar"):
            # 接口偶尔会给出空文件名/怪文件名，别让它指向 mods 目录本身
            continue
        target = os.path.join(folder, filename)
        existed = os.path.exists(target)
        net.download_file(item["url"], target, sha1=item.get("sha1") or None,
                          size=item.get("size") or None, source="official",
                          cancel=cancel)
        try:
            new_id = mods.read_meta(target).get("mod_id") or ""
        except Exception:  # noqa: BLE001
            new_id = ""
        if new_id:
            for other in by_mod.get(new_id, []):
                if other == filename:
                    continue
                other_path = os.path.join(folder, other)
                if not os.path.exists(other_path):
                    continue
                try:
                    os.remove(other_path)
                    removed.append(other)
                except OSError:
                    pass
            by_mod[new_id] = [filename]
        (replaced if existed else added).append(filename)
        if on_progress is not None:
            on_progress(position, total, filename)
    return added, replaced, removed


# ------------------------------------------------------------ 资源包 / 光影
ASSET_DIRS = {"resourcepack": "resourcepacks", "shader": "shaderpacks"}


def search_assets(query: str, mc_version: str | None = None, limit: int = 20,
                  offset: int = 0, sort: str = "downloads", category: str | None = None,
                  project_type: str = "resourcepack",
                  cancel: threading.Event | None = None) -> dict:
    """搜资源包（project_type="resourcepack"）或光影（"shader"）。

    这两类不带加载器，界面上的加载器下拉不参与筛选。
    """
    return search(query, mc_version, None, limit, offset, sort, category=category,
                  project_type=project_type, cancel=cancel)


def plan_asset(project_id: str, mc_version: str | None = None, project_type: str = "resourcepack",
               cancel: threading.Event | None = None) -> list[dict]:
    """算出要下载的文件（资源包 / 光影没有前置，只有一个文件）。

    先按游戏版本筛，筛不到就退回全部版本——很多光影 / 资源包的手续版本号写得宽，
    严格筛会把能用的也筛掉。
    """
    label = "光影" if project_type == "shader" else "资源包"
    items = versions(project_id, mc_version, None, cancel=cancel)
    if not items and mc_version:
        items = versions(project_id, None, None, cancel=cancel)
    chosen = pick_version(items)
    if not chosen:
        raise net.DownloadError(f"这个{label}没有可下载的版本")
    file_info = _primary_file(chosen)
    if not file_info or not file_info.get("url"):
        raise net.DownloadError(f"{chosen.get('name') or project_id} 没有可下载的文件")
    return [{
        "project_id": project_id,
        "title": chosen.get("name") or file_info.get("filename") or project_id,
        "filename": file_info.get("filename") or "",
        "url": file_info.get("url") or "",
        "sha1": (file_info.get("hashes") or {}).get("sha1") or "",
        "size": int(file_info.get("size") or 0),
        "reason": label,
    }]


def download_assets(items: list[dict], game_dir: str, project_type: str = "resourcepack",
                    cancel: threading.Event | None = None,
                    on_progress=None) -> tuple[list[str], list[str]]:
    """把资源包 / 光影放进 resourcepacks / shaderpacks，返回 (新装, 覆盖)。"""
    folder_name = ASSET_DIRS.get(project_type, "resourcepacks")
    folder = os.path.join(game_dir, folder_name)
    os.makedirs(folder, exist_ok=True)
    added: list[str] = []
    replaced: list[str] = []
    total = len(items)
    for position, item in enumerate(items, start=1):
        filename = os.path.basename(str(item.get("filename") or "").replace("\\", "/"))
        if not filename or filename in (".", ".."):
            continue
        target = os.path.join(folder, filename)
        existed = os.path.exists(target)
        net.download_file(item["url"], target, sha1=item.get("sha1") or None,
                          size=item.get("size") or None, source="official", cancel=cancel)
        (replaced if existed else added).append(filename)
        if on_progress is not None:
            on_progress(position, total, filename)
    return added, replaced
