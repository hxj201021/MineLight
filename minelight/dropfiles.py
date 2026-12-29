"""把文件拖进窗口就能拿到路径（Windows 的 WM_DROPFILES，纯 ctypes，不用第三方库）。

用法：

    dropfiles.accept(window, callback)   # callback(paths: list[str])
    dropfiles.release(window)            # 窗口销毁前调用，撤销挂钩

实现上有一条铁律：**WM_DROPFILES 的窗口过程里只记录路径，绝不碰 Tk**。
拖放是由系统在别人的线程里调进来的，那时候在过程里调 `after_idle` / 改控件
会踩到 _tkinter 释放 GIL 的时机，整个进程会直接 Fatal Python error 崩掉。
所以真正把文件加进去，交给窗口过程之外的一个 `after` 轮询去做。

只在 Windows 上有效；其它平台 accept() 直接返回 False，界面照常用「添加模组」按钮。
"""

from __future__ import annotations

import ctypes
import sys
from ctypes import wintypes

WM_DROPFILES = 0x0233
GWLP_WNDPROC = -4
POLL_MS = 150

_user32 = ctypes.WinDLL("user32", use_last_error=True) if sys.platform == "win32" else None
_shell32 = ctypes.WinDLL("shell32", use_last_error=True) if sys.platform == "win32" else None

_WNDPROC = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, wintypes.HWND, wintypes.UINT,
                              wintypes.WPARAM, wintypes.LPARAM)

if _user32 is not None:
    _user32.GetParent.argtypes = [wintypes.HWND]
    _user32.GetParent.restype = wintypes.HWND
    _user32.SetWindowLongPtrW.restype = ctypes.c_void_p
    _user32.SetWindowLongPtrW.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_void_p]
    _user32.CallWindowProcW.restype = ctypes.c_ssize_t
    _user32.CallWindowProcW.argtypes = [ctypes.c_void_p, wintypes.HWND, wintypes.UINT,
                                        wintypes.WPARAM, wintypes.LPARAM]
    _shell32.DragAcceptFiles.argtypes = [wintypes.HWND, wintypes.BOOL]
    _shell32.DragAcceptFiles.restype = None
    _shell32.DragQueryFileW.argtypes = [wintypes.HANDLE, wintypes.UINT,
                                        wintypes.LPWSTR, wintypes.UINT]
    _shell32.DragQueryFileW.restype = wintypes.UINT
    _shell32.DragFinish.argtypes = [wintypes.HANDLE]
    _shell32.DragFinish.restype = None

# 挂钩必须常驻，被 GC 掉就会崩：按 HWND 存一份
_hooks: dict[int, dict] = {}


def _read_drop(hdrop) -> list[str]:
    paths: list[str] = []
    try:
        count = _shell32.DragQueryFileW(hdrop, 0xFFFFFFFF, None, 0)
        for index in range(min(count, 512)):
            buffer = ctypes.create_unicode_buffer(2084)
            if _shell32.DragQueryFileW(hdrop, index, buffer, 2084):
                paths.append(buffer.value)
    finally:
        _shell32.DragFinish(hdrop)
    return paths


def accept(window, callback) -> bool:
    """让 window（Tk 的 Toplevel / Tk）接受文件拖放，放下时调用 callback(paths)。"""
    if _user32 is None:
        return False
    try:
        hwnd = int(window.winfo_id())
    except (AttributeError, ValueError, TypeError):
        return False
    if not hwnd:
        return False

    hook = _hooks.get(hwnd)
    if hook is not None:
        hook["callback"] = callback
        return True

    hook = {"hwnd": hwnd, "callback": callback, "old": None, "queue": [], "alive": True}

    def handler(h, msg, wparam, lparam_type):
        # 这里只做两件不碰 Tk 的事：取路径、塞进队列
        if msg == WM_DROPFILES:
            try:
                drops = _read_drop(wparam)
                if drops:
                    hook["queue"].append(drops)
            except Exception:  # noqa: BLE001 - 窗口过程里绝不能抛出去
                pass
            return 0
        return _user32.CallWindowProcW(hook["old"], h, msg, wparam, lparam_type)

    proc = _WNDPROC(handler)
    hook["proc"] = proc
    # SetWindowLongPtrW 会返回原过程，一次调用就换过去，窗口不会短暂失去过程
    old = _user32.SetWindowLongPtrW(hwnd, GWLP_WNDPROC, ctypes.cast(proc, ctypes.c_void_p))
    if not old:
        return False
    hook["old"] = old
    _hooks[hwnd] = hook
    _shell32.DragAcceptFiles(hwnd, True)
    parent = _user32.GetParent(hwnd)
    if parent:
        _shell32.DragAcceptFiles(parent, True)

    def poll() -> None:
        if not hook["alive"]:
            return
        try:
            while hook["queue"]:
                paths = hook["queue"].pop(0)
                try:
                    hook["callback"](paths)
                except Exception:  # noqa: BLE001 - 加文件失败不该把轮询打断
                    pass
            if not hook["alive"]:
                return
            window.after(POLL_MS, poll)
        except Exception:  # noqa: BLE001 - 窗口已经销毁
            hook["alive"] = False

    window.after(POLL_MS, poll)
    return True


def release(window) -> None:
    """窗口关掉前撤掉挂钩，把原来的窗口过程还回去。"""
    try:
        hwnd = int(window.winfo_id())
    except (AttributeError, ValueError, TypeError):
        return
    hook = _hooks.pop(hwnd, None)
    if not hook or _user32 is None:
        return
    hook["alive"] = False
    try:
        _shell32.DragAcceptFiles(hwnd, False)
        _user32.SetWindowLongPtrW(hwnd, GWLP_WNDPROC, ctypes.c_void_p(hook["old"]))
    except Exception:  # noqa: BLE001
        pass
