"""几个到处都要用的文件小工具：目录大小、带重试的删除、options.txt 这类行的读写。

以前 instances / mojang / worlds / packs / shaders 各自抄了一份「遍历累加文件大小」，
shaders 和 packs 又各抄了一份 options.txt 读写；行为细节（重试、编码、换行）一旦改
就得改五处。集中到这里，谁要谁 import。
"""

from __future__ import annotations

import os
import shutil


def dir_size(path: str) -> int:
    """目录里所有文件的字节数之和；读不到的文件跳过（不抛异常）。"""
    total = 0
    for base, _dirs, files in os.walk(path):
        for name in files:
            try:
                total += os.path.getsize(os.path.join(base, name))
            except OSError:
                pass
    return total


def _retry_remove(function, path, excinfo) -> None:
    """被占用/只读的文件重试一次（Windows 上偶发，重试基本都能过）。"""
    try:
        os.chmod(path, 0o666)
    except OSError:
        pass
    try:
        function(path)
    except OSError:
        raise


def rmtree(path: str) -> None:
    """删目录：3.12+ 用 onexc，老 Python 退回 onerror（onerror 已弃用但不是所有版本都有）。"""
    try:
        shutil.rmtree(path, onexc=_retry_remove)
    except TypeError:
        shutil.rmtree(path, onerror=_retry_remove)


def read_lines(path: str) -> list:
    """读文本文件成行；文件不存在/读不了返回空列表（options.txt 的常态）。"""
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as handle:
            return handle.read().splitlines()
    except OSError:
        return []


def write_lines(path: str, lines: list) -> None:
    """统一 \n 换行写回去（游戏自己也按 \n 写，别混进 \r\n）。"""
    with open(path, "w", encoding="utf-8", newline="\n") as handle:
        handle.write("\n".join(lines) + "\n")
