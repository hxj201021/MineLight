"""整合包实例：每个整合包有自己的游戏目录，mods / config / 存档互不干扰。

放在 <gameDir>/minelight/instances/<slug>/ 下面：
    instance.json   这个整合包的元信息（名字、MC 版本、加载器、要启动的版本 id）
    mods/           PCL 式放进来的模组
    config/         配置（由 .mrpack 的 overrides 解出来）
    saves/ options.txt logs/ ...
启动时把游戏目录指到这里，原版 / 其它版本的东西不受影响。
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import time

from . import fsutil

SUBDIR = ("minelight", "instances")
dir_size = fsutil.dir_size          # 老调用方（界面 / 测试）引的是 instances.dir_size


def root(game_dir: str) -> str:
    return os.path.join(game_dir, *SUBDIR)


def instance_dir(game_dir: str, slug: str) -> str:
    return os.path.join(root(game_dir), slug)


ISO_MARKER = ".minelight-isolated.json"
_ISO_HINTS = ("mods", "saves", "logs")


def active_dir(game_dir: str, version_id: str, isolated: bool | None = None) -> str:
    """这个版本真正该用的「游戏目录」。

    isolated=None 时按现场判断：有隔离标记、或版本目录里已经有 mods / saves / logs
    之一，就当它开了版本隔离；其余情况 mods / 存档都在共享的根目录。
    启动器（qt）与版本自检（selfcheck）都走这一个函数，免得两处判定漂移。
    """
    if not game_dir or not version_id:
        return game_dir
    folder = os.path.join(game_dir, "versions", version_id)
    if isolated is None:
        isolated = os.path.isfile(os.path.join(folder, ISO_MARKER)) or (
            os.path.isdir(folder)
            and any(os.path.isdir(os.path.join(folder, name)) for name in _ISO_HINTS))
    return folder if isolated else game_dir


def _safe_instance_dir(game_dir: str, slug: str) -> str:
    """只在 minelight/instances 下面解析目录，挡住 instance.json 里被篡改的 slug。"""
    folder = os.path.abspath(instance_dir(game_dir, slug))
    base = os.path.abspath(root(game_dir))
    if os.path.normcase(os.path.dirname(folder)) != os.path.normcase(base):
        raise ValueError(f"非法的整合包目录名：{slug!r}")
    return folder


_BAD_CHARS = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
_RESERVED = {"con", "prn", "aux", "nul"} | {f"com{i}" for i in range(1, 10)} \
    | {f"lpt{i}" for i in range(1, 10)}


def slugify(game_dir: str, name: str) -> str:
    """把整合包名字转成一个安全的目录名（中文保留，只去掉文件名非法字符）。"""
    base = _BAD_CHARS.sub("-", name or "")
    base = re.sub(r"-{2,}", "-", base).strip(" .-")
    base = base[:40] or "pack"
    if base.lower() in _RESERVED:
        base = "_" + base
    taken = set()
    folder = root(game_dir)
    if os.path.isdir(folder):
        taken = set(os.listdir(folder))
    if base not in taken:
        return base
    digest = hashlib.sha1((name or "pack").encode("utf-8")).hexdigest()[:4]
    candidate = f"{base}-{digest}"
    index = 2
    while candidate in taken:
        candidate = f"{base}-{digest}-{index}"
        index += 1
    return candidate


def read(game_dir: str, slug: str) -> dict | None:
    path = os.path.join(instance_dir(game_dir, slug), "instance.json")
    try:
        with open(path, "r", encoding="utf-8") as handle:
            data = json.load(handle)
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict):
        return None
    # 目录名才是实例的真身份；instance.json 里的 slug 只作展示，避免被改坏后删错目录
    data["slug"] = slug
    return data


def save(game_dir: str, slug: str, data: dict) -> dict:
    folder = instance_dir(game_dir, slug)
    os.makedirs(folder, exist_ok=True)
    payload = dict(data)
    payload["slug"] = slug
    path = os.path.join(folder, "instance.json")
    temp = path + ".tmp"
    with open(temp, "w", encoding="utf-8") as handle:
        json.dump(payload, handle, ensure_ascii=False, indent=2)
    os.replace(temp, path)
    return payload


def list_all(game_dir: str) -> list[dict]:
    """列出所有整合包，最近用过的排前面。"""
    folder = root(game_dir)
    if not os.path.isdir(folder):
        return []
    found = []
    try:
        names = os.listdir(folder)
    except OSError:
        return []
    for slug in names:
        path = os.path.join(folder, slug, "instance.json")
        if not os.path.isfile(path):
            continue
        data = read(game_dir, slug)
        if not data:
            continue
        data.setdefault("name", slug)
        try:
            data["mtime"] = os.path.getmtime(path)
        except OSError:
            data["mtime"] = 0.0
        found.append(data)
    found.sort(key=lambda item: item.get("mtime") or 0.0, reverse=True)
    return found


def create(game_dir: str, name: str, **fields) -> dict:
    slug = slugify(game_dir, name)
    folder = instance_dir(game_dir, slug)
    os.makedirs(os.path.join(folder, "mods"), exist_ok=True)
    # 名字留空时别存空串：列表里会显示成一条空白项，删都找不到名字
    data = {"name": (name or "").strip() or slug,
            "created": time.strftime("%Y-%m-%d %H:%M:%S"), "mods": 0}
    data.update(fields)
    return save(game_dir, slug, data)


def touch(game_dir: str, slug: str) -> None:
    """更新 instance.json 的修改时间，让「最近用过」排序能用。"""
    path = os.path.join(instance_dir(game_dir, slug), "instance.json")
    try:
        os.utime(path, None)
    except OSError:
        pass


def remove(game_dir: str, slug: str) -> int:
    """删掉整个实例目录，返回释放的字节数。

    只允许删 minelight/instances 下的一级目录；删不干净时直接报错，
    不要再 ignore_errors 静默成「已删除」。
    """
    folder = _safe_instance_dir(game_dir, slug)
    if not os.path.isdir(folder):
        return 0
    freed = dir_size(folder)
    fsutil.rmtree(folder)
    if os.path.isdir(folder):
        raise OSError(f"目录没有删干净：{folder}")
    return freed


def mod_count(game_dir: str, slug: str) -> int:
    folder = os.path.join(instance_dir(game_dir, slug), "mods")
    if not os.path.isdir(folder):
        return 0
    return sum(1 for name in os.listdir(folder)
               if name.lower().endswith((".jar", ".jar.disabled")))
