"""模组管理：扫描 mods 目录、读 jar 元数据（fabric.mod.json / mods.toml）、增删启停。

只操作 game_dir 下的 mods 文件夹，不联网、不改版本文件。
"""

from __future__ import annotations

import json
import os
import re
import shutil
import zipfile

DISABLED_SUFFIX = ".disabled"

_FABRIC_JSON = "fabric.mod.json"
_FORGE_TOMLS = ("META-INF/mods.toml", "META-INF/neoforge.mods.toml")


def mods_dir(game_dir: str) -> str:
    return os.path.join(game_dir, "mods")


def ensure_mods_dir(game_dir: str) -> str:
    path = mods_dir(game_dir)
    os.makedirs(path, exist_ok=True)
    return path


def is_mod_file(name: str) -> bool:
    low = name.lower()
    return low.endswith(".jar") or low.endswith(".jar" + DISABLED_SUFFIX)


def is_enabled(name: str) -> bool:
    return not name.lower().endswith(DISABLED_SUFFIX)


def _fmt(value) -> str:
    if value is None:
        return ""
    if isinstance(value, (list, tuple)):
        return "、".join(str(item) for item in value)
    return str(value)


def _read_text(zf: zipfile.ZipFile, name: str) -> str | None:
    try:
        return zf.read(name).decode("utf-8", "replace")
    except KeyError:
        return None
    except (OSError, zipfile.BadZipFile):
        return None


def _parse_fabric(zf: zipfile.ZipFile) -> dict | None:
    raw = _read_text(zf, _FABRIC_JSON)
    if not raw:
        return None
    try:
        # strict=False：有些模组的 fabric.mod.json 里直接写了换行/制表符，
        # 严格 JSON 会报 “Invalid control character”，但 Fabric 自己读得动
        data = json.loads(raw, strict=False)
    except ValueError:
        # 兜底：至少把 id / version / name 抠出来，别让整行变成「解析失败」
        def grab(pattern: str) -> str:
            hit = re.search(pattern, raw)
            return hit.group(1).strip() if hit else ""

        mod_id = grab(r'"id"\s*:\s*"([^"]+)"')
        if not mod_id:
            return {"loader": "Fabric", "name": "", "version": "", "mc": "",
                    "error": "fabric.mod.json 解析失败"}
        return {"loader": "Fabric",
                "mod_id": mod_id,
                "name": grab(r'"name"\s*:\s*"([^"]+)"') or mod_id,
                "version": grab(r'"version"\s*:\s*"([^"]+)"'),
                "mc": ""}
    depends = data.get("depends") or {}
    icon = data.get("icon")
    if isinstance(icon, dict):
        icon = next(iter(icon.values()), "")
    return {"loader": "Fabric",
            "mod_id": _fmt(data.get("id")),
            "name": _fmt(data.get("name") or data.get("id")),
            "version": _fmt(data.get("version")),
            "mc": _fmt(depends.get("minecraft")),
            "loader_req": _fmt(depends.get("fabric-loader")),
            "icon": _fmt(icon),
            "desc": _fmt(data.get("description"))}


def _mc_range_from_toml(data: dict) -> str:
    """[[dependencies]] 是数组，[[dependencies.modid]] 是「按 modid 分组的表」，两种都取。"""
    deps = data.get("dependencies") or {}
    groups: list[list] = []
    if isinstance(deps, list):
        groups.append(deps)
    elif isinstance(deps, dict):
        for value in deps.values():
            if isinstance(value, list):
                groups.append(value)
            elif isinstance(value, dict):
                groups.append([value])
    for group in groups:
        for dep in group:
            if isinstance(dep, dict) and _fmt(dep.get("modId")) == "minecraft":
                return _fmt(dep.get("versionRange"))
    return ""


def _parse_forge(zf: zipfile.ZipFile) -> dict | None:
    for candidate in _FORGE_TOMLS:
        raw = _read_text(zf, candidate)
        if raw is None:
            continue
        loader = "NeoForge" if "neoforge" in candidate.lower() else "Forge"
        name, version, mc_range, mod_id, logo, desc = "", "", "", "", "", ""
        try:
            import tomllib
            data = tomllib.loads(raw)
            mod_entries = data.get("mods") or [{}]
            first = mod_entries[0] if isinstance(mod_entries, list) else mod_entries
            mod_id = _fmt(first.get("modId"))
            name = _fmt(first.get("displayName") or first.get("modId"))
            version = _fmt(first.get("version"))
            logo = _fmt(first.get("logoFile"))
            desc = _fmt(first.get("description"))
            mc_range = _mc_range_from_toml(data)
        except Exception:  # noqa: BLE001 - 老式 mods.toml 用正则兜底
            def grab(pattern: str, default: str) -> str:
                hit = re.search(pattern, raw, re.M)
                return hit.group(1).strip() if hit else default

            mod_id = grab(r'modId\s*=\s*"([^"]+)"', "")
            name = grab(r'displayName\s*=\s*"([^"]*)"', mod_id) or mod_id
            version = grab(r'^\s*version\s*=\s*"([^"]*)"', "")
            mc_range = grab(r'versionRange\s*=\s*"([^"]*)"', "")
            logo = grab(r'logoFile\s*=\s*"([^"]*)"', "")
        return {"loader": loader, "name": name,
                "version": _resolve_version(version, zf), "mc": mc_range,
                "mod_id": mod_id, "icon": logo, "desc": desc}


def _resolve_version(version: str, zf: zipfile.ZipFile) -> str:
    """mods.toml 里常写 ``${file.jarVersion}``，那不是版本号，得去 jar 里换成真的。

    NeoForge / Forge 生成 jar 时会把真实版本写进 META-INF/MANIFEST.MF 的
    Implementation-Version；取不到就返回空串，界面上显示「—」，别把占位符甩给用户。
    """
    text = _fmt(version)
    if "${" not in text:
        return text
    raw = _read_text(zf, "META-INF/MANIFEST.MF")
    if raw:
        for line in raw.splitlines():
            if line.lower().startswith("implementation-version:"):
                return line.split(":", 1)[1].strip()
    return ""


def read_meta(path: str) -> dict:
    """读一个 jar 的模组信息；读不出来就返回空壳（不抛异常）。"""
    base = os.path.basename(path)
    result = {"loader": "", "name": "", "version": "", "mc": "", "mod_id": "",
              "icon": "", "desc": "", "error": "", "file": base, "path": path,
              "enabled": is_enabled(base),
              "size": 0}
    try:
        result["size"] = os.path.getsize(path)
    except OSError:
        pass
    try:
        with zipfile.ZipFile(path) as zf:
            meta = _parse_fabric(zf) or _parse_forge(zf)
    except Exception as error:  # noqa: BLE001 - 损坏/加密/未知压缩的 jar 不能让列表崩掉
        result["error"] = f"打不开：{error}"
        return result
    if not meta:
        result["error"] = "没有 fabric.mod.json / mods.toml（可能不是模组）"
        # 至少用文件名占个名字，列表里不至于是一行空白
        stem = base
        for suffix in (".jar.disabled", ".jar"):
            if stem.lower().endswith(suffix):
                stem = stem[: -len(suffix)]
                break
        result["name"] = stem
        result["desc"] = "jar 里没有 mods.toml / fabric.mod.json，游戏不会把它当模组加载"
        return result
    result.update({key: value for key, value in meta.items() if value})
    return result


def scan(game_dir: str) -> list[dict]:
    """列出 mods 目录里所有 .jar / .jar.disabled。"""
    folder = mods_dir(game_dir)
    if not os.path.isdir(folder):
        return []
    entries = []
    try:
        names = sorted(os.listdir(folder), key=str.lower)
    except OSError:
        return []
    for name in names:
        if not is_mod_file(name):
            continue
        entries.append(read_meta(os.path.join(folder, name)))
    return entries


def read_icon(path: str, member: str) -> bytes | None:
    """把 jar 里的模组图标（PNG）抠出来；不是 PNG 或太大就返回 None。"""
    member = (member or "").lstrip("/")
    if not member or not member.lower().endswith(".png"):
        return None
    try:
        with zipfile.ZipFile(path) as zf:
            blob = zf.read(member)
    except (KeyError, zipfile.BadZipFile, OSError, RuntimeError):
        return None
    if not blob.startswith(b"\x89PNG") or len(blob) > 4 * 1024 * 1024:
        return None
    return blob


def install(files: list[str], game_dir: str) -> tuple[list[str], list[str]]:
    """把选中的 jar 复制到 mods 目录，返回 (新装的, 覆盖的)。"""
    folder = ensure_mods_dir(game_dir)
    added, replaced = [], []
    for source in files:
        name = os.path.basename(source)
        if not name.lower().endswith(".jar"):
            continue
        target = os.path.join(folder, name)
        existed = os.path.exists(target)
        temp = target + ".part"
        try:
            shutil.copy2(source, temp)
            os.replace(temp, target)
        finally:
            if os.path.exists(temp):
                try:
                    os.remove(temp)
                except OSError:
                    pass
        (replaced if existed else added).append(name)
    return added, replaced


def set_enabled(path: str, enabled: bool) -> str:
    """改名实现启停：.jar <-> .jar.disabled；返回改后的路径。"""
    if enabled and path.lower().endswith(DISABLED_SUFFIX):
        target = path[: -len(DISABLED_SUFFIX)]
    elif not enabled and not path.lower().endswith(DISABLED_SUFFIX):
        target = path + DISABLED_SUFFIX
    else:
        return path
    if os.path.exists(target):
        raise FileExistsError(f"目标文件已存在：{os.path.basename(target)}")
    os.rename(path, target)
    return target


def remove(path: str) -> None:
    os.remove(path)
