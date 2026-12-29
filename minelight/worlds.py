"""存档（saves）扫描、备份、复制、删除。

存档名读 level.dat（gzip + NBT）里的 Data.LevelName，读不出来就退回文件夹名。
"""

from __future__ import annotations

import gzip
import os
import re
import shutil
import time
import zipfile

TAG_END, TAG_BYTE, TAG_SHORT, TAG_INT, TAG_LONG, TAG_FLOAT, TAG_DOUBLE = 0, 1, 2, 3, 4, 5, 6
TAG_BYTE_ARRAY, TAG_STRING, TAG_LIST, TAG_COMPOUND = 7, 8, 9, 10
TAG_INT_ARRAY, TAG_LONG_ARRAY = 11, 12


def saves_dir(game_dir: str) -> str:
    return os.path.join(game_dir, "saves")


def ensure_dir(game_dir: str) -> str:
    path = saves_dir(game_dir)
    try:
        os.makedirs(path, exist_ok=True)
    except OSError:
        pass
    return path


def _read_payload(blob: bytes, offset: int, tag: int):
    """读一个 tag 的值，返回 (value, 新 offset)；只解析到需要的类型。"""
    if tag == TAG_BYTE:
        return blob[offset], offset + 1
    if tag == TAG_SHORT:
        return int.from_bytes(blob[offset:offset + 2], "big", signed=True), offset + 2
    if tag == TAG_INT:
        return int.from_bytes(blob[offset:offset + 4], "big", signed=True), offset + 4
    if tag == TAG_LONG:
        return int.from_bytes(blob[offset:offset + 8], "big", signed=True), offset + 8
    if tag == TAG_FLOAT:
        return 0.0, offset + 4
    if tag == TAG_DOUBLE:
        return 0.0, offset + 8
    if tag == TAG_BYTE_ARRAY:
        length = int.from_bytes(blob[offset:offset + 4], "big", signed=True)
        return None, offset + 4 + max(0, length)
    if tag == TAG_STRING:
        length = int.from_bytes(blob[offset:offset + 2], "big", signed=True)
        offset += 2
        return blob[offset:offset + length].decode("utf-8", "replace"), offset + length
    if tag == TAG_LIST:
        item_type = blob[offset]
        length = int.from_bytes(blob[offset + 1:offset + 5], "big", signed=True)
        offset += 5
        values = []
        for _ in range(max(0, length)):
            value, offset = _read_payload(blob, offset, item_type)
            values.append(value)
        return values, offset
    if tag == TAG_COMPOUND:
        result = {}
        while True:
            child_type = blob[offset]
            offset += 1
            if child_type == TAG_END:
                return result, offset
            name_len = int.from_bytes(blob[offset:offset + 2], "big", signed=True)
            offset += 2
            name = blob[offset:offset + name_len].decode("utf-8", "replace")
            offset += name_len
            value, offset = _read_payload(blob, offset, child_type)
            result[name] = value
    if tag == TAG_INT_ARRAY:
        length = int.from_bytes(blob[offset:offset + 4], "big", signed=True)
        return None, offset + 4 + 4 * max(0, length)
    if tag == TAG_LONG_ARRAY:
        length = int.from_bytes(blob[offset:offset + 4], "big", signed=True)
        return None, offset + 4 + 8 * max(0, length)
    return None, offset


def read_level_info(folder: str) -> dict:
    """返回 {'name': 存档显示名, 'seed': ..., 'time': 最后游玩时间戳}，读不到就空。"""
    path = os.path.join(folder, "level.dat")
    info = {"name": "", "stamp": 0}
    try:
        with gzip.open(path, "rb") as handle:
            blob = handle.read()
    except (OSError, EOFError):
        return info
    try:
        offset = 0
        root_type = blob[offset]
        offset += 1
        if root_type != TAG_COMPOUND:
            return info
        name_len = int.from_bytes(blob[offset:offset + 2], "big", signed=True)
        offset += 2 + name_len
        root, _ = _read_payload(blob, offset, TAG_COMPOUND)
    except (IndexError, ValueError):
        return info
    data = root.get("Data") or {}
    name = data.get("LevelName")
    if isinstance(name, str):
        info["name"] = name
    stamp = data.get("LastPlayed")
    if isinstance(stamp, int):
        info["stamp"] = stamp / 1000 if stamp > 10 ** 11 else stamp
    return info


def _dir_size(path: str) -> int:
    total = 0
    for root, _dirs, files in os.walk(path):
        for name in files:
            try:
                total += os.path.getsize(os.path.join(root, name))
            except OSError:
                pass
    return total


def scan(game_dir: str) -> list[dict]:
    folder = saves_dir(game_dir)
    try:
        names = sorted(os.listdir(folder), key=str.lower)
    except OSError:
        return []
    items: list[dict] = []
    for name in names:
        path = os.path.join(folder, name)
        if not os.path.isdir(path):
            continue
        if not os.path.exists(os.path.join(path, "level.dat")):
            continue
        info = read_level_info(path)
        try:
            mtime = os.path.getmtime(path)
        except OSError:
            mtime = 0
        icon = os.path.join(path, "icon.png")
        items.append({
            "folder": name,
            "path": path,
            "name": info["name"] or name,
            "played": info["stamp"] or mtime,
            "size": _dir_size(path),
            "icon": icon if os.path.exists(icon) else "",
        })
    items.sort(key=lambda item: item["played"], reverse=True)
    return items


def backup(item: dict, dest_dir: str | None = None) -> str:
    """把一个存档打包成 zip（默认放到 saves/backups 下）。"""
    root = dest_dir or os.path.join(os.path.dirname(item["path"]), "backups")
    os.makedirs(root, exist_ok=True)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    target = os.path.join(root, f"{item['folder']}-{stamp}.zip")
    count = 1
    while os.path.exists(target):
        target = os.path.join(root, f"{item['folder']}-{stamp}-{count}.zip")
        count += 1
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as archive:
        for folder, _dirs, files in os.walk(item["path"]):
            for name in files:
                full = os.path.join(folder, name)
                arc = os.path.join(item["folder"], os.path.relpath(full, item["path"]))
                try:
                    archive.write(full, arc)
                except OSError:
                    pass
    return target


BACKUP_DIR = "backups"
BACKUP_STAMP_RE = re.compile(r"^(?P<world>.+)-(?P<stamp>\d{8}-\d{6})(?:-\d+)?$")


def backups_dir(game_dir: str) -> str:
    """备份统一放在 saves/backups。"""
    return os.path.join(saves_dir(game_dir), BACKUP_DIR)


def _safe_extract(archive: zipfile.ZipFile, target_root: str, strip: str = "") -> int:
    """解压到 target_root，挡掉绝对路径和 ../ 这种越界条目。返回写出的文件数。

    strip: 去掉条目开头的这一层目录（备份里第一层是世界文件夹名，但落地目录
    可能被改名，所以要剥掉）。
    """
    root = os.path.abspath(target_root)
    count = 0
    for name in archive.namelist():
        if not name or name.endswith("/"):
            continue
        rel = name
        if strip:
            if name == strip or name == strip + "/":
                continue
            if not name.startswith(strip + "/"):
                rel = name
            else:
                rel = name[len(strip) + 1:]
        if not rel:
            continue
        full = os.path.abspath(os.path.join(root, rel))
        if full != root and not full.startswith(root + os.sep):
            raise ValueError("备份里有越界路径：" + name)
        os.makedirs(os.path.dirname(full), exist_ok=True)
        with archive.open(name) as source, open(full, "wb") as handle:
            handle.write(source.read())
        count += 1
    return count


def list_backups(game_dir: str) -> list[dict]:
    """saves/backups 里的备份，从新到旧。世界名从文件名反推。"""
    folder = backups_dir(game_dir)
    try:
        names = os.listdir(folder)
    except OSError:
        return []
    rows: list[dict] = []
    for name in names:
        if not name.lower().endswith(".zip"):
            continue
        path = os.path.join(folder, name)
        if not os.path.isfile(path):
            continue
        stem = name[:-4]
        match = BACKUP_STAMP_RE.match(stem)
        world = match.group("world") if match else stem
        stamp = match.group("stamp") if match else ""
        try:
            mtime = os.path.getmtime(path)
            size = os.path.getsize(path)
        except OSError:
            mtime, size = 0, 0
        rows.append({
            "file": name,
            "path": path,
            "world": world,
            "stamp": stamp,
            "time": mtime,
            "size": size,
        })
    rows.sort(key=lambda item: item["time"], reverse=True)
    return rows


def backup_tops(path: str) -> list[str]:
    """备份 zip 里最上层的目录名（正常就是一个世界文件夹）。"""
    try:
        with zipfile.ZipFile(path) as archive:
            tops = []
            for name in archive.namelist():
                head = name.split("/", 1)[0]
                if head and head not in tops:
                    tops.append(head)
            return tops
    except (OSError, zipfile.BadZipFile):
        return []


def restore_backup(path: str, game_dir: str, overwrite: bool = False) -> str:
    """把备份还原成 saves 下的一个世界文件夹，返回落地目录。

    overwrite=False 时若同名世界还在，就落成「世界名-恢复-时间戳」，不覆盖现有存档。
    """
    tops = backup_tops(path)
    if not tops:
        raise ValueError("备份文件读不出来：" + os.path.basename(path))
    world = tops[0]
    ensure_dir(game_dir)
    target = os.path.join(saves_dir(game_dir), world)
    if os.path.exists(target) and not overwrite:
        stamp = time.strftime("%Y%m%d-%H%M%S")
        target = os.path.join(saves_dir(game_dir), f"{world}-恢复-{stamp}")
        count = 2
        while os.path.exists(target):
            target = os.path.join(saves_dir(game_dir), f"{world}-恢复-{stamp}-{count}")
            count += 1
    elif os.path.exists(target) and overwrite:
        shutil.rmtree(target)
    os.makedirs(target, exist_ok=True)
    with zipfile.ZipFile(path) as archive:
        _safe_extract(archive, target, strip=world)
    return target


def delete_backup(path: str) -> None:
    if os.path.isfile(path):
        os.remove(path)


def duplicate(item: dict) -> str:
    folder = os.path.dirname(item["path"])
    base = item["folder"] + "-副本"
    target = os.path.join(folder, base)
    count = 2
    while os.path.exists(target):
        target = os.path.join(folder, f"{base}{count}")
        count += 1
    shutil.copytree(item["path"], target)
    return target


def rename(item: dict, new_name: str) -> str:
    new_name = new_name.strip()
    if not new_name:
        raise ValueError("名字不能为空")
    if any(char in new_name for char in '\\/:*?"<>|'):
        raise ValueError('名字里不能有 \\ / : * ? " < > |')
    folder = os.path.dirname(item["path"])
    target = os.path.join(folder, new_name)
    if os.path.exists(target):
        raise ValueError("已经有同名的存档文件夹了")
    os.rename(item["path"], target)
    return target


def remove(item: dict) -> None:
    shutil.rmtree(item["path"])