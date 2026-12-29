"""启动器提示音。

只依赖 Windows 自带的 winsound，非 Windows 直接静默返回，不会抛错。
音在后台线程里播，不会卡界面。
"""
import os
import threading

# (频率 Hz, 时长 ms)
PATTERNS = {
    "ok": [(880, 70), (1240, 110)],          # 装好了 / 下载完成
    "start": [(660, 70), (880, 70), (1240, 110)],  # 游戏起来了
    "warn": [(740, 110), (560, 150)],        # 取消 / 提醒
    "error": [(520, 130), (360, 190)],       # 失败
}

_muted = False


def set_muted(flag: bool) -> None:
    global _muted
    _muted = bool(flag)


def is_muted() -> bool:
    return _muted


def play(kind: str = "ok") -> bool:
    """播一段提示音，返回是否真的播了（非 Windows / 静音时为 False）。"""
    if _muted or os.name != "nt":
        return False
    notes = PATTERNS.get(kind) or PATTERNS["ok"]

    def run() -> None:
        try:
            import winsound
        except Exception:  # noqa: BLE001 - 某些精简环境没有 winsound
            return
        for freq, dur in notes:
            try:
                winsound.Beep(freq, dur)
            except Exception:  # noqa: BLE001 - 没有声卡 / 被禁用
                return

    threading.Thread(target=run, daemon=True).start()
    return True