"""光影包（shaderpacks）扫描、启用 / 停用、删除与添加。

光影和资源包不一样：同一时间只能启用一个，options.txt 里只有一行
``shaderPack:"xxx.zip"``，空字符串表示关闭。PCL 的光影管理也是改这一行。
"""

from __future__ import annotations

import json
import os
import shutil

SHADER_KEY = "shaderPack:"
DISABLED_SUFFIX = ".disabled"


def shader_dir(game_dir: str) -> str:
    return os.path.join(game_dir, "shaderpacks")


def ensure_dir(game_dir: str) -> str:
    path = shader_dir(game_dir)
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


def current_shader(game_dir: str) -> str:
    """options.txt 里当前启用的光影文件名（不含目录）；没有就返回空串。"""
    for line in _read_lines(options_path(game_dir)):
        if line.startswith(SHADER_KEY):
            value = line[len(SHADER_KEY):].strip()
            try:
                name = json.loads(value)
            except ValueError:
                name = value.strip('"')
            return os.path.basename(str(name)) if name else ""
    return ""


def list_shaders(game_dir: str) -> list[dict]:
    """列出 shaderpacks 目录里的光影包（含 .disabled 停用文件）。

    每项：{name, file, size, enabled, disabled_file}
    """
    path = shader_dir(game_dir)
    enabled_name = current_shader(game_dir)
    items: list[dict] = []
    try:
        names = sorted(os.listdir(path))
    except OSError:
        return items
    for name in names:
        full = os.path.join(path, name)
        if not os.path.isfile(full):
            continue
        lower = name.lower()
        if lower.endswith(DISABLED_SUFFIX):
            base = name[: -len(DISABLED_SUFFIX)]
            disabled_file = True
        elif lower.endswith(".zip"):
            base = name
            disabled_file = False
        else:
            continue
        items.append({
            "name": base,
            "file": name,
            "size": os.path.getsize(full),
            "enabled": (not disabled_file) and base == enabled_name,
            "disabled_file": disabled_file,
        })
    return items


def _safe_name(file_name: str) -> str:
    """光影文件名必须是 shaderpacks 目录里的纯文件名，拒绝路径穿越。"""
    if not file_name or "/" in file_name or "\\" in file_name:
        raise ValueError(f"非法光影文件名：{file_name!r}")
    name = os.path.basename(file_name)
    if name in (".", "..") or not name:
        raise ValueError(f"非法光影文件名：{file_name!r}")
    return name


def set_enabled(game_dir: str, file_name: str, enabled: bool) -> None:
    """启用指定光影（同时把别的关掉）；enabled=False 时清空选择。"""
    lines = _read_lines(options_path(game_dir))
    new_line = f'{SHADER_KEY}"{file_name if enabled else ""}"'
    found = False
    out: list[str] = []
    for line in lines:
        if line.startswith(SHADER_KEY):
            out.append(new_line)
            found = True
        else:
            out.append(line)
    if not found:
        out.append(new_line)
    _write_lines(options_path(game_dir), out)


def enable_shader(game_dir: str, file_name: str) -> None:
    """启用一个光影；如果文件是 .disabled 结尾，先改回 .zip。"""
    file_name = _safe_name(file_name)
    actual = file_name
    if actual.lower().endswith(DISABLED_SUFFIX):
        base = actual[: -len(DISABLED_SUFFIX)]
        old_path = os.path.join(shader_dir(game_dir), actual)
        new_path = os.path.join(shader_dir(game_dir), base)
        if os.path.exists(old_path) and not os.path.exists(new_path):
            os.rename(old_path, new_path)
        actual = base
    set_enabled(game_dir, actual, True)


def disable_shader(game_dir: str) -> None:
    """停用当前光影（只改 options.txt，文件保留）。"""
    set_enabled(game_dir, "", False)


def delete_shader(game_dir: str, file_name: str) -> None:
    """删除光影文件；若删的是当前启用的，顺手清空 options.txt 里的选择。"""
    file_name = _safe_name(file_name)
    full = os.path.join(shader_dir(game_dir), file_name)
    if os.path.isfile(full):
        os.remove(full)
    if current_shader(game_dir) == file_name:
        set_enabled(game_dir, "", False)


def add_shader(game_dir: str, src_path: str) -> str:
    """把本地光影 zip 复制进 shaderpacks，返回目标文件名。"""
    ensure_dir(game_dir)
    name = os.path.basename(src_path)
    dest = os.path.join(shader_dir(game_dir), name)
    if os.path.abspath(src_path) != os.path.abspath(dest):
        shutil.copy2(src_path, dest)
    return name
