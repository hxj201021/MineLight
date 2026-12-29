"""整合包解析与安装：Modrinth .mrpack 和 CurseForge zip 都装成独立实例。

装出来的实例只有游戏目录是独立的（自己的 mods / config / 存档），
versions / libraries / assets 仍然共用 .minecraft，装十个包也不会重下资源。
"""

from __future__ import annotations

import json
import os
import shutil
import zipfile

from . import curseforge, fabric, forge, instances, net, quilt

LOADER_LABELS = {"fabric": "Fabric", "forge": "Forge", "neoforge": "NeoForge",
                 "quilt": "Quilt", "vanilla": "原版"}
_CF_LOADER_KEYS = {"forge": "forge", "neoforge": "neoforge",
                   "fabric": "fabric", "quilt": "quilt"}
_FORMAT_LABELS = {"modrinth": "Modrinth 整合包", "curseforge": "CurseForge 整合包"}


class PackError(Exception):
    """整合包有问题（格式不对 / 缺少必要信息）。"""


def human_size(size: int) -> str:
    value = float(size or 0)
    for unit in ("B", "KB", "MB", "GB"):
        if value < 1024 or unit == "GB":
            if unit == "B":
                return f"{int(value)} B"
            return f"{value:.1f} {unit}" if value < 100 else f"{value:.0f} {unit}"
        value /= 1024
    return f"{value:.1f} GB"


# ------------------------------------------------------------------ 读描述文件
def _zip_names(path: str) -> list[str]:
    try:
        with zipfile.ZipFile(path) as archive:
            return archive.namelist()
    except (OSError, zipfile.BadZipFile) as error:
        raise PackError(f"打不开这个压缩包：{error}") from error


def _zip_json(path: str, member: str) -> dict:
    try:
        with zipfile.ZipFile(path) as archive:
            raw = archive.read(member).decode("utf-8")
    except KeyError as error:
        raise PackError(f"这个压缩包里没有 {member}") from error
    except (OSError, RuntimeError) as error:
        # RuntimeError：压缩包设了密码或者成员坏了
        raise PackError(f"打不开这个压缩包：{error}") from error
    except zipfile.BadZipFile as error:
        raise PackError(f"打不开这个压缩包：{error}") from error
    try:
        data = json.loads(raw)
    except ValueError as error:
        raise PackError(f"{member} 不是合法 JSON：{error}") from error
    if not isinstance(data, dict):
        raise PackError(f"{member} 的结构不对")
    return data


def detect_format(path: str) -> str | None:
    """认 Modrinth 的 modrinth.index.json 和 CurseForge 的 manifest.json。"""
    if not zipfile.is_zipfile(path):
        return None
    try:
        names = _zip_names(path)
    except PackError:
        return None
    if "modrinth.index.json" in names:
        return "modrinth"
    if "manifest.json" in names:
        try:
            data = _zip_json(path, "manifest.json")
        except PackError:
            return None
        if str(data.get("manifestType") or "") == "minecraftModpack":
            return "curseforge"
    return None


def _describe_modrinth(path: str) -> dict:
    data = _zip_json(path, "modrinth.index.json")
    if not isinstance(data.get("files") or [], list):
        raise PackError("modrinth.index.json 的结构不对")
    deps = data.get("dependencies") or {}
    mc_version = str(deps.get("minecraft") or "").strip()
    loader, loader_version = "vanilla", ""
    for key, name in (("fabric-loader", "fabric"), ("quilt-loader", "quilt"),
                      ("neoforge", "neoforge"), ("forge", "forge")):
        if deps.get(key):
            loader, loader_version = name, str(deps.get(key))
            break
    files = []
    for item in data.get("files") or []:
        if not isinstance(item, dict):
            continue
        env = item.get("env") or {}
        if str(env.get("client") or "").lower() == "unsupported":
            continue
        target = str(item.get("path") or "").replace("\\", "/")
        if not target or target.startswith("/") or ".." in target.split("/"):
            continue
        urls = [str(one) for one in (item.get("downloads") or []) if str(one)]
        if not urls:
            continue
        hashes = item.get("hashes") or {}
        try:
            file_size = int(item.get("fileSize") or 0)
        except (TypeError, ValueError):
            file_size = 0
        files.append({
            "path": target,
            "url": urls[0],
            "urls": urls,
            "sha1": str(hashes.get("sha1") or ""),
            "size": file_size,
        })
    return {
        "format": "modrinth",
        "format_label": _FORMAT_LABELS["modrinth"],
        "name": str(data.get("name") or "").strip() or "整合包",
        "version": str(data.get("versionId") or "").strip(),
        "summary": str(data.get("summary") or "").strip(),
        "author": "",
        "mc_version": mc_version,
        "loader": loader,
        "loader_label": LOADER_LABELS.get(loader, loader),
        "loader_version": loader_version,
        "files": files,
        "cf_files": [],
        "overrides": ["overrides/", "client-overrides/"],
        "file_count": len(files),
        "total_size": sum(item["size"] for item in files),
        "size_known": True,
    }


def _describe_curseforge(path: str) -> dict:
    data = _zip_json(path, "manifest.json")
    mine = data.get("minecraft") or {}
    mc_version = str(mine.get("version") or "").strip()
    loaders = mine.get("modLoaders") or []
    primary = None
    for entry in loaders:
        if entry.get("primary"):
            primary = entry
            break
    if primary is None and loaders:
        primary = loaders[0]
    loader, loader_version = "vanilla", ""
    if primary:
        raw = str(primary.get("id") or "")
        prefix, _, rest = raw.partition("-")
        if prefix in _CF_LOADER_KEYS and rest:
            loader, loader_version = _CF_LOADER_KEYS[prefix], rest
    pairs = []
    for item in data.get("files") or []:
        if not isinstance(item, dict):
            continue
        if item.get("required") is False:
            continue
        project_id = item.get("projectID")
        file_id = item.get("fileID")
        if project_id is None or file_id is None:
            continue
        pairs.append((str(project_id), str(file_id)))
    overrides = str(data.get("overrides") or "overrides").strip("/")
    return {
        "format": "curseforge",
        "format_label": _FORMAT_LABELS["curseforge"],
        "name": str(data.get("name") or "").strip() or "整合包",
        "version": str(data.get("version") or "").strip(),
        "summary": str(data.get("summary") or "").strip(),
        "author": str(data.get("author") or "").strip(),
        "mc_version": mc_version,
        "loader": loader,
        "loader_label": LOADER_LABELS.get(loader, loader),
        "loader_version": loader_version,
        "files": [],
        "cf_files": pairs,
        "overrides": (overrides + "/",) if overrides else (),
        "file_count": len(pairs),
        "total_size": 0,
        "size_known": False,
    }


def describe(path: str) -> dict:
    """读整合包元信息，不落盘。Modrinth 与 CurseForge 两种格式都认。"""
    fmt = detect_format(path)
    if fmt == "modrinth":
        return _describe_modrinth(path)
    if fmt == "curseforge":
        return _describe_curseforge(path)
    raise PackError("这个压缩包不是整合包：既没有 modrinth.index.json，"
                    "也没有 CurseForge 的 manifest.json")


def _safe_extract(archive: zipfile.ZipFile, prefix: str, dest: str) -> int:
    r"""把 overrides/ 之类解到实例目录，拒绝路径穿越，返回解出的文件数。

    条目名里的分隔符不一定是 /：Windows 上的压缩工具（WinRAR、7-Zip、
    资源管理器的「发送到压缩文件夹」）会把 `..\..\evil.txt` 原样存进包里。
    所以不能只按 "/" 切分判断 ".."，必须先统一分隔符，再用
    abspath + commonpath 确认真实落点没跑出 dest。
    """
    root = os.path.abspath(dest)
    count = 0
    for member in archive.namelist():
        if not member.startswith(prefix) or member.endswith("/") or member.endswith("\\"):
            continue
        # 反斜杠、多余的空段一并规整掉，避免 `C:`、`//` 之类冒充相对路径
        relative = member[len(prefix):].replace("\\", "/").lstrip("/")
        parts = [part for part in relative.split("/") if part not in ("", ".")]
        if not parts or ".." in parts:
            continue
        target = os.path.abspath(os.path.join(root, *parts))
        try:
            inside = os.path.normcase(os.path.commonpath([root, target])) == os.path.normcase(root)
        except ValueError:  # 不同盘符，commonpath 会抛
            inside = False
        if not inside or target == root:
            continue
        os.makedirs(os.path.dirname(target) or root, exist_ok=True)
        try:
            with archive.open(member) as source, open(target, "wb") as handle:
                shutil.copyfileobj(source, handle)
            count += 1
        except OSError:
            # 单个文件写不进去（只读、占用）不该让整个整合包解压失败
            continue
    return count


# ------------------------------------------------------------------ 安装加载器
def _install_loader(info: dict, installer, stage) -> str:
    mc = info["mc_version"]
    loader = info["loader"]
    version = info["loader_version"] or None

    def sub(text: str, part: float, detail: str = "") -> None:
        stage(text, 0.06 + 0.26 * part, detail)

    if loader == "fabric":
        return fabric.install(installer, mc, version, on_stage=sub)
    if loader == "forge":
        return forge.install(installer, mc, version, on_stage=sub)
    if loader == "neoforge":
        return forge.install_neoforge(installer, mc, version, on_stage=sub)
    if loader == "quilt":
        return quilt.install(installer, mc, version, on_stage=sub)
    return mc


def _clear_managed(folder: str, previous: dict | None) -> int:
    """更新整合包前，先删掉上一版由启动器装进去的文件（存档和玩家自己加的模组不动）。"""
    if not previous:
        return 0
    base = os.path.abspath(folder)
    removed = 0
    for relative in previous.get("managed") or []:
        parts = [part for part in str(relative).replace("\\", "/").split("/") if part]
        if not parts or ".." in parts:
            continue
        path = os.path.abspath(os.path.join(base, *parts))
        if os.path.normcase(os.path.commonpath([base, path])) != os.path.normcase(base):
            continue
        try:
            if os.path.isfile(path):
                os.remove(path)
                removed += 1
        except OSError:
            pass
    return removed


def _install_modrinth_files(info: dict, pack_path: str, folder: str, installer, stage,
                            cancel, say) -> list[str]:
    stage("下载整合包文件", 0.34)
    batch = net.BatchDownloader("整合包文件", workers=16, source=installer.source,
                                cancel=cancel or installer.cancel, log=say,
                                verify_existing=True)
    managed = []
    for item in info["files"]:
        dest = os.path.join(folder, *item["path"].split("/"))
        batch.add(url=item["url"], dest=dest, sha1=item["sha1"] or None,
                  size=item["size"] or None, name=item["path"],
                  fallbacks=item.get("urls") or [])
        managed.append(item["path"])
    if batch.count:
        batch.run(progress=lambda done, total, got, need, label: stage(
            f"下载整合包文件 {done}/{total}",
            0.34 + 0.56 * ((got / need) if need else (done / max(total, 1))), label))
    return managed


def _install_curseforge_files(info: dict, folder: str, cache_dir: str, stage,
                              cancel, say) -> tuple[list[str], list[str]]:
    stage("解析 CurseForge 文件", 0.34)
    say(f"CurseForge 资源共 {len(info['cf_files'])} 个，正在核对文件名…")
    found, missing = curseforge.resolve_many(
        info["cf_files"], cache_dir, cancel=cancel,
        on_progress=lambda done, total, name: stage(
            f"解析 CurseForge 文件 {done}/{total}",
            0.34 + 0.16 * (done / max(total, 1)), name))
    say(f"解析完成：{len(found)} 个能自动下载"
        + (f"，{len(missing)} 个查不到（多半是老版本文件）" if missing else ""))
    stage("下载整合包文件", 0.5)
    ok, bad = curseforge.download_all(
        found, os.path.join(folder, "mods"), cache_dir, cancel=cancel, log=say,
        on_progress=lambda done, total, name: stage(
            f"下载整合包文件 {done}/{total}",
            0.5 + 0.38 * (done / max(total, 1)), name))
    missing = list(missing) + [(name, "") for name in bad]
    return ["mods/" + name for name in ok], [f"{one[0]}:{one[1]}" if one[1] else one[0]
                                             for one in missing]


def install(pack_path: str, game_dir: str, installer, name: str | None = None,
            summary: str = "", project_id: str = "", pack_version: str = "",
            icon: str = "", on_stage=None, log=None, cancel=None,
            slug: str | None = None, previous: dict | None = None,
            cache_dir: str = "") -> dict:
    """把整合包装成一个独立实例（或就地把已有实例更新），返回实例元信息。

    slug / previous 都给了就是「更新」：沿用原目录，先删掉上一版由启动器装的文件，
    存档和玩家自己加的模组保留。
    """
    stage = on_stage or (lambda *args, **kwargs: None)
    say = log or (lambda *args, **kwargs: None)
    info = describe(pack_path)
    if not info["mc_version"]:
        raise PackError("整合包没有写 Minecraft 版本，装不了")
    pack_name = (name or info["name"]).strip() or "整合包"
    say(f"整合包：{pack_name} {info['version']}".strip())
    size_text = f"约 {human_size(info['total_size'])}" if info["size_known"] \
        else "文件由 CurseForge 提供，安装时解析"
    say(f"需要 Minecraft {info['mc_version']} · {info['loader_label']}"
        + (f" {info['loader_version']}" if info["loader_version"] else "")
        + f" · {info['file_count']} 个文件 · {size_text}")

    stage("检查 Minecraft", 0.0)
    if not installer.is_installed(info["mc_version"]):
        # 原版安装自己会报 0→100%，压到 0~6% 这一段，别让进度条来回跳
        previous_progress = getattr(installer, "on_progress", None)
        installer.on_progress = lambda text, fraction, detail="": stage(
            text, 0.06 * fraction, detail)
        try:
            installer.install(info["mc_version"])
        finally:
            if previous_progress is not None:
                installer.on_progress = previous_progress
    else:
        say(f"原版 {info['mc_version']} 已装好，跳过")

    stage(f"安装 {info['loader_label']}", 0.06)
    launch_version = _install_loader(info, installer, stage)

    stage("创建整合包目录", 0.32)
    slug_value = slug or instances.slugify(game_dir, pack_name)
    folder = instances.instance_dir(game_dir, slug_value)
    os.makedirs(os.path.join(folder, "mods"), exist_ok=True)
    if previous:
        removed = _clear_managed(folder, previous)
        if removed:
            say(f"更新前清掉上一版 {removed} 个文件（存档和自装模组保留）")

    if cache_dir:
        cf_cache = cache_dir
    else:
        cf_cache = os.path.join(game_dir, *instances.SUBDIR, "_cache", "curseforge")

    managed: list[str] = []
    missing: list[str] = []
    if info["format"] == "curseforge":
        managed, missing = _install_curseforge_files(
            info, folder, cf_cache, stage, cancel, say)
    else:
        managed = _install_modrinth_files(info, pack_path, folder, installer, stage,
                                          cancel, say)

    stage("解出配置（overrides）", 0.92)
    modes = 0
    try:
        with zipfile.ZipFile(pack_path) as archive:
            for prefix in info["overrides"]:
                modes += _safe_extract(archive, prefix, folder)
    except (OSError, zipfile.BadZipFile) as error:
        raise PackError(f"解压 overrides 失败：{error}") from error
    if modes:
        say(f"解出 {modes} 个配置文件")

    stage("收尾", 0.98)
    mods_count = instances.mod_count(game_dir, slug_value)
    data = dict(previous or {})
    data.update({
        "name": pack_name,
        "mc_version": info["mc_version"],
        "loader": info["loader"],
        "loader_label": info["loader_label"],
        "loader_version": info["loader_version"],
        "launch_version": launch_version,
        "summary": summary or info["summary"],
        "icon": icon or data.get("icon", ""),
        "source": "curseforge" if info["format"] == "curseforge" else "modrinth",
        "project_id": project_id or data.get("project_id", ""),
        "pack_version": pack_version or info["version"],
        "format": info["format"],
        "managed": managed,
        "missing": missing[:300],
        "mods": mods_count,
        "size": instances.dir_size(folder),
    })
    data.pop("mtime", None)
    data = instances.save(game_dir, slug_value, data)
    stage("完成", 1.0, pack_name)
    say(f"整合包装好了：{pack_name} · {mods_count} 个模组 · 目录 {folder}")
    if missing:
        say(f"有 {len(missing)} 个文件没能自动下载，见安装结束后的提示")
    return data


def save_from_zip(source: str, cache_dir: str) -> str:
    """把用户拖进来的包复制一份到缓存，安装时不受原路径影响。"""
    os.makedirs(cache_dir, exist_ok=True)
    target = os.path.join(cache_dir, os.path.basename(source))
    if os.path.abspath(source) == os.path.abspath(target):
        return target  # 拖进来的就是缓存里那一份，别自己复制自己
    temp = target + ".part"
    shutil.copy2(source, temp)
    os.replace(temp, target)
    return target


def looks_like_pack(path: str) -> bool:
    return path.lower().endswith(".mrpack")


def is_zip_pack(path: str) -> bool:
    """普通 zip 试着当整合包认一下：Modrinth 的 .mrpack 或 CurseForge 的 manifest。"""
    if not path.lower().endswith(".zip"):
        return False
    return detect_format(path) is not None


__all__ = ["PackError", "describe", "install", "looks_like_pack", "is_zip_pack",
           "save_from_zip", "LOADER_LABELS", "detect_format"]


