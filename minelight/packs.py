"""资源包（resourcepacks）扫描、启停与排序。

PCL 的做法是改 options.txt 里的 resourcePacks 列表；这里在同样的基础上
多做一步文件改名（xx.zip -> xx.zip.disabled），因为有些整合包启动器/旧版本
会无视 options.txt 里被删掉的条目，改名更稳。
"""

from __future__ import annotations

import json
import os
import shutil

OPTION_KEY = "resourcePacks:"
INCOMPAT_KEY = "incompatibleResourcePacks:"
DISABLED_SUFFIX = ".disabled"


def packs_dir(game_dir: str) -> str:
    return os.path.join(game_dir, "resourcepacks")


def ensure_dir(game_dir: str) -> str:
    path = packs_dir(game_dir)
    try:
        os.makedirs(path, exist_ok=True)
    except OSError:
        pass
    return path


def options_path(game_dir: str) -> str:
    return os.path.join(game_dir, "options.txt")


def _read_lines(path: str) -> list[str]:
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as handle:
            return handle.read().splitlines()
    except OSError:
        return []


def _write_lines(path: str, lines: list[str]) -> None:
    with open(path, "w", encoding="utf-8", newline="\n") as handle:
        handle.write("\n".join(lines) + "\n")


def _parse_list(value: str) -> list[str]:
    value = value.strip()
    if not value:
        return []
    try:
        data = json.loads(value)
    except ValueError:
        return []
    return [str(item) for item in data if isinstance(item, (str, int, float))]


def read_enabled(game_dir: str) -> list[str]:
    """返回 options.txt 里启用的资源包 id（保持游戏里的顺序）。"""
    for line in _read_lines(options_path(game_dir)):
        if line.startswith(OPTION_KEY):
            return _parse_list(line[len(OPTION_KEY):])
    return []


def _save_enabled(game_dir: str, ids: list[str]) -> bool:
    path = options_path(game_dir)
    lines = _read_lines(path)
    payload = OPTION_KEY + json.dumps(ids, ensure_ascii=False)
    replaced = False
    for index, line in enumerate(lines):
        if line.startswith(OPTION_KEY):
            lines[index] = payload
            replaced = True
            break
    if not replaced:
        lines.append(payload)
    try:
        _write_lines(path, lines)
    except OSError:
        return False
    return True


def pack_id(name: str) -> str:
    return "file/" + name


def _strip_disabled(name: str) -> str:
    return name[: -len(DISABLED_SUFFIX)] if name.lower().endswith(DISABLED_SUFFIX) else name


def scan(game_dir: str) -> list[dict]:
    """列出所有资源包（含被改名停用的），enabled 以 options.txt 为准。"""
    folder = packs_dir(game_dir)
    try:
        names = os.listdir(folder)
    except OSError:
        return []
    enabled_ids = [item.lower() for item in read_enabled(game_dir)]
    items: list[dict] = []
    for name in names:
        path = os.path.join(folder, name)
        base = _strip_disabled(name)
        if os.path.isdir(path):
            kind = "文件夹"
        elif base.lower().endswith(".zip"):
            kind = "zip"
        else:
            continue
        lowered = base.lower()
        enabled = name.lower() == lowered and pack_id(lowered) in enabled_ids
        try:
            size = _dir_size(path) if kind == "文件夹" else os.path.getsize(path)
            stamp = os.path.getmtime(path)
        except OSError:
            size, stamp = 0, 0
        items.append({
            "name": base,
            "file": name,
            "path": path,
            "kind": kind,
            "enabled": enabled,
            "size": size,
            "mtime": stamp,
            "desc": read_description(path) if kind == "zip" else "",
            "id": pack_id(lowered),
        })
    items.sort(key=lambda item: (not item["enabled"],
                                 _order_of(item, enabled_ids), item["name"].lower()))
    return items


def _order_of(item: dict, enabled_ids: list[str]) -> int:
    try:
        return enabled_ids.index(item["id"].lower())
    except ValueError:
        return 9999


def _dir_size(path: str) -> int:
    total = 0
    for root, _dirs, files in os.walk(path):
        for name in files:
            try:
                total += os.path.getsize(os.path.join(root, name))
            except OSError:
                pass
    return total


def read_description(path: str) -> str:
    """从 pack.mcmeta 里抠 pack.description（纯字符串才用，复杂 JSON 放弃）。"""
    import zipfile

    try:
        with zipfile.ZipFile(path) as archive:
            names = [n for n in archive.namelist() if n.lower() == "pack.mcmeta"]
            if not names:
                return ""
            raw = archive.read(names[0]).decode("utf-8", "replace")
        meta = json.loads(raw)
        desc = (meta.get("pack") or {}).get("description")
        if isinstance(desc, dict):
            desc = desc.get("text") or desc.get("translate") or ""
        if not isinstance(desc, str):
            return ""
        desc = desc.replace("\n", " ").strip()
        # 去掉 § 颜色代码
        out, skip = [], False
        for char in desc:
            if skip:
                skip = False
                continue
            if char == "\u00a7":
                skip = True
                continue
            out.append(char)
        return "".join(out)[:200]
    except (OSError, ValueError, zipfile.BadZipFile):
        return ""


def set_enabled(item: dict, enabled: bool) -> str:
    """启停一个资源包，返回新的文件路径。"""
    game_dir = os.path.dirname(os.path.dirname(item["path"]))
    current = item["path"]
    target = current
    if enabled and current.lower().endswith(DISABLED_SUFFIX):
        target = current[: -len(DISABLED_SUFFIX)]
    elif not enabled and not current.lower().endswith(DISABLED_SUFFIX):
        target = current + DISABLED_SUFFIX
    if target != current:
        os.rename(current, target)
    ids = read_enabled(game_dir)
    lowered = [value.lower() for value in ids]
    pid = item["id"].lower()
    if enabled:
        if pid not in lowered:
            ids.append(item["id"])
    else:
        ids = [value for value in ids if value.lower() != pid]
    _save_enabled(game_dir, ids)
    return target


def move(game_dir: str, item: dict, delta: int) -> bool:
    """在 options.txt 的启用顺序里上移 / 下移（只对已启用的包有效）。"""
    ids = read_enabled(game_dir)
    lowered = [value.lower() for value in ids]
    try:
        index = lowered.index(item["id"].lower())
    except ValueError:
        return False
    target = index + delta
    if target < 0 or target >= len(ids):
        return False
    ids[index], ids[target] = ids[target], ids[index]
    return _save_enabled(game_dir, ids)


def remove(item: dict) -> None:
    if os.path.isdir(item["path"]):
        shutil.rmtree(item["path"])
    else:
        os.remove(item["path"])