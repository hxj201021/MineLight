# -*- coding: utf-8 -*-
"""MineLight · Qt 版（真毛玻璃外壳）。

和 Tk 版 2.1.1 并存：Tk 版功能完整，这一版先把主界面搬到 Qt —— Qt 的子控件
可以真正透明，配合「预模糊壁纸 + 半透明白膜」就是货真价实的磨砂玻璃，
Tk 里只能把面板刷成纯色。

首版覆盖：启动页（版本列表 / 版本详情 / 快捷操作 / 日志 / 真实启动）。
其余页面先给占位，逐页迁移。
"""

from __future__ import annotations

import json
import os
import re
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
import time
import traceback
import webbrowser
from datetime import datetime
from typing import TYPE_CHECKING

from PIL import Image, ImageEnhance, ImageFilter

from PySide6.QtCore import (QEasingCurve, QEvent, QPoint, QPropertyAnimation, QRect, QRectF,
                            QSize, Qt, QTimer, Signal)
from PySide6.QtGui import (QColor, QFont, QIcon, QImage, QPainter, QPainterPath, QPen,
                           QPixmap, QTextCursor)
from PySide6.QtWidgets import (QAbstractItemView, QApplication, QCheckBox, QComboBox,
                               QDialog, QFileDialog, QFrame, QGridLayout, QHBoxLayout,
                               QHeaderView, QInputDialog, QLabel, QLineEdit, QListWidget,
                               QListWidgetItem, QMenu, QMessageBox, QProgressBar,
                               QPushButton, QScrollArea, QSizePolicy, QSlider, QSpinBox,
                               QStackedWidget, QTableWidget, QTableWidgetItem, QTextEdit,
                               QVBoxLayout, QWidget)


# ---------------------------------------------------------------- 版本
# 一处定义：界面左上角、关于页、exe 文件属性、安装包版本号都读这里。
# 以前界面读的是 minelight.__version__（Tk 版的 2.1.1），Qt 版打包多少次都
# 显示 v2.1.1，和实际发布版本对不上。
APP_VERSION = "3.1.8"
APP_BUILD = "2026-12-31"


# ---------------------------------------------------------------- 路径与配置
def app_dir() -> str:
    if getattr(sys, "frozen", False):
        return os.path.dirname(os.path.abspath(sys.executable))
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


# 打包器需要静态看到这些运行时才 import 的模块，否则 onedir 里会漏掉
if TYPE_CHECKING:  # pragma: no cover
    from minelight import instances, launch, mojang  # noqa: F401

APP_DIR = app_dir()
if APP_DIR not in sys.path:
    sys.path.insert(0, APP_DIR)


def load_cfg() -> dict:
    path = os.environ.get("MINELIGHT_CONFIG") or os.path.join(APP_DIR, "config.json")
    try:
        with open(path, "r", encoding="utf-8") as fh:
            data = json.load(fh)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


CFG = load_cfg()

# 封面图与译文的落地目录：跟 config.json 同一层，打包后就在 exe 旁边
CACHE_DIR = os.path.join(APP_DIR, "cache")
ICON_DIR = os.path.join(CACHE_DIR, "icons")
TRANS_CACHE = os.path.join(CACHE_DIR, "translate.json")

# 启动游戏时传给客户端的 --language：显示名 → 语言代码。空代码 = 不插手，跟着 options.txt 走。
# 默认 zh_cn，也就是 PCL 那种「装完进游戏就是中文」，不用先去 Options 里翻。
GAME_LANGS = (
    ("简体中文", "zh_cn"),
    ("繁体中文", "zh_tw"),
    ("English", "en_us"),
    ("跟随游戏内设置", ""),
)
GAME_LANG_DEFAULT = "zh_cn"


def _lang_label(code: str) -> str:
    for label, value in GAME_LANGS:
        if value == code:
            return label
    return GAME_LANGS[0][0]


def _lang_code(label: str) -> str:
    for text, value in GAME_LANGS:
        if text == label:
            return value
    return GAME_LANG_DEFAULT


def _size_text(size: float) -> str:
    """目录大小说人话：小的按 KB，中等的 MB，大的 GB（别都缩成 0 MB）。"""
    size = float(size or 0)
    if size >= 1024 ** 3:
        return "%.1f GB" % (size / 1024 ** 3)
    if size >= 1024 ** 2:
        return "%.0f MB" % (size / 1024 ** 2)
    return "%.0f KB" % max(0.0, size / 1024)


def _wall_conf() -> dict:
    """壁纸配置统一成 dict：老 config 里存的是一个路径字符串，别让设置页崩在 .get() 上。"""
    raw = CFG.get("wallpaper")
    if isinstance(raw, str):
        raw = {"path": raw}
    if not isinstance(raw, dict):
        raw = {}
    raw.setdefault("path", "")
    raw.setdefault("dim", 38)
    raw.setdefault("blur", 6)
    CFG["wallpaper"] = raw
    return raw


def _squash(text: str) -> str:
    """去掉空格和标点，用来判断「译文和原文其实是一个东西」。"""
    return re.sub(r"[\s\W_]+", "", text or "", flags=re.UNICODE).casefold()


def _zh_head(hit: dict, limit: int = 0) -> str:
    """列表第一行：中文名（原文）。原文本来就是中文、或译文跟原文没差别，就只留一个。"""
    title = str(hit.get("title") or "").strip()
    zh = str(hit.get("_zh_title") or "").strip()
    if limit and len(title) > limit:
        title = title[:limit]
    if not zh or not re.search(r"[A-Za-z]", title):
        return title
    squashed = _squash(zh)
    if not squashed or squashed == _squash(title):
        return title
    if "(" in title or "（" in title:
        # 原文自己带括号，再套一层括号会读晕，改用竖线隔开
        return "%s ｜ %s" % (zh, title)
    return "%s（%s）" % (zh, title)

THEMES = {
    "light": dict(
        film=(255, 255, 255, 0.12), border=(255, 255, 255, 0.50),
        title_film=(10, 13, 18, 0.26),
        text="#1f2329", sub="#39424f", muted="#4f5a67",
        accent="#0f82ff", accent_hover="#2b91ff", accent_down="#0a6bd6",
        accent_fg="#ffffff",
        row_hover=(255, 255, 255, 0.26), row_sel=(255, 255, 255, 0.44),
        field=(255, 255, 255, 0.22), field_border=(255, 255, 255, 0.55),
        err="#d92d20", ok="#127c4a", warn="#a35c00",
        btn_ghost=(255, 255, 255, 0.12), btn_ghost_hover=(255, 255, 255, 0.24),
        log_bg=(255, 255, 255, 0.06),
    ),
    "dark": dict(
        film=(18, 20, 24, 0.52), border=(255, 255, 255, 0.13),
        title_film=(8, 10, 13, 0.52),
        text="#e9edf2", sub="#c2ccd8", muted="#9aa5b1",
        accent="#3ddc84", accent_hover="#55e596", accent_down="#1fa85f",
        accent_fg="#07140d",
        row_hover=(255, 255, 255, 0.07), row_sel=(255, 255, 255, 0.14),
        field=(255, 255, 255, 0.07), field_border=(255, 255, 255, 0.16),
        err="#ff7b7b", ok="#5ee08a", warn="#f0b24a",
        btn_ghost=(255, 255, 255, 0.06), btn_ghost_hover=(255, 255, 255, 0.14),
        log_bg=(0, 0, 0, 0.20),
    ),
}

TH = THEMES["dark" if str(CFG.get("theme") or "").lower() == "dark" else "light"]
FONT_FAMILY = "Microsoft YaHei UI"


def _pixmap(im: Image.Image) -> QPixmap:
    w, h = im.size
    data = im.tobytes("raw", "RGB")
    image = QImage(data, w, h, w * 3, QImage.Format_RGB888)
    return QPixmap.fromImage(image.copy())


class Backdrop:
    """整窗壁纸：raw 是压暗后的原图，blur 是给玻璃面板取样用的模糊图。

    性能记录（2026-12-31 实测，1080p 壁纸缩到 1180x800）：整段只要 0.16 秒
    （缩放 0.05 / 压暗 0.01 / 模糊 0.07 / 提亮 0.01）。试过把压暗换成 256 项
    查表、把成品图缓存到磁盘，前者省 0.007 秒、后者省 0.1 秒，都在 3% 以内，
    不值得多一套缓存文件和失效逻辑，所以保持原样。启动慢的地方在框架导入和
    界面构建，不在这里。
    """

    def __init__(self) -> None:
        self.raw: QPixmap | None = None
        self.blur: QPixmap | None = None
        self._im: Image.Image | None = None
        self._size = (0, 0)
        wall = _wall_conf()
        self._dim = int(wall["dim"])
        self._blur = int(wall["blur"])
        # 玻璃面板比背后的壁纸亮一点点，才有「一片玻璃压在上面」的层次
        self._lift = 1.10 if TH is THEMES["light"] else 1.05
        self._load(str(wall["path"] or ""))

    def _load(self, path: str) -> None:
        im = None
        if path and os.path.exists(path):
            try:
                im = Image.open(path).convert("RGB")
            except Exception:  # noqa: BLE001 - 图坏了就当没有壁纸
                im = None
        self._im = im or self._gradient()

    @staticmethod
    def _gradient() -> Image.Image:
        w, h = 960, 600
        column = Image.new("RGB", (1, h))
        for y in range(h):
            t = y / max(1, h - 1)
            column.putpixel((0, y), (int(30 + 20 * t), int(36 + 26 * t),
                                     int(48 + 34 * t)))
        return column.resize((w, h))

    def resize_to(self, w: int, h: int, force: bool = False) -> None:
        if w <= 0 or h <= 0 or (not force and (w, h) == self._size):
            return
        self._size = (w, h)
        im = self._im or self._gradient()
        ratio = max(w / im.width, h / im.height)
        nw = max(w, int(im.width * ratio + 0.5))
        nh = max(h, int(im.height * ratio + 0.5))
        base = im.resize((nw, nh), Image.LANCZOS)
        left, top = (nw - w) // 2, (nh - h) // 2
        base = base.crop((left, top, left + w, top + h))
        dimf = 1.0 - max(0, min(85, self._dim)) / 100.0
        if dimf < 1.0:
            base = base.point(lambda v: int(v * dimf))
        self.raw = _pixmap(base)
        # 磨砂感靠这一层：模糊半径比用户设置的虚化更狠
        radius = max(8.0, float(self._blur) * 3.0)
        frosted = base.filter(ImageFilter.GaussianBlur(radius))
        self.blur = _pixmap(ImageEnhance.Brightness(frosted).enhance(self._lift))


class GlassPanel(QWidget):
    """一块磨砂玻璃：先画自身区域对应的模糊壁纸，再盖一层薄膜和白边。"""

    def __init__(self, win: "MainWindow", radius: int = 14, film=None,
                 border=None, tint: float = 1.0, parent=None):
        super().__init__(parent)
        self.win = win
        self.radius = radius
        self.film = film or TH["film"]
        self.border = border or TH["border"]
        self.tint = tint
        self.setAttribute(Qt.WA_NoSystemBackground, True)

    def paintEvent(self, event) -> None:  # noqa: N802 - Qt 命名
        radius = self.radius
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        path = QPainterPath()
        path.addRoundedRect(QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5),
                            radius, radius)
        painter.setClipPath(path)
        pm = self.win.backdrop.blur
        if pm is not None:
            gp = self.mapTo(self.win, QPoint(0, 0))
            painter.drawPixmap(self.rect(), pm,
                               QRect(gp.x(), gp.y(), self.width(), self.height()))
        else:
            painter.fillRect(self.rect(), QColor(255, 255, 255, 120))
        f = self.film
        painter.fillPath(path, QColor(f[0], f[1], f[2],
                                      int(f[3] * 255 * self.tint)))
        painter.setClipping(False)
        b = self.border
        painter.setPen(QPen(QColor(b[0], b[1], b[2], int(b[3] * 255)), 1))
        painter.drawRoundedRect(QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5),
                                radius, radius)


class NavButton(QWidget):
    """左侧导航项：自绘活动条 + 半透明底。"""

    clicked = Signal(str)

    def __init__(self, key: str, icon: str, label: str, win: "MainWindow",
                 parent=None):
        super().__init__(parent)
        self.key = key
        self.icon = icon
        self.label = label
        self.win = win
        self.active = False
        self.hover = False
        self.setFixedHeight(42)
        self.setCursor(Qt.PointingHandCursor)

    def set_active(self, value: bool) -> None:
        if self.active != value:
            self.active = value
            self.update()

    def enterEvent(self, event) -> None:  # noqa: N802
        self.hover = True
        self.update()

    def leaveEvent(self, event) -> None:  # noqa: N802
        self.hover = False
        self.update()

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.LeftButton:
            self.clicked.emit(self.key)

    def paintEvent(self, event) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        rect = QRectF(self.rect()).adjusted(0, 2, 0, -2)
        path = QPainterPath()
        path.addRoundedRect(rect, 9, 9)
        if self.active:
            f = TH["row_sel"]
            painter.fillPath(path, QColor(f[0], f[1], f[2], int(f[3] * 255)))
            painter.fillRect(QRectF(0, 4, 3.5, self.height() - 8),
                             QColor(TH["accent"]))
        elif self.hover:
            f = TH["row_hover"]
            painter.fillPath(path, QColor(f[0], f[1], f[2], int(f[3] * 255)))
        painter.setPen(QColor(TH["accent"] if self.active else TH["sub"]))
        icon_font = QFont(FONT_FAMILY, 11)
        painter.setFont(icon_font)
        painter.drawText(QRectF(16, 0, 22, self.height()),
                         Qt.AlignVCenter | Qt.AlignLeft, self.icon)
        painter.setPen(QColor(TH["text"]))
        painter.setFont(QFont(FONT_FAMILY, 10, QFont.DemiBold if self.active else QFont.Normal))
        painter.drawText(QRectF(44, 0, self.width() - 52, self.height()),
                         Qt.AlignVCenter | Qt.AlignLeft, self.label)


class LaunchButton(QPushButton):
    """启动按钮：启动过程中在文字右侧画一段转圈的弧，跟 PCL 的启动转圈一个意思。

    只用 paintEvent 叠画，不塞子控件，所以按钮尺寸变化、换主题都不用额外处理。
    """

    def __init__(self, text: str, parent=None) -> None:
        super().__init__(text, parent)
        self._busy = False
        self._angle = 0
        self._timer = QTimer(self)
        self._timer.setInterval(40)
        self._timer.timeout.connect(self._tick)

    def set_busy(self, value: bool) -> None:
        value = bool(value)
        if value == self._busy:
            return
        self._busy = value
        if value:
            self._timer.start()
        else:
            self._timer.stop()
        self.update()

    def _tick(self) -> None:
        self._angle = (self._angle + 30) % 360
        self.update()

    def paintEvent(self, event) -> None:  # noqa: N802 - Qt 命名
        super().paintEvent(event)
        if not self._busy:
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        pen = QPen(QColor(TH["accent_fg"]))
        pen.setWidth(2)
        pen.setCapStyle(Qt.RoundCap)
        painter.setPen(pen)
        size = 16.0
        x = self.width() - size - 26
        y = (self.height() - size) / 2
        painter.drawArc(QRectF(x, y, size, size), (-self._angle) * 16, 110 * 16)


class VersionRow(QWidget):
    """版本列表的一行：名称 + 副标题，选中左侧有 accent 条。"""

    clicked = Signal(object)

    def __init__(self, data: dict, win: "MainWindow", parent=None):
        super().__init__(parent)
        self.data = data
        self.win = win
        self.selected = False
        self.hover = False
        self.setFixedHeight(64)
        self.setCursor(Qt.PointingHandCursor)

    def set_selected(self, value: bool) -> None:
        if self.selected != value:
            self.selected = value
            self.update()

    def enterEvent(self, event) -> None:  # noqa: N802
        self.hover = True
        self.update()

    def leaveEvent(self, event) -> None:  # noqa: N802
        self.hover = False
        self.update()

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.LeftButton:
            self.clicked.emit(self.data)

    def paintEvent(self, event) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        rect = QRectF(self.rect()).adjusted(4, 2, -4, -2)
        path = QPainterPath()
        path.addRoundedRect(rect, 9, 9)
        if self.selected:
            f = TH["row_sel"]
            painter.fillPath(path, QColor(f[0], f[1], f[2], int(f[3] * 255)))
            painter.fillRect(QRectF(4, 12, 3.5, self.height() - 24),
                             QColor(TH["accent"]))
        elif self.hover:
            f = TH["row_hover"]
            painter.fillPath(path, QColor(f[0], f[1], f[2], int(f[3] * 255)))
        painter.setPen(QColor(TH["text"]))
        painter.setFont(QFont(FONT_FAMILY, 11, QFont.DemiBold))
        painter.drawText(QRectF(18, 8, self.width() - 90, 24),
                         Qt.AlignVCenter | Qt.AlignLeft, self.data.get("name") or "")
        painter.setPen(QColor(TH["sub"]))
        painter.setFont(QFont(FONT_FAMILY, 9))
        painter.drawText(QRectF(18, 32, self.width() - 90, 20),
                         Qt.AlignVCenter | Qt.AlignLeft,
                         self.data.get("subtitle") or "")
        if self.data.get("pcl"):
            painter.setPen(QColor(TH["muted"]))
            painter.setFont(QFont(FONT_FAMILY, 8))
            painter.drawText(QRectF(self.width() - 54, 20, 40, 20),
                             Qt.AlignVCenter | Qt.AlignRight, "PCL")


_VER_RE = re.compile(r"(\d+\.\d+(?:\.\d+)?)")


def _mc_version(name: str, data: dict) -> str:
    """从版本 json 里挖出真实的游戏版本（1.20.1 / 26.4.1 这种）。

    原版 json 的 id 就是游戏版本；Fabric / Forge / Quilt 的 id 是
    fabric-loader-0.20.1-1.20.1 这类装载器 id，真实游戏版本在
    clientVersion 或 inheritsFrom 里。这里以前直接用 id，
    导致下载页的「游戏版本」变成一长串装载器 id，按版本筛选全失效。
    """
    for key in ("clientVersion", "inheritsFrom"):
        value = str(data.get(key) or "").strip()
        hit = _VER_RE.search(value)
        if hit:
            return hit.group(1)
    hit = _VER_RE.search(str(name or ""))
    return hit.group(1) if hit else ""


def _kind_of(name: str, data: dict) -> str:
    main = str(data.get("mainClass") or "").lower()
    hints = (("neoforge", "NeoForge"), ("quilt", "Quilt"),
             ("fabric", "Fabric"), ("forge", "Forge"))
    for needle, label in hints:
        if needle in main:
            return label
    joined = " ".join(str(item.get("name") or "")
                      for item in (data.get("libraries") or [])
                      if isinstance(item, dict)).lower()
    for needle, label in hints:
        if needle in joined:
            return label
    lower = name.lower()
    for needle, label in hints:
        if needle in lower:
            return label
    return "原版"


class MainWindow(QWidget):
    sig_log = Signal(str, str)
    sig_status = Signal(str)
    sig_progress = Signal(float)
    sig_launching = Signal(bool)
    sig_launch_result = Signal(bool)   # True = 游戏进程已经起来了
    sig_game_exit = Signal(int)        # 游戏进程退出：0 = 正常
    sig_delete_done = Signal(str, int)  # 删除版本/整合包结束：(key, 1=失败)
    sig_update = Signal(dict)          # 检查更新的结果（后台线程 → 主线程）
    sig_crash = Signal(dict)           # 异常退出后的崩溃归因（后台线程 → 主线程）

    PAGES = [
        ("launch", "▶", "启动游戏"),
        ("versions", "▤", "版本设置"),
        ("download", "↓", "下载"),
        ("online", "⇄", "联机"),
        ("settings", "⚙", "设置"),
        ("about", "ⓘ", "关于"),
    ]

    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle("MineLight 启动器")
        self.setWindowFlags(Qt.FramelessWindowHint | Qt.Window)
        self.resize(1180, 800)
        self.setMinimumSize(980, 680)
        self.setAcceptDrops(True)          # 拖 .jar / 整合包进窗口
        self.backdrop = Backdrop()
        self.backdrop.resize_to(1180, 800, force=True)

        self._drag = None
        self._rows: list[VersionRow] = []
        self._selected = None
        self._launching = False
        self._all_rows: list[dict] = []

        # 译文磁盘缓存：不加载的话每次开启动器都要重新翻一遍，列表会一直闪英文
        try:
            from minelight import translate
            translate.load_cache(TRANS_CACHE)
        except Exception:  # noqa: BLE001 - 缓存读不了只是多走几次网络
            pass

        self._resize_timer = QTimer(self)
        self._resize_timer.setSingleShot(True)
        self._resize_timer.timeout.connect(self._apply_resize)

        self.sig_log.connect(self.append_log)
        self.sig_status.connect(self.set_status)
        self.sig_progress.connect(self.set_progress)
        self.sig_launching.connect(self._on_launching)
        self.sig_launch_result.connect(self._on_launch_result)
        self.sig_game_exit.connect(self._on_game_exit)
        self.sig_delete_done.connect(self._on_delete_done)
        self.sig_update.connect(self._on_update)
        self.sig_crash.connect(self._on_crash_report)
        self._upd_busy = False
        self._upd_manual = False
        # 窗口先出来，3.5 秒后再问更新源，不跟启动抢时间
        QTimer.singleShot(3500, self._auto_check_update)
        self._game = None
        self._stopping_game = False
        self._launch_anim_on = False
        self._launch_failed = False
        self._geom_before = None
        self._geo_a = None
        self._aper_a = None

        self._build_ui()
        self.refresh_versions()
        self.log("MineLight Qt 版已就绪（界面原型：启动页已迁移）")

    def closeEvent(self, event) -> None:  # noqa: N802
        # 安装 / 下载跑到一半直接 exit 会留下半成品版本目录（json 写好了、jar 没下完），
        # 下次启动只能重装；游戏还在跑时退出也会让它的日志尾巴断掉。先拦一句。
        busy = bool(getattr(self, "_dl_installing", False))
        running = getattr(self, "_game", None) is not None and self._game.is_running()
        if busy or running:
            what = "、".join(x for x, on in (("下载 / 安装任务", busy), ("正在运行的游戏", running)) if on)
            box = QMessageBox(self)
            box.setWindowTitle("还有任务没结束")
            box.setText("%s 还在进行。\n现在退出会把它中断，没装完的版本可能得重装。" % what)
            box.setInformativeText("想继续的话点「先不退出」。")
            box.setIcon(QMessageBox.Warning)
            go_on = box.addButton("仍然退出", QMessageBox.DestructiveRole)
            box.addButton("先不退出", QMessageBox.RejectRole)
            box.setDefaultButton(box.buttons()[1])
            box.exec()
            if box.clickedButton() is not go_on:
                event.ignore()
                return
        try:
            from minelight import translate
            translate.save_cache()
        except Exception:  # noqa: BLE001 - 关窗口时的写盘失败不该拦着退出
            pass
        super().closeEvent(event)

    # ---------------------------------------------------------------- 外观
    def paintEvent(self, event) -> None:  # noqa: N802
        painter = QPainter(self)
        pm = self.backdrop.raw
        if pm is not None:
            painter.drawPixmap(0, 0, pm)
        else:
            painter.fillRect(self.rect(), QColor("#181a1e"))

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        self._resize_timer.start(140)

    def _apply_resize(self) -> None:
        self.backdrop.resize_to(self.width(), self.height())
        self.update()

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.LeftButton and event.position().y() < 50:
            self._drag = (event.globalPosition().toPoint()
                          - self.frameGeometry().topLeft())
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:  # noqa: N802
        if self._drag and (event.buttons() & Qt.LeftButton):
            self.move(event.globalPosition().toPoint() - self._drag)
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        self._drag = None
        super().mouseReleaseEvent(event)

    def mouseDoubleClickEvent(self, event) -> None:  # noqa: N802
        if event.position().y() < 50:
            self.showNormal() if self.isMaximized() else self.showMaximized()

    # ---------------------------------------------------------------- 构建
    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        root.addWidget(self._build_titlebar())

        body = QHBoxLayout()
        body.setContentsMargins(18, 12, 18, 16)
        body.setSpacing(16)
        root.addLayout(body, 1)
        body.addWidget(self._build_sidebar(), 0)

        self.stack = QStackedWidget()
        self.stack.setStyleSheet("background: transparent;")
        body.addWidget(self.stack, 1)

        self.stack.addWidget(self._build_launch_page())
        for key, _icon, label in self.PAGES[1:]:
            if key == "settings":
                self.stack.addWidget(SettingsPage(self))
            elif key == "versions":
                self.stack.addWidget(VersionsPage(self))
            elif key == "download":
                self.stack.addWidget(DownloadPage(self))
            elif key == "online":
                self.stack.addWidget(OnlinePage(self))
            elif key == "about":
                self.stack.addWidget(AboutPage(self))

    def _build_titlebar(self) -> QWidget:
        bar = GlassPanel(self, radius=0, film=TH["title_film"], border=(18, 22, 28, 0.14))
        bar.setFixedHeight(48)
        lay = QHBoxLayout(bar)
        lay.setContentsMargins(18, 0, 10, 0)
        lay.setSpacing(10)

        logo = QLabel("◈")
        logo.setStyleSheet("color: %s;" % TH["accent"])
        logo.setFont(QFont(FONT_FAMILY, 14, QFont.Bold))
        title = QLabel("MineLight 启动器")
        title.setStyleSheet("color: %s;" % TH["text"])
        title.setFont(QFont(FONT_FAMILY, 10, QFont.DemiBold))
        lay.addWidget(logo)
        lay.addWidget(title)
        lay.addStretch(1)
        for text, slot in (("—", self.showMinimized),
                           ("▢", self._toggle_max),
                           ("✕", self.close)):
            btn = QPushButton(text)
            btn.setFixedSize(40, 30)
            btn.setCursor(Qt.PointingHandCursor)
            hover = "rgba(232,17,35,0.85)" if text == "✕" else "rgba(255,255,255,0.22)"
            btn.setStyleSheet(
                "QPushButton{background: transparent; border:none; color:%s;"
                " font-size:12px; border-radius:7px;}"
                "QPushButton:hover{background:%s;}" % (TH["text"], hover))
            btn.clicked.connect(slot)
            lay.addWidget(btn)
        return bar

    def _toggle_max(self) -> None:
        self.showNormal() if self.isMaximized() else self.showMaximized()

    # ------------------------------------------------------------ 配置与热更新
    def save_config(self) -> bool:
        path = os.environ.get("MINELIGHT_CONFIG") or os.path.join(APP_DIR, "config.json")
        try:
            with open(path, "w", encoding="utf-8") as fh:
                json.dump(CFG, fh, ensure_ascii=False, indent=2)
            return True
        except OSError as exc:  # noqa: BLE001
            self.log("配置保存失败：%s" % exc, "err")
            return False

    def reload_wallpaper(self) -> None:
        """壁纸/压暗/虚化改了以后重做整窗底图，立即生效。"""
        self.backdrop = Backdrop()
        self.backdrop.resize_to(self.width(), self.height(), force=True)
        self.update()

    def _selftest(self) -> None:
        """自检：切深色主题 + 换一张测试壁纸，验证两条热更新链路。"""
        CFG["theme"] = "dark"
        self.rebuild_ui()
        test_img = os.path.join(os.environ.get("TEMP") or ".", "ml_test_wall.png")
        try:
            Image.new("RGB", (1600, 1000), (26, 62, 112)).save(test_img)
            wall = _wall_conf()
            wall["path"] = test_img
            wall["dim"] = 10
            wall["blur"] = 4
            self.reload_wallpaper()
        except Exception as exc:  # noqa: BLE001
            self.log("自检换壁纸失败：%s" % exc, "err")
        self.log("自检：已切深色主题 + 换测试壁纸", "ok")

    def _drop_layout(self, layout) -> None:
        """把一棵 layout 连根拆掉：碰到嵌套 layout 要递归进去，不能只取 widget。

        之前只拿 item.widget()，而根 layout 里有一个 body（QHBoxLayout）装着侧栏和
        整个 stack，item.widget() 对它返回 None，于是这一整块被跳过——侧栏、页面
        stack、六个页面全都还挂在窗口上按旧坐标画。切主题重建后就成了「新界面压着
        旧界面」的一层鬼影（深色底下露浅色）。现在递归拆，嵌套 layout 里的控件也断
        父级等回收。
        """
        while layout.count():
            item = layout.takeAt(0)
            child = item.layout()
            if child is not None:
                self._drop_layout(child)
                child.deleteLater()
                continue
            widget = item.widget()
            if widget is not None:
                widget.hide()
                widget.setParent(None)
                widget.deleteLater()

    def rebuild_ui(self) -> None:
        """切主题要整窗重建：颜色常量是模块级的，控件都按旧颜色画过一遍。"""
        global TH
        TH = THEMES["dark" if str(CFG.get("theme") or "").lower() == "dark"
                    else "light"]
        index = self.stack.currentIndex() if hasattr(self, "stack") else 0
        log_text = self.logview.toPlainText() if hasattr(self, "logview") else ""
        # 记下重建前直接挂在窗口上的控件；重建完还挂在窗口上的，就是没被新界面接管的旧件
        before = self.findChildren(QWidget, options=Qt.FindDirectChildrenOnly)
        old = self.layout()
        if old is not None:
            self._drop_layout(old)
            # 旧 layout 必须真的从 self 上摘掉，否则新 QVBoxLayout(self) 会被 Qt 忽略
            holder = QWidget(self)
            holder.setLayout(old)
            holder.hide()
            holder.deleteLater()
        self._build_ui()
        for widget in before:
            if widget.parent() is self:
                widget.hide()
                widget.setParent(None)
                widget.deleteLater()
        index = max(0, min(index, self.stack.count() - 1))
        self.switch_page(self.PAGES[index][0])
        self.reload_wallpaper()
        if log_text:
            self.logview.setPlainText(log_text)

    def _build_sidebar(self) -> QWidget:
        panel = GlassPanel(self, radius=16)
        panel.setFixedWidth(196)
        lay = QVBoxLayout(panel)
        lay.setContentsMargins(10, 16, 10, 12)
        lay.setSpacing(4)

        brand = QHBoxLayout()
        brand.setContentsMargins(8, 0, 0, 0)
        brand.setSpacing(10)
        mark = QLabel("◈")
        mark.setStyleSheet("color: %s;" % TH["accent"])
        mark.setFont(QFont(FONT_FAMILY, 22, QFont.Bold))
        col = QVBoxLayout()
        col.setSpacing(0)
        name = QLabel("MineLight")
        name.setStyleSheet("color: %s;" % TH["text"])
        name.setFont(QFont(FONT_FAMILY, 14, QFont.Bold))
        ver = QLabel("v" + _version())
        ver.setStyleSheet("color: %s;" % TH["muted"])
        ver.setFont(QFont(FONT_FAMILY, 8))
        col.addWidget(name)
        col.addWidget(ver)
        brand.addWidget(mark)
        brand.addLayout(col)
        lay.addLayout(brand)
        lay.addSpacing(10)

        self.nav_buttons = {}
        for key, icon, label in self.PAGES:
            btn = NavButton(key, icon, label, self)
            btn.clicked.connect(self.switch_page)
            self.nav_buttons[key] = btn
            lay.addWidget(btn)
        lay.addStretch(1)

        self.account_label = QLabel(_account_text())
        self.account_label.setStyleSheet("color: %s;" % TH["sub"])
        self.account_label.setFont(QFont(FONT_FAMILY, 9))
        self.account_label.setContentsMargins(10, 6, 0, 0)
        lay.addWidget(self.account_label)
        switch = QPushButton("切换账号")
        switch.setStyleSheet(self._ghost_btn_css())
        switch.setCursor(Qt.PointingHandCursor)
        switch.setFixedHeight(32)
        switch.clicked.connect(self.switch_account)
        lay.addWidget(switch)
        self.nav_buttons["launch"].set_active(True)
        return panel

    def _ghost_btn_css(self) -> str:
        f = TH["btn_ghost"]
        h = TH["btn_ghost_hover"]
        return ("QPushButton{background: rgba(%d,%d,%d,%.2f); border:none;"
                " border-radius:8px; color:%s; padding:0 10px;}"
                "QPushButton:hover{background: rgba(%d,%d,%d,%.2f);}"
                % (f[0], f[1], f[2], f[3], TH["text"], h[0], h[1], h[2], h[3]))

    def _build_launch_page(self) -> QWidget:
        page = QWidget()
        page.setStyleSheet("background: transparent;")
        lay = QVBoxLayout(page)
        lay.setContentsMargins(0, 2, 0, 0)
        lay.setSpacing(14)

        head = QHBoxLayout()
        head.setSpacing(10)
        title = QLabel("启动游戏")
        title.setStyleSheet("color: %s;" % TH["text"])
        title.setFont(QFont(FONT_FAMILY, 20, QFont.Bold))
        sub = QLabel("选一个版本，点启动")
        sub.setStyleSheet("color: %s;" % TH["sub"])
        sub.setFont(QFont(FONT_FAMILY, 10))
        head.addWidget(title)
        head.addWidget(sub, 0, Qt.AlignBottom)
        head.addStretch(1)
        lay.addLayout(head)

        upper = QHBoxLayout()
        upper.setSpacing(16)
        lay.addLayout(upper, 1)
        upper.addWidget(self._build_version_card(), 0)

        right = QVBoxLayout()
        right.setSpacing(14)
        upper.addLayout(right, 1)
        right.addWidget(self._build_detail_card(), 0)
        right.addWidget(self._build_quick_card(), 0)
        right.addWidget(self._build_tip(), 0)
        right.addStretch(1)
        right.addWidget(self._build_launch_button(), 0)

        lay.addWidget(self._build_log_card(), 0)
        lay.addLayout(self._build_statusbar())
        return page
    def _build_version_card(self) -> QWidget:
        card = GlassPanel(self, radius=16)
        card.setFixedWidth(340)
        lay = QVBoxLayout(card)
        lay.setContentsMargins(14, 14, 14, 14)
        lay.setSpacing(10)

        head = QHBoxLayout()
        cap = QLabel("游戏版本")
        cap.setStyleSheet("color: %s;" % TH["text"])
        cap.setFont(QFont(FONT_FAMILY, 11, QFont.DemiBold))
        self.filter_hint = QLabel("")
        self.filter_hint.setStyleSheet("color: %s;" % TH["muted"])
        self.filter_hint.setFont(QFont(FONT_FAMILY, 9))
        head.addWidget(cap)
        head.addStretch(1)
        head.addWidget(self.filter_hint)
        lay.addLayout(head)

        self.search = QLineEdit()
        self.search.setPlaceholderText("搜索版本…")
        f = TH["field"]
        b = TH["field_border"]
        self.search.setStyleSheet(
            "QLineEdit{background: rgba(%d,%d,%d,%.2f); border:1px solid rgba(%d,%d,%d,%.2f);"
            " border-radius:9px; padding:7px 10px; color:%s; selection-background-color:%s;}"
            % (f[0], f[1], f[2], f[3], b[0], b[1], b[2], b[3], TH["text"], TH["accent"]))
        self.search.textChanged.connect(self._apply_filter)
        lay.addWidget(self.search)

        self.list_host, self.list_lay = self._scroll_area()
        lay.addWidget(self.list_host, 1)

        foot = QHBoxLayout()
        foot.setSpacing(8)
        install = QPushButton("+ 安装新版本")
        install.setFixedHeight(40)
        install.setCursor(Qt.PointingHandCursor)
        install.setStyleSheet(self._accent_css(compact=True))
        install.clicked.connect(self._goto_install)
        refresh = QPushButton("刷新")
        refresh.setFixedHeight(40)
        refresh.setCursor(Qt.PointingHandCursor)
        refresh.setStyleSheet(self._ghost_btn_css())
        refresh.clicked.connect(self.refresh_versions)
        foot.addWidget(install, 3)
        foot.addWidget(refresh, 1)
        lay.addLayout(foot)
        return card

    def _scroll_area(self):
        host = QScrollArea()
        host.setWidgetResizable(True)
        host.setFrameShape(QFrame.NoFrame)
        host.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        host.setStyleSheet(
            "QScrollArea{background: transparent; border:none;}"
            "QScrollBar:vertical{background: transparent; width:8px; margin:0;}"
            "QScrollBar::handle:vertical{background: rgba(255,255,255,0.45);"
            " border-radius:4px; min-height:24px;}"
            "QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical{height:0;}"
            "QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical{background: transparent;}")
        host.viewport().setStyleSheet("background: transparent;")
        inner = QWidget()
        inner.setStyleSheet("background: transparent;")
        lay = QVBoxLayout(inner)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(2)
        lay.addStretch(1)
        host.setWidget(inner)
        return host, lay

    def _build_detail_card(self) -> QWidget:
        card = GlassPanel(self, radius=16)
        lay = QVBoxLayout(card)
        lay.setContentsMargins(16, 14, 16, 14)
        lay.setSpacing(6)
        self.detail_name = QLabel("—")
        self.detail_name.setStyleSheet("color: %s;" % TH["text"])
        self.detail_name.setFont(QFont(FONT_FAMILY, 19, QFont.Bold))
        self.detail_meta = QLabel("")
        self.detail_meta.setStyleSheet("color: %s;" % TH["sub"])
        self.detail_meta.setFont(QFont(FONT_FAMILY, 9))
        self.detail_note = QLabel("")
        self.detail_note.setStyleSheet("color: %s;" % TH["muted"])
        self.detail_note.setFont(QFont(FONT_FAMILY, 9))
        self.detail_note.setWordWrap(True)
        lay.addWidget(self.detail_name)
        lay.addWidget(self.detail_meta)
        lay.addWidget(self.detail_note)
        return card

    def _build_quick_card(self) -> QWidget:
        card = GlassPanel(self, radius=16)
        lay = QVBoxLayout(card)
        lay.setContentsMargins(16, 14, 16, 14)
        lay.setSpacing(8)
        cap = QLabel("快捷操作")
        cap.setStyleSheet("color: %s;" % TH["text"])
        cap.setFont(QFont(FONT_FAMILY, 11, QFont.DemiBold))
        lay.addWidget(cap)
        grid = QHBoxLayout()
        grid.setSpacing(8)
        for row in (("版本设置", "模组管理", "整合包"),
                    ("游戏目录", "结束游戏", "删除版本")):
            line = QHBoxLayout()
            line.setSpacing(8)
            for label in row:
                btn = QPushButton(label)
                btn.setFixedHeight(38)
                btn.setCursor(Qt.PointingHandCursor)
                btn.setStyleSheet(self._ghost_btn_css())
                if label == "删除版本":
                    btn.setStyleSheet(self._ghost_btn_css() + "QPushButton{color:%s;}"
                                      % TH["err"])
                if label == "结束游戏":
                    btn.clicked.connect(lambda _=False: self.stop_game())
                elif label == "删除版本":
                    btn.clicked.connect(lambda _=False: self.delete_version())
                elif label == "版本设置":
                    btn.clicked.connect(lambda _=False: self.switch_page("versions"))
                elif label == "模组管理":
                    btn.clicked.connect(lambda _=False: self._goto_download("manage"))
                elif label == "整合包":
                    btn.clicked.connect(lambda _=False: self._goto_download("pack"))
                elif label == "游戏目录":
                    btn.clicked.connect(lambda _=False: self._open_game_dir())
                line.addWidget(btn)
            grid.addLayout(line)
        lay.addLayout(grid)
        check = QPushButton("版本自检（检查文件完整性）")
        check.setFixedHeight(38)
        check.setCursor(Qt.PointingHandCursor)
        check.setStyleSheet(self._ghost_btn_css())
        check.clicked.connect(lambda _=False: self.open_selfcheck())
        lay.addWidget(check)
        return card

    def _build_tip(self) -> QWidget:
        tip = GlassPanel(self, radius=12, tint=0.8)
        lay = QVBoxLayout(tip)
        lay.setContentsMargins(14, 10, 14, 10)
        label = QLabel("提示：拖 .jar 进窗口就装进当前版本的 mods；"
                       "标「PCL」的实例只读，删除请回 PCL。")
        label.setStyleSheet("color: %s;" % TH["sub"])
        label.setFont(QFont(FONT_FAMILY, 9))
        label.setWordWrap(True)
        lay.addWidget(label)
        return tip

    def _accent_css(self, compact: bool = False) -> str:
        size = 10 if compact else 17
        weight = 600 if compact else 700
        return ("QPushButton{background:%s; color:%s; border:none; border-radius:%dpx;"
                " font-size:%dpx; font-weight:%d;}"
                "QPushButton:hover{background:%s;}"
                "QPushButton:pressed{background:%s;}"
                "QPushButton:disabled{background:rgba(120,130,145,0.45); color:rgba(255,255,255,0.7);}"
                % (TH["accent"], TH["accent_fg"], 10 if compact else 16, size, weight,
                   TH["accent_hover"], TH["accent_down"]))

    def _build_launch_button(self) -> QWidget:
        self.launch_btn = LaunchButton("▶   启动游戏")
        self.launch_btn.setFixedHeight(72)
        self.launch_btn.setCursor(Qt.PointingHandCursor)
        self.launch_btn.setStyleSheet(self._accent_css())
        self.launch_btn.clicked.connect(self.start_launch)
        return self.launch_btn

    def _build_log_card(self) -> QWidget:
        card = GlassPanel(self, radius=16)
        card.setFixedHeight(168)
        self.log_card = card
        lay = QVBoxLayout(card)
        lay.setContentsMargins(14, 10, 14, 12)
        lay.setSpacing(6)
        head = QHBoxLayout()
        cap = QLabel("运行日志")
        cap.setStyleSheet("color: %s;" % TH["text"])
        cap.setFont(QFont(FONT_FAMILY, 10, QFont.DemiBold))
        clear = QPushButton("清空")
        clear.setFixedSize(52, 26)
        clear.setCursor(Qt.PointingHandCursor)
        clear.setStyleSheet(self._ghost_btn_css())
        clear.clicked.connect(lambda: self.logview.clear())
        head.addWidget(cap)
        head.addStretch(1)
        head.addWidget(clear)
        lay.addLayout(head)

        self.logview = QTextEdit()
        self.logview.setReadOnly(True)
        self.logview.setFrameShape(QFrame.NoFrame)
        lg = TH["log_bg"]
        self.logview.setStyleSheet(
            "QTextEdit{background: rgba(%d,%d,%d,%.2f); border:none; color:%s;"
            " padding:4px 6px;}"
            "QScrollBar:vertical{background: transparent; width:8px;}"
            "QScrollBar::handle:vertical{background: rgba(255,255,255,0.45);"
            " border-radius:4px; min-height:20px;}"
            "QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical{height:0;}"
            "QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical{background: transparent;}"
            % (lg[0], lg[1], lg[2], lg[3], TH["text"]))
        self.logview.setFont(QFont("Consolas", 9))
        lay.addWidget(self.logview, 1)
        return card

    def _build_statusbar(self) -> QHBoxLayout:
        bar = QHBoxLayout()
        bar.setSpacing(10)
        self.status_label = QLabel("就绪")
        self.status_label.setStyleSheet("color: %s;" % TH["sub"])
        self.status_label.setFont(QFont(FONT_FAMILY, 9))
        self.progress = QProgressBar()
        self.progress.setRange(0, 100)
        self.progress.setValue(0)
        self.progress.setTextVisible(False)
        self.progress.setFixedHeight(5)
        self.progress.setStyleSheet(
            "QProgressBar{background: rgba(255,255,255,0.22); border:none; border-radius:2px;}"
            "QProgressBar::chunk{background:%s; border-radius:2px;}" % TH["accent"])
        bar.addWidget(self.status_label)
        bar.addWidget(self.progress, 1)
        self.toggle_log_btn = QPushButton("隐藏日志")
        self.toggle_log_btn.setFixedHeight(26)
        self.toggle_log_btn.setCursor(Qt.PointingHandCursor)
        self.toggle_log_btn.setStyleSheet(self._ghost_btn_css())
        self.toggle_log_btn.clicked.connect(self._toggle_log)
        bar.addWidget(self.toggle_log_btn)
        return bar

    def _toggle_log(self) -> None:
        collapsed = self.log_card.height() < 120
        self.log_card.setFixedHeight(180 if collapsed else 56)
        self.toggle_log_btn.setText("隐藏日志" if collapsed else "显示日志")

    def _goto_install(self) -> None:
        """启动页的「安装新版本」直接跳到下载页的游戏本体子页。"""
        self._goto_download("install")

    def _goto_download(self, tab: str) -> None:
        """切到下载页并打开指定子页（install / manage / pack …）。"""
        self.switch_page("download")
        page = self.stack.currentWidget()
        if hasattr(page, "show_tab"):
            page.show_tab(tab)

    def _open_game_dir(self) -> None:
        """打开选中版本真正用的目录（整合包实例目录 / 隔离版本目录 / 共享根目录）。"""
        row = self._selected or {}
        path = _active_game_dir(row) if row else str(CFG.get("game_dir") or "")
        if not path or not os.path.isdir(path):
            QMessageBox.information(self, "游戏目录", "还没设游戏目录，或者目录不存在。")
            return
        try:
            os.startfile(path)
        except Exception as exc:  # noqa: BLE001 - 打不开就说原因
            QMessageBox.warning(self, "打不开目录", "%s\n\n%s" % (path, exc))
            return
        self.log("打开游戏目录：%s" % path, "muted")

    def open_selfcheck(self) -> None:
        """版本自检：把选中版本该有的文件点一遍，缺的可以顺手补。"""
        row = dict(self._selected or {})
        if not row.get("launch"):
            QMessageBox.information(self, "版本自检", "先在左边选一个版本。")
            return
        SelfCheckDialog(self, row).exec()

    def switch_account(self) -> None:
        """切换离线账号：输个名字就生成新 UUID，跟 PCL 的离线登录一个意思。"""
        from minelight import auth
        acc = CFG.get("account") or {}
        old = str(acc.get("name") or "Steve")
        name, ok = QInputDialog.getText(self, "切换账号", "离线用户名（纯英文/数字，3~16 位）：",
                                        QLineEdit.Normal, old)
        name = (name or "").strip()
        if not ok or not name:
            return
        if name == old and str(acc.get("type") or "offline") == "offline":
            self.log("账号没变，还是 %s" % name, "muted")
            return
        try:
            CFG["account"] = auth.offline_account(name)
        except Exception as exc:  # noqa: BLE001 - 名字不合法等
            QMessageBox.warning(self, "切换失败", str(exc))
            return
        self.save_config()
        if hasattr(self, "account_label"):
            self.account_label.setText(_account_text())
        self.log("已切换离线账号：%s" % name, "ok")
        self.set_status("当前账号：%s" % name)

    # ------------------------------------------------------------ 拖放
    DROP_SUFFIX = (".jar", ".jar.disabled", ".mrpack", ".zip")

    def dragEnterEvent(self, event) -> None:
        mime = event.mimeData()
        if mime.hasUrls() and any(u.toLocalFile().lower().endswith(self.DROP_SUFFIX)
                                  for u in mime.urls()):
            event.acceptProposedAction()
        else:
            event.ignore()

    def dragMoveEvent(self, event) -> None:
        if event.mimeData().hasUrls():
            event.acceptProposedAction()

    def dropEvent(self, event) -> None:
        paths = [u.toLocalFile() for u in event.mimeData().urls() if u.isLocalFile()]
        event.acceptProposedAction()
        self.handle_dropped(paths)

    def handle_dropped(self, paths: list[str]) -> None:
        """拖进来的文件：.jar → 装进当前版本的 mods；.mrpack / 整合包 zip → 装成新实例。"""
        files = [p for p in (paths or []) if os.path.isfile(p)]
        if not files:
            return
        from minelight import modpack, mods

        packs = []
        for path in files:
            if not path.lower().endswith((".mrpack", ".zip")):
                continue
            try:
                if modpack.looks_like_pack(path) or modpack.is_zip_pack(path):
                    packs.append(path)
            except Exception:  # noqa: BLE001 - 读不了就当普通文件
                continue
        jars = [p for p in files if p not in packs]

        if packs:
            self.switch_page("download")
            page = self.stack.currentWidget()
            if hasattr(page, "show_tab"):
                page.show_tab("pack")
            tab = getattr(page, "tabs", {}).get("pack")
            for path in packs:
                self.log("拖入整合包：%s" % os.path.basename(path), "ok")
                if tab is not None and hasattr(tab, "_run_install"):
                    tab._run_install("", os.path.splitext(os.path.basename(path))[0],
                                     "", None, local_path=path)

        if jars:
            try:
                added, replaced, skipped = mods.install(jars, _dl_dir(self))
            except Exception as exc:  # noqa: BLE001 - 装不进去要说原因
                self.log("拖放添加失败：%s" % exc, "err")
                QMessageBox.warning(self, "添加失败", str(exc))
                return
            bits = []
            if added:
                bits.append("新装 %d 个" % len(added))
            if replaced:
                bits.append("覆盖 %d 个" % len(replaced))
            if skipped:
                bits.append("跳过 %s 个非 jar" % skipped)
            self.log("模组添加（拖放）：%s · 在「下载 → 模组管理」里查看"
                     % ("、".join(bits) or "没有 .jar，已跳过"), "ok")
            order = [item[0] for item in self.PAGES]
            manage = getattr(self.stack.widget(order.index("download")), "tabs", {}).get("manage")
            if manage is not None and hasattr(manage, "_load"):
                manage._load()

    def switch_page(self, key: str) -> None:
        order = [item[0] for item in self.PAGES]
        index = order.index(key) if key in order else 0
        self.stack.setCurrentIndex(index)
        for name, btn in self.nav_buttons.items():
            btn.set_active(name == key)
        page = self.stack.widget(index)
        if page is not None and hasattr(page, "refresh_on_show"):
            page.refresh_on_show()

    # ---------------------------------------------------------------- 数据
    def refresh_versions(self) -> None:
        try:
            from minelight import instances
        except Exception:  # noqa: BLE001
            instances = None
        game_dir = str(CFG.get("game_dir") or "")
        rows = []
        if instances is not None and game_dir:
            try:
                for item in instances.list_all(game_dir):
                    rows.append({
                        "key": "@" + str(item.get("slug") or ""),
                        "name": item.get("name") or "整合包",
                        "kind": item.get("loader_label") or "",
                        "mc": item.get("mc_version") or "",
                        "launch": item.get("launch_version") or "",
                        # 这些是启动器自己装在 minelight/instances 下的实例，不是 PCL 建的版本
                        "pcl": False, "mtime": float(item.get("mtime") or 0),
                    })
            except Exception:  # noqa: BLE001
                pass
        ver_dir = os.path.join(game_dir, "versions") if game_dir else ""
        if ver_dir and os.path.isdir(ver_dir):
            for name in sorted(os.listdir(ver_dir)):
                meta_path = os.path.join(ver_dir, name, name + ".json")
                if not os.path.exists(meta_path):
                    continue
                try:
                    with open(meta_path, "r", encoding="utf-8") as fh:
                        data = json.load(fh)
                    mtime = os.path.getmtime(meta_path)
                except (OSError, ValueError):
                    data, mtime = {}, 0.0
                rows.append({
                    "key": name, "name": name,
                    "kind": _kind_of(name, data),
                    "mc": _mc_version(name, data),
                    "launch": name,
                    "pcl": os.path.isdir(os.path.join(ver_dir, name, "PCL")),
                    "mtime": float(mtime),
                })
        stats = CFG.get("play_stats") or {}
        favs = set(CFG.get("favorites") or [])
        for row in rows:
            row["subtitle"] = self._subtitle(row)
            st = stats.get(row["key"]) if isinstance(stats, dict) else None
            row["_last"] = float(st.get("last") or 0) if isinstance(st, dict) else 0.0
        rows.sort(key=lambda r: (0 if r["key"] in favs else 1, -r["_last"], -r["mtime"]))
        self._all_rows = rows
        self._rebuild_rows(rows)
        if not self.search.text().strip():
            self.filter_hint.setText(self._count_hint())
        self.set_status("就绪")

    def _subtitle(self, row: dict) -> str:
        bits = []
        kind = row.get("kind") or ""
        if kind:
            bits.append(kind)
        if row.get("mc"):
            bits.append(row["mc"])
        if row.get("pcl"):
            bits.append("PCL")
        play = self._play_text(row["key"])
        if play:
            bits.append(play)
        return "  ·  ".join(bits)

    def _play_text(self, key: str) -> str:
        stats = CFG.get("play_stats") or {}
        entry = stats.get(key) if isinstance(stats, dict) else None
        if not isinstance(entry, dict):
            return ""
        bits = []
        last = float(entry.get("last") or 0)
        if last > 0:
            days = int(max(0, (time.time() - last)) // 86400)
            bits.append("上次 今天" if days == 0 else "上次 %d 天前" % days)
        total = float(entry.get("total") or 0)
        if total >= 60:
            bits.append("累计 %d 分钟" % int(total // 60))
        return " · ".join(bits)

    def _rebuild_rows(self, rows: list[dict]) -> None:
        while self.list_lay.count() > 1:
            item = self.list_lay.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
        self._rows = []
        for data in rows:
            row = VersionRow(data, self)
            row.clicked.connect(self._select)
            self.list_lay.insertWidget(self.list_lay.count() - 1, row)
            self._rows.append(row)
        if rows:
            wanted = str(CFG.get("version_id") or "")
            pick = next((r for r in rows if r["key"] == wanted), rows[0])
            self._select(pick)
        else:
            self.detail_name.setText("没有可用版本")
            self.detail_meta.setText("")
            self.detail_note.setText("把 .minecraft 的路径在设置里指一下，或者装一个版本。")

    def _count_hint(self) -> str:
        return ("共 %d 个" % len(self._all_rows)) if self._all_rows else ""

    def _apply_filter(self, text: str) -> None:
        keyword = (text or "").strip().lower()
        if not keyword:
            self._rebuild_rows(self._all_rows)
            self.filter_hint.setText(self._count_hint())
            return
        hits = [r for r in self._all_rows
                if keyword in (r["name"] + " " + r["subtitle"]).lower()]
        self._rebuild_rows(hits)
        self.filter_hint.setText("匹配 %d / %d" % (len(hits), len(self._all_rows)))

    def _select(self, data: dict) -> None:
        self._selected = data
        for row in self._rows:
            row.set_selected(row.data is data)
        self.detail_name.setText(data["name"])
        bits = [b for b in (data.get("kind"), data.get("mc"),
                            "PCL 实例" if data.get("pcl") else "") if b]
        self.detail_meta.setText("  ·  ".join(bits))
        self.detail_note.setText(self._detail_note(data))
        self.launch_btn.setText("▶   启动 · " + data["name"])

    def _detail_note(self, data: dict) -> str:
        if data.get("pcl"):
            return ("这个实例是 PCL 建的：版本目录和存档归 PCL 管，"
                    "在别处删会连存档一起删，要删请回 PCL。\n"
                    "mods / 存档 / 日志都在这个版本自己的目录里，删版本会一起删。")
        mc = data.get("mc") or ""
        return ("版本 %s，启动器会自动校验依赖库和资源文件。\n"
                "整合包隔离打开时，mods 和存档放在实例自己的目录里。" % mc if mc
                else "启动器会自动校验依赖库和资源文件。")

    # ---------------------------------------------------------------- 行为
    def append_log(self, text: str, tag: str = "info") -> None:
        color = {"err": TH["err"], "error": TH["err"], "ok": TH["ok"],
                 "warn": TH["warn"], "muted": TH["muted"]}.get(tag, TH["text"])
        stamp = datetime.now().strftime("%H:%M:%S")
        self.logview.append(
            '<span style="color:%s">[%s]</span> '
            '<span style="color:%s">%s</span>'
            % (TH["muted"], stamp, color, _escape(text)))
        self.logview.moveCursor(QTextCursor.End)

    def log(self, message: str, tag: str = "info") -> None:
        self.append_log(message, tag)

    def set_status(self, text: str) -> None:
        self.status_label.setText(text)

    def set_progress(self, fraction: float) -> None:
        value = int(max(0.0, min(1.0, float(fraction))) * 100)
        self.progress.setValue(value)

    # ---------------------------------------------------------------- 远程更新
    def update_cfg(self) -> dict:
        """update 这块配置，顺手保证它一定是 dict（老配置文件里可能没有）。"""
        cfg = CFG.get("update")
        if not isinstance(cfg, dict):
            cfg = {}
            CFG["update"] = cfg
        return cfg

    def update_url(self) -> str:
        return str(self.update_cfg().get("url") or UPDATE_DEFAULT_URL or "").strip()

    def update_candidates(self) -> list:
        """这次要试的更新源：配置里填的排最前，然后默认那两个（CDN + GitHub）。
        国内直连 GitHub 不太稳、CDN 又会有缓存，所以两个都试、谁的版本号更大听谁的。"""
        out: list = []
        for item in [str(self.update_cfg().get("url") or "").strip()] + list(UPDATE_DEFAULT_URLS):
            if item and item not in out:
                out.append(item)
        return out

    def check_update(self, manual: bool = False) -> None:
        """manual=True 时失败/没新版都往日志里说一声；自动检查只在有新版时出声。"""
        if self._upd_busy:
            if manual:
                self.log("正在检查更新，稍等", "muted")
            return
        urls = self.update_candidates()
        if not urls:
            if manual:
                self.log("还没设更新源：设置 → 更新 里填 latest.json 的地址", "warn")
            return
        self._upd_busy = True
        self._upd_manual = manual
        if manual:
            self.log("正在检查更新…", "muted")

        def task() -> None:
            from minelight import net
            best = None
            errors: list = []

            def ask(url: str):
                """问一个源：成功返回 manifest dict，失败返回异常对象。"""
                try:
                    info = parse_manifest(net.fetch_json(url, retries=1, timeout=8))
                    return info or ValueError("返回的内容看不懂")
                except Exception as error:      # noqa: BLE001 - 网络问题不该炸界面
                    return error

            # 几个源同时问，别让慢的那个（JSON 里配的地址、走不稳的 GitHub）把快的拖住；
            # 全部回来再挑版本号最大的——CDN 缓存停在旧版时，GitHub 上的新版才不会被漏掉。
            with ThreadPoolExecutor(max_workers=len(urls)) as pool:
                results = list(pool.map(ask, urls))
            for url, info in zip(urls, results):
                if isinstance(info, Exception):
                    errors.append("%s：%s" % (url.split("/")[2], info))
                    continue
                if best is None or newer_than(best["version"], info["version"]):
                    best = info
            self.sig_update.emit({"ok": best is not None, "info": best, "errors": errors})

        threading.Thread(target=task, name="update-check", daemon=True).start()

    def _on_update(self, payload: dict) -> None:
        self._upd_busy = False
        manual = bool(self._upd_manual)
        if not payload.get("ok"):
            if manual:
                detail = "；".join(payload.get("errors") or []) or "未知错误"
                self.log("检查更新失败：%s" % detail, "warn")
            return
        info = payload.get("info")
        cfg = self.update_cfg()
        cfg["last_check"] = int(time.time())
        self.save_config()
        if not newer_than(APP_VERSION, info["version"]):
            if manual:
                self.log("已是最新版本（%s）" % APP_VERSION, "muted")
            return
        if not manual and str(cfg.get("skip") or "") == info["version"]:
            return                          # 用户点过「跳过这个版本」，自动检查就别再烦
        self.log("发现新版本 %s（当前 %s）" % (info["version"], APP_VERSION), "ok")
        self.show_update_dialog(info)

    def _auto_check_update(self) -> None:
        cfg = self.update_cfg()
        if not cfg.get("enabled", True):
            return
        if not self.update_url():
            return                          # 没配更新源就安静待着
        last = int(cfg.get("last_check") or 0)
        if last and time.time() - last < UPDATE_INTERVAL:
            return
        self.check_update(manual=False)

    def show_update_dialog(self, info: dict) -> None:
        dlg = GlassDialog(self, "发现新版本", width=540)
        head = QLabel("%s → %s" % (APP_VERSION, info["version"]))
        head.setStyleSheet("color: %s;" % TH["text"])
        head.setFont(QFont(FONT_FAMILY, 13, QFont.DemiBold))
        dlg.content.addWidget(head)

        bits = []
        if info["date"]:
            bits.append("发布 " + info["date"])
        if info["size"]:
            bits.append("%.1f MB" % (info["size"] / 1048576))
        if info["sha256"]:
            bits.append("SHA256 " + info["sha256"][:12] + "…")
        if bits:
            dlg.content.addWidget(dlg.note(" · ".join(bits)))

        notes = QLabel(info["notes"] or "这一版没写更新说明，点进去看下载页吧。")
        notes.setWordWrap(True)
        notes.setStyleSheet("color: %s;" % TH["sub"])
        notes.setFont(QFont(FONT_FAMILY, 9))
        notes.setMinimumHeight(min(200, max(44, notes.heightForWidth(500))))
        dlg.content.addWidget(notes)
        dlg.content.addWidget(dlg.note(
            "这里不会替你下载：点「前往下载」打开下载页，装好新版重启就生效。"))
        dlg.add_buttons(
            ("跳过这个版本", lambda: self._skip_update(info["version"], dlg), False),
            ("稍后", dlg.reject, False),
            ("前往下载", lambda: self._open_update_url(info["url"], dlg), True),
        )
        dlg.exec()

    def _skip_update(self, version: str, dlg) -> None:
        cfg = self.update_cfg()
        cfg["skip"] = version
        self.save_config()
        self.log("已跳过 %s，等下一版再提示" % version, "muted")
        dlg.accept()

    def _open_update_url(self, url: str, dlg) -> None:
        if not url.lower().startswith(("http://", "https://")):
            QMessageBox.warning(self, "更新", "更新源给的地址不是 http(s)，不打开：\n%s" % url)
            return
        try:
            webbrowser.open(url)
        except Exception as error:      # noqa: BLE001 - 没默认浏览器之类
            QMessageBox.warning(self, "打不开浏览器", str(error))
            return
        self.log("已打开下载页：%s" % url, "muted")
        dlg.accept()

    def _on_launching(self, running: bool) -> None:
        self._launching = running
        self.launch_btn.setDisabled(running)
        self.launch_btn.set_busy(running)
        name = (self._selected or {}).get("name") or ""
        if running:
            self.launch_btn.setText("正在启动 %s…" % name if name else "正在启动…")
        else:
            self.launch_btn.setText(("▶   启动 · " + name) if name else "▶   启动游戏")

    def _on_launch_result(self, ok: bool) -> None:
        """启动有了结果：成功的化窗口就留在任务栏里（PCL 也是启动完就不抢屏），
        失败则把窗口叫回来，免得人对着桌面不知道发生了啥。"""
        if ok:
            return
        # 失败可能发生在过场动画开始之前（版本不存在、Java 缺失这类几毫秒就报错），
        # 记一笔，等那个 280ms 的定时器到点时别再淡出
        self._launch_failed = True
        self.restore_after_launch(show_window=True)

    def _on_game_exit(self, code: int) -> None:
        """游戏进程退出：把结果写进日志区，状态栏不再是永远挂着的「游戏运行中」。"""
        self._game = None
        manual = getattr(self, "_stopping_game", False)
        self._stopping_game = False
        if manual:
            self.log("游戏已结束。", "ok")
            self.set_status("游戏已结束")
        elif int(code or 0) == 0:
            self.log("游戏已正常退出。", "ok")
            self.set_status("游戏已退出")
        else:
            self.log("游戏异常退出（代码 %d），完整输出在 logs\\latest.log。" % int(code), "err")
            self.set_status("游戏异常退出 %d" % int(code))
            self._explain_crash()
        self.set_progress(0.0)

    def _explain_crash(self) -> None:
        """异常退出后自己翻一眼崩溃报告 / 日志，把认得出的原因和办法贴到日志区。

        崩溃报告几百 KB，放后台线程读，读完用信号回主线程；认不出就什么都不说，
        不拿「暂未发现原因」这种废话占地方。
        """
        row = self._selected or {}
        base = _active_game_dir(row) if row else str(CFG.get("game_dir") or "")

        def task() -> None:
            from minelight import crash
            try:
                result = crash.diagnose(base)
                tips = crash.suggestions(result)
            except Exception:               # noqa: BLE001 - 诊断出问题不该再崩一次
                return
            if not tips:
                return
            self.sig_crash.emit({"base": base, "tips": tips,
                                 "source": result.get("source") or "",
                                 "description": result.get("description") or "",
                                 "first_error": result.get("first_error") or ""})

        threading.Thread(target=task, name="crash-explain", daemon=True).start()

    def _on_crash_report(self, payload: dict) -> None:
        tips = payload.get("tips") or []
        if not tips:
            return
        where = "崩溃报告" if payload.get("source") == "crash" else "latest.log"
        # 报错行比 Description 具体得多（Description 常常只是 mouseClicked / Rendering）
        detail = payload.get("first_error") or payload.get("description") or ""
        head = "从 %s 里看，最可能的原因是：%s" % (where, tips[0]["title"])
        if detail:
            head += "（%s）" % detail[:60]
        self.log(head, "warn")
        for tip in tips[:3]:
            self.log("  · %s：%s" % (tip["title"], tip["tip"]), "muted")
        self.set_status("崩溃原因：%s" % tips[0]["title"])

    def stop_game(self) -> None:
        """启动页「结束游戏」：终止启动器拉起的那个 Java 进程。"""
        game = self._game
        if game is None or not game.is_running():
            self.log("现在没有正在运行的游戏。", "muted")
            self.set_status("没有运行中的游戏")
            return
        self._stopping_game = True
        self.log("正在结束游戏…", "muted")
        threading.Thread(target=game.stop, daemon=True).start()

    # ------------------------------------------------------------ 删除版本
    def _ask_delete(self, title: str, text: str) -> bool:
        """删东西前问一句：按钮写「删除 / 取消」，默认停在取消上（回车不会误删）。"""
        box = QMessageBox(self)
        box.setWindowTitle(title)
        box.setIcon(QMessageBox.Warning)
        box.setText(text)
        go = box.addButton("删除", QMessageBox.AcceptRole)
        stop = box.addButton("取消", QMessageBox.RejectRole)
        box.setDefaultButton(stop)
        box.exec()
        return box.clickedButton() is go

    def delete_version(self) -> None:
        """启动页「删除版本」：删掉选中版本的整个目录（连它自己的 mods / 存档 / 日志）。

        - PCL 建的实例不动：版本目录和存档归 PCL 管，这边删会连存档一起没，
          而且 PCL 那边还会留一张空卡片。
        - 整合包实例走 instances.remove（整包目录），普通版本走 mojang.remove_version。
        """
        data = self._selected
        if not data:
            QMessageBox.information(self, "删除版本", "先在左边选一个要删的版本。")
            return
        if self._launching:
            QMessageBox.information(self, "删除版本", "正在启动，等它起来或者失败再删。")
            return
        if self._game is not None and self._game.is_running():
            QMessageBox.warning(self, "删除版本", "游戏正在运行，先点「结束游戏」再删。")
            return
        if getattr(self, "_dl_installing", False):
            QMessageBox.information(self, "删除版本", "有下载 / 安装正在进行，等它结束再删。")
            return

        key = str(data.get("key") or "")
        name = str(data.get("name") or key)
        if data.get("pcl"):
            path = os.path.join(str(CFG.get("game_dir") or ""), "versions", key)
            QMessageBox.information(
                self, "这是 PCL 的实例",
                "「%s」是 PCL 建的，MineLight 不动它。\n\n目录：%s\n\n"
                "要删请回 PCL：版本设置 → 删除版本。在这里删会连存档和 mods 一起没，"
                "PCL 那边的卡片还会留成空壳。" % (name, path))
            self.log("跳过删除：「%s」是 PCL 的实例" % name, "warn")
            return
        if key.startswith("@"):
            self._delete_pack_instance(data)
            return

        from minelight import mojang

        game_dir = str(CFG.get("game_dir") or "")
        path = mojang.version_dir(game_dir, key)
        if not os.path.isdir(path):
            QMessageBox.warning(self, "删除版本", "没找到这个版本的目录：\n%s" % path)
            return
        size = mojang.dir_size(path)
        kids = mojang.dependents(game_dir, key)
        try:
            mod_files = [n for n in os.listdir(os.path.join(path, "mods"))
                         if n.lower().endswith((".jar", ".jar.disabled"))]
        except OSError:
            mod_files = []
        try:
            worlds = [n for n in os.listdir(os.path.join(path, "saves"))
                      if os.path.isdir(os.path.join(path, "saves", n))]
        except OSError:
            worlds = []
        question = ("确认删除版本「%s」吗？\n\n目录：%s\n占用约 %s\n\n"
                    "会一起删掉：版本文件、这个版本的 mods（%d 个 jar）、"
                    "存档（%d 个世界）、配置和日志。\n"
                    "它们只属于这个版本，删掉不可恢复；别的版本和整合包不受影响。"
                    % (name, path, _size_text(size), len(mod_files), len(worlds)))
        if kids:
            question += ("\n\n注意：下面这些版本基于它，删完会启动不了，需要重装：\n  "
                         + "\n  ".join(kids))
        answer = self._ask_delete("删除版本", question)
        if not answer:
            return

        self.log("删除版本：%s（约 %s）" % (name, _size_text(size)), "warn")
        self.set_status("正在删除 %s…" % name)
        self.set_progress(0.0)

        def worker() -> None:
            try:
                _removed, freed = mojang.remove_version(game_dir, key)
                self.sig_log.emit("已删除 %s，释放 %s" % (name, _size_text(freed)), "ok")
                self.sig_delete_done.emit(key, 0)
            except Exception as exc:  # noqa: BLE001 - 删不掉要说清原因
                self.sig_log.emit("删除失败：%s" % exc, "err")
                self.sig_delete_done.emit(key, 1)

        threading.Thread(target=worker, daemon=True).start()

    def _delete_pack_instance(self, data: dict) -> None:
        """整合包实例：整包目录一起删（mods / 配置 / 存档都在里面）。"""
        from minelight import instances

        game_dir = str(CFG.get("game_dir") or "")
        key = str(data.get("key") or "")
        slug = key.lstrip("@")
        name = str(data.get("name") or slug)
        path = instances.instance_dir(game_dir, slug)
        size = instances.dir_size(path)
        count = instances.mod_count(game_dir, slug)
        question = ("确认删除整合包「%s」吗？\n\n目录：%s\n占用约 %s · %d 个模组\n\n"
                    "会删掉这个整合包自己的 mods、配置和存档（不可恢复）。\n"
                    "原版和加载器版本仍然留着，别的整合包也不受影响。"
                    % (name, path, _size_text(size), count))
        answer = self._ask_delete("删除整合包", question)
        if not answer:
            return
        self.log("删除整合包：%s（约 %s）" % (name, _size_text(size)), "warn")
        self.set_status("正在删除 %s…" % name)
        self.set_progress(0.0)

        def worker() -> None:
            try:
                freed = instances.remove(game_dir, slug)
                self.sig_log.emit("已删除整合包 %s，释放 %s"
                                  % (name, _size_text(freed)), "ok")
                self.sig_delete_done.emit(key, 0)
            except Exception as exc:  # noqa: BLE001
                self.sig_log.emit("删除失败：%s" % exc, "err")
                self.sig_delete_done.emit(key, 1)

        threading.Thread(target=worker, daemon=True).start()

    def _on_delete_done(self, key: str, failed: int) -> None:
        if failed:
            self.set_status("删除失败")
            self.set_progress(0.0)
            return
        self.set_status("已删除 " + key.lstrip("@"))
        self.set_progress(1.0)
        # 删掉的版本别再被记住：当前选中、版本设置、游玩统计、收藏都清掉
        if str(CFG.get("version_id") or "") == key:
            CFG["version_id"] = ""
        for bucket in ("version_settings", "play_stats"):
            data = CFG.get(bucket)
            if isinstance(data, dict):
                data.pop(key, None)
        favs = CFG.get("favorites")
        if isinstance(favs, list) and key in favs:
            favs.remove(key)
        self.save_config()
        self._selected = None
        self.refresh_versions()

    # ------------------------------------------------------------ 启动过场动画
    def play_launch_anim(self) -> None:
        """PCL 那种启动过场：窗口以中心为锚轻微缩小并淡出，然后收进任务栏。

        设置 → 启动器行为里的「启动动画」关掉后，就直接最小化，不做淡出。
        """
        if not bool(CFG.get("launch_anim", True)):
            self.showMinimized()
            return
        if self._launch_anim_on or getattr(self, "_launch_failed", False):
            return
        self._launch_anim_on = True
        geo = self.geometry()
        self._geom_before = QRect(geo)
        shrink = 0.94
        w = max(320, int(geo.width() * shrink))
        h = max(240, int(geo.height() * shrink))
        target = QRect(geo.x() + (geo.width() - w) // 2,
                       geo.y() + (geo.height() - h) // 2, w, h)
        self._aper_a = QPropertyAnimation(self, b"windowOpacity", self)
        self._aper_a.setDuration(420)
        self._aper_a.setStartValue(float(self.windowOpacity()))
        self._aper_a.setEndValue(0.0)
        self._geo_a = QPropertyAnimation(self, b"geometry", self)
        self._geo_a.setDuration(420)
        self._geo_a.setStartValue(geo)
        self._geo_a.setEndValue(target)
        self._geo_a.setEasingCurve(QEasingCurve.OutCubic)
        self._geo_a.finished.connect(self._launch_anim_done)
        self._geo_a.start()
        self._aper_a.start()

    def _launch_anim_done(self) -> None:
        if not self._launch_anim_on:
            return
        # 两条动画是一起 start 的，finished 只会来一次；先把剩下的那条也停掉，
        # 否则它会在最小化之后继续把透明度往 0 推
        for anim in (self._geo_a, self._aper_a):
            if anim is not None:
                anim.stop()
        self.showMinimized()
        # 已经收进任务栏、看不见了，顺手把透明度拉回来：这样从任务栏恢复时
        # 不会先闪一帧全透明，再等 changeEvent 把它改回来
        self.setWindowOpacity(1.0)

    def restore_after_launch(self, show_window: bool = False) -> None:
        """把窗口从「启动过场」里还原：透明度、位置尺寸、动画标记一起复位。"""
        if not self._launch_anim_on:
            if show_window:
                self.showNormal()
                self.raise_()
                self.activateWindow()
            return
        self._launch_anim_on = False
        for anim in (self._geo_a, self._aper_a):
            if anim is not None:
                anim.stop()
        self.setWindowOpacity(1.0)
        if self._geom_before is not None:
            self.setGeometry(self._geom_before)
        if show_window:
            self.showNormal()
            self.raise_()
            self.activateWindow()

    def changeEvent(self, event) -> None:  # noqa: N802 - Qt 命名
        super().changeEvent(event)
        # 用户从任务栏把窗口点回来了：把淡出到 0 的透明度和缩小后的尺寸还原
        if event.type() == QEvent.WindowStateChange and not self.isMinimized():
            if self._launch_anim_on:
                self.restore_after_launch()

    # ------------------------------------------------------------ 快捷启动
    def quick_launch(self, selector: str = "") -> bool:
        """桌面快捷方式带 `--quick` 双击时，直接把版本跑起来，不用再点一下。

        selector 为空就用列表里第一个「真玩过的」版本（列表已按收藏 → 最近在玩
        排序，PCL 的快捷方式也是这个思路）；也可以写版本名 / 目录名。
        返回 False 表示没找到要启动的版本，调用方按普通启动把窗口显示出来。
        """
        rows = list(getattr(self, "_all_rows", []) or [])
        if not rows:
            return False
        want = (selector or "").strip().lower()
        pick = None
        if want:
            for row in rows:
                if want in (str(row.get("name") or "").lower(),
                            str(row.get("key") or "").lower(),
                            str(row.get("launch") or "").lower()):
                    pick = row
                    break
            if pick is None:
                for row in rows:
                    if want in (str(row.get("name") or "") + " "
                                + str(row.get("key") or "")).lower():
                        pick = row
                        break
            if pick is None:
                self.log("快捷启动：找不到版本「%s」" % selector, "err")
                return False
        else:
            for row in rows:
                if float(row.get("_last") or 0) > 0:
                    pick = row
                    break
            if pick is None:
                pick = rows[0]
        self._select(pick)
        self.log("快捷启动「%s」" % pick.get("name"), "muted")
        self.start_launch()
        return True

    def start_launch(self, server: str = "") -> None:
        if self._launching:
            return
        data = self._selected
        if not data:
            self.log("还没选版本", "warn")
            return
        self._launching = True
        self._launch_failed = False
        self.sig_launching.emit(True)
        self.set_status("准备启动 " + data["name"] + ("  → " + server if server else ""))
        self.set_progress(0.0)
        self.log("开始启动「%s」…" % data["name"], "muted")
        threading.Thread(target=self._launch_worker, args=(data, server),
                         daemon=True).start()
        # 先让人看清按钮变成「启动中」+ 转圈，再开始收窗口；起不来时会被叫回来
        QTimer.singleShot(280, self.play_launch_anim)

    def _launch_worker(self, data: dict, server: str = "") -> None:
        ok = False
        try:
            from minelight import launch, mojang
            game_dir = str(CFG.get("game_dir") or "")
            version_id = data.get("launch") or data["key"]
            # 整合包实例 / 开了版本隔离的版本：mods、存档、配置都放在自己的目录里，
            # 启动时只把「游戏目录」换成它，版本 / 库 / 资源仍然共用根目录。
            active_dir = game_dir
            try:
                candidate = _active_game_dir(data)
            except Exception:  # noqa: BLE001 - 算不出来就退回根目录
                candidate = game_dir
            if candidate and os.path.isdir(candidate):
                active_dir = candidate

            def on_progress(stage, fraction, detail=""):
                self.sig_progress.emit(float(fraction or 0))
                self.sig_status.emit(("%s %s" % (stage, detail)).strip())

            installer = mojang.Installer(
                game_dir, source=str(CFG.get("source") or "auto"),
                log=lambda message: self.sig_log.emit(str(message), "muted"),
                cancel=threading.Event(), on_progress=on_progress)

            merged, jar, _root = launch.resolve_version(game_dir, version_id)
            self.sig_status.emit("解析 Java 运行时…")
            options = _launch_options(version_id)
            java = options.pop("java_path", "")
            if not java or not os.path.exists(java):
                def java_progress(done, total, got, need, name=""):
                    frac = (got / need) if need else ((done / total) if total else 0.0)
                    on_progress("下载 Java 运行时 %d/%d" % (done, total),
                                0.02 + 0.18 * frac, name)

                java = installer.ensure_java(installer.java_component(merged),
                                             progress=java_progress)
                if not java:
                    raise RuntimeError("本机没有可用的 Java 运行时，也下载不下来")
            options["java_path"] = java
            if server:
                options["server"] = server
            self.sig_status.emit("检查依赖库与资源…")
            command, meta = launch.build_command(
                installer, version_id, CFG.get("account") or {}, options,
                game_directory=active_dir, resolved=(merged, jar, _root),
                on_stage=lambda k, d="", f=None: on_progress(k, f or 0, d))
            self.sig_log.emit("启动：%s" % meta.get("java"), "muted")
            # 黑框就是这一行惹的：java.exe 是「控制台子系统」程序，裸 Popen 会让 Windows
            # 给它新开一个 conhost 窗口，游戏的 log4j XML 全刷在那个黑框里（游戏本体照常起）。
            # 改走 launch.GameProcess：CREATE_NO_WINDOW 起进程（不分配控制台），
            # stdout 收进管道，再尾随 logs\latest.log 拿到干净可读的游戏日志喂给日志区。
            work_dir = meta.get("game_directory") or game_dir
            flt = launch.GameLogFilter(
                str((CFG.get("account") or {}).get("type") or "") != "msa")

            def on_game_line(raw: str) -> None:
                text = (raw or "").strip()
                if not text:
                    return
                # 控制台那份是 log4j 的 XML 原文（<log4j:Event ...>），面板里没意义；
                # 可读的那份由 latest.log 尾巴给
                if text.startswith("<") or "log4j:" in text[:40]:
                    return
                for line_text, line_tag in flt.feed(raw):
                    self.sig_log.emit(line_text, line_tag)

            game = launch.GameProcess(
                command, work_dir,
                on_line=on_game_line,
                on_exit=lambda code: self.sig_game_exit.emit(int(code or 0)),
                log_file=os.path.join(active_dir, "logs", "latest.log"))
            game.start()
            self._game = game
            self.sig_log.emit("游戏已启动（PID %s）"
                              % (game.process.pid if game.process else "?"), "ok")
            self.sig_status.emit("游戏运行中")
            self.sig_progress.emit(1.0)
            ok = True
        except Exception as exc:  # noqa: BLE001 - 启动失败要让人看见原因
            self.sig_log.emit("启动失败：%s" % exc, "err")
            self.sig_log.emit(traceback.format_exc().strip().splitlines()[-1], "muted")
            self.sig_status.emit("启动失败")
        finally:
            self.sig_launch_result.emit(ok)
            self.sig_launching.emit(False)


# ---------------------------------------------------------------- 下载页

def _dl_game_dir() -> str:
    return str(CFG.get("game_dir") or "")


def _dl_ctx(win: "MainWindow"):
    """下载页要用的上下文：(当前版本 id, MC 版本, 加载器)。"""
    row = getattr(win, "_selected", None) or {}
    vid = str(row.get("launch") or CFG.get("version_id") or "")
    kind = str(row.get("kind") or "").lower()
    mc = str(row.get("mc") or "")
    if not re.match(r"^\d+\.\d", mc):
        mc = ""
    loader = ""
    for token in ("neoforge", "forge", "fabric", "quilt"):
        if token in kind:
            loader = token
            break
    return vid, mc, loader


def _dl_dir(win) -> str:
    """当前版本真正放 mods / 资源包的目录——必须和启动时的游戏目录完全一致。

    启动走的是 _active_game_dir()：整合包实例目录，或「确实开了」版本隔离的版本目录，
    其余情况都是共享的根目录。这里要是不跟着算、谁存在就返回谁，
    就会出现装进 versions\\<id>\\mods 而启动读根目录（模组装了不生效），
    或者更糟：凭空建出 mods 目录把版本「变成隔离」，连带把共享存档切走。
    """
    row = getattr(win, "_selected", None) or {}
    try:
        return _active_game_dir(row) or str(CFG.get("game_dir") or "")
    except Exception:  # noqa: BLE001 - 算不出来就退回根目录，跟启动的兜底一致
        return str(CFG.get("game_dir") or "")


class DlTab(QWidget):
    """下载页右侧一块面板：标题 + 说明 + 内容 + 底部状态行/进度条。"""

    sig_status = Signal(str)
    sig_progress = Signal(float)
    sig_log = Signal(str, str)
    sig_done = Signal(object)
    sig_fail = Signal(object)
    # 列表行补料：中文名 / 中文简介 / 封面图，各自回来一次就刷新一行
    sig_zh = Signal(int, int, str)
    sig_zh_desc = Signal(int, int, str)
    sig_cover = Signal(int, int, str)

    def __init__(self, win: "MainWindow", title: str, desc: str) -> None:
        super().__init__(win)
        self.win = win
        self._gen = 0
        self._fmt = None
        self.list_hits: list[dict] = []
        self.sig_zh.connect(self._apply_zh)
        self.sig_zh_desc.connect(self._apply_zh_desc)
        self.sig_cover.connect(self._apply_cover)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(8)

        head = QLabel(title)
        head.setStyleSheet("color: %s;" % TH["text"])
        head.setFont(QFont(FONT_FAMILY, 15, QFont.DemiBold))
        outer.addWidget(head)
        sub = QLabel(desc)
        sub.setStyleSheet("color: %s;" % TH["sub"])
        sub.setFont(QFont(FONT_FAMILY, 9))
        sub.setWordWrap(True)
        outer.addWidget(sub)

        self.body = QVBoxLayout()
        self.body.setSpacing(8)
        outer.addLayout(self.body, 1)

        self.status_label = QLabel("")
        self.status_label.setStyleSheet("color: %s;" % TH["sub"])
        self.status_label.setFont(QFont(FONT_FAMILY, 9))
        self.status_label.setWordWrap(True)
        outer.addWidget(self.status_label)

        self.bar = QProgressBar()
        self.bar.setRange(0, 1000)
        self.bar.setValue(0)
        self.bar.setFixedHeight(5)
        self.bar.setTextVisible(False)
        self.bar.setStyleSheet(
            "QProgressBar{background: rgba(255,255,255,0.14); border:0; border-radius:2px;}"
            "QProgressBar::chunk{background: %s; border-radius:2px;}" % TH["accent"])
        outer.addWidget(self.bar)

        self.sig_status.connect(self.status_label.setText)
        self.sig_progress.connect(self._apply_progress)
        self.sig_log.connect(self._forward_log)
        self.sig_done.connect(self._handle_done)
        self.sig_fail.connect(self._handle_fail)

    # ---- 跨线程
    def say(self, text: str) -> None:
        self.sig_status.emit(str(text))

    def prog(self, value: float) -> None:
        self.sig_progress.emit(float(value or 0))

    def note(self, text: str, tag: str = "muted") -> None:
        self.sig_log.emit(str(text), tag)

    def _apply_progress(self, value: float) -> None:
        self.bar.setValue(max(0, min(1000, int(value * 1000))))

    def _forward_log(self, text: str, tag: str) -> None:
        try:
            self.win.log(text, tag)
        except Exception:  # noqa: BLE001
            pass

    # ---- 列表补料：中文名 / 中文简介 / 封面图
    def decorate(self, hits: list[dict], fmt) -> None:
        """列表先按原文铺好，再在后台逐个补中文名、中文简介和封面图。

        fmt(hit) -> 行文本，每次补到一个字段就按同一套格式重排该行，
        这样用户看到的是「立刻有列表，然后逐条变中文/出图标」，而不是干等。
        """
        self._gen += 1
        gen = self._gen
        self._fmt = fmt
        self.list_hits = hits
        if not hits:
            return
        try:
            self.list.setIconSize(QSize(40, 40))
        except Exception:  # noqa: BLE001 - 没有 list 的页不补图
            return

        def worker() -> None:
            try:
                from minelight import thumbs, translate
            except Exception:  # noqa: BLE001 - 缺模块就只显示英文
                return
            for row, hit in enumerate(hits):
                if gen != self._gen:
                    return
                title = str(hit.get("title") or "")
                try:
                    zh = translate.name_to_zh(title)
                except Exception:  # noqa: BLE001
                    zh = ""
                if gen != self._gen:
                    return
                if zh and zh.strip() != title.strip():
                    hit["_zh_title"] = zh
                    self.sig_zh.emit(gen, row, zh)
                try:
                    path = thumbs.fetch_icon(str(hit.get("icon") or ""), ICON_DIR,
                                             str(hit.get("project_id") or title), size=40)
                except Exception:  # noqa: BLE001 - 封面失败不影响列表
                    path = None
                if gen != self._gen:
                    return
                if path:
                    self.sig_cover.emit(gen, row, path)
                try:
                    zh_desc = translate.to_zh(str(hit.get("description") or ""))
                except Exception:  # noqa: BLE001
                    zh_desc = ""
                if gen != self._gen:
                    return
                if zh_desc:
                    hit["_zh_desc"] = zh_desc
                    self.sig_zh_desc.emit(gen, row, zh_desc)
            try:
                translate.save_cache()
            except Exception:  # noqa: BLE001
                pass

        threading.Thread(target=worker, name="hit-decorate", daemon=True).start()

    def _refresh_row(self, row: int) -> None:
        if row < 0 or row >= len(self.list_hits) or self._fmt is None:
            return
        item = self.list.item(row)
        if item is None:
            return
        try:
            item.setText(self._fmt(self.list_hits[row]))
        except Exception:  # noqa: BLE001 - 单行格式问题不该炸列表
            pass

    def _apply_zh(self, gen: int, row: int, text: str) -> None:
        if gen == self._gen:
            self._refresh_row(row)

    def _apply_zh_desc(self, gen: int, row: int, text: str) -> None:
        if gen == self._gen:
            self._refresh_row(row)

    def _apply_cover(self, gen: int, row: int, path: str) -> None:
        if gen != self._gen:
            return
        item = self.list.item(row)
        if item is not None and os.path.exists(path):
            item.setIcon(QIcon(path))

    def run_bg(self, func, on_done=None, on_fail=None, disable=()) -> None:
        """后台跑一个任务，完成/失败各自回调。

        每个任务带一个令牌：以前回调只存在 self._done_cb 一个槽里，读版本清单
        和安装版本同时跑的时候完成信号会串台——装完 1.20.1 之后日志里冒出一行
        「安装完成：[{...936 个版本...}]」，那次其实是读清单任务的结果。
        """
        token = object()
        if not hasattr(self, "_done_map"):
            self._done_map: dict = {}
            self._fail_map: dict = {}
            self._disabled_map: dict = {}
        self._done_map[token] = on_done
        self._fail_map[token] = on_fail
        widgets = [w for w in disable if w is not None]
        self._disabled_map[token] = widgets
        for widget in widgets:
            widget.setEnabled(False)

        def run() -> None:
            try:
                result = func()
            except Exception as exc:  # noqa: BLE001
                self.sig_fail.emit((token, str(exc)))
                return
            self.sig_done.emit((token, result))

        threading.Thread(target=run, daemon=True).start()

    def _restore(self, token) -> None:
        for widget in (self._disabled_map.pop(token, []) or []):
            try:
                widget.setEnabled(True)
            except RuntimeError:  # 控件已经被重建掉了
                pass

    def _handle_done(self, payload) -> None:
        token, result = payload
        self._restore(token)
        callback = self._done_map.pop(token, None)
        self._fail_map.pop(token, None)
        if callback is not None:
            callback(result)

    def _handle_fail(self, payload) -> None:
        token, text = payload
        self._restore(token)
        callback = self._fail_map.pop(token, None)
        self._done_map.pop(token, None)
        if callback is not None:
            callback(text)
        self.say("出错：%s" % text)
        self.note("下载页出错：%s" % text, "err")

    # ---- 小件
    def field(self, placeholder: str = "") -> QLineEdit:
        edit = QLineEdit()
        edit.setPlaceholderText(placeholder)
        f = TH["field"]
        b = TH["field_border"]
        edit.setStyleSheet(
            "QLineEdit{background: rgba(%d,%d,%d,%.2f); border:1px solid rgba(%d,%d,%d,%.2f);"
            " border-radius:8px; padding:6px 9px; color:%s;}"
            % (f[0], f[1], f[2], f[3], b[0], b[1], b[2], b[3], TH["text"]))
        return edit

    def combo(self, items: list[str]) -> QComboBox:
        box = QComboBox()
        box.addItems(items)
        box.setCursor(Qt.PointingHandCursor)
        f = TH["field"]
        b = TH["field_border"]
        box.setStyleSheet(
            "QComboBox{background: rgba(%d,%d,%d,%.2f); border:1px solid rgba(%d,%d,%d,%.2f);"
            " border-radius:8px; padding:5px 9px; color:%s;}"
            "QComboBox QAbstractItemView{background: rgb(30,32,36); color:#e9edf2;"
            " selection-background-color: rgba(120,120,120,0.35); border:0;}"
            % (f[0], f[1], f[2], f[3], b[0], b[1], b[2], b[3], TH["text"]))
        return box

    def btn(self, text: str, slot=None, primary: bool = False, check: bool = False):
        button = QPushButton(text)
        button.setCursor(Qt.PointingHandCursor)
        button.setMinimumHeight(28)
        button.setCheckable(check)
        if primary:
            button.setStyleSheet(self.win._accent_css(compact=True))
        else:
            g = TH["btn_ghost"]
            b = TH["field_border"]
            button.setStyleSheet(
                "QPushButton{background: rgba(%d,%d,%d,%.2f);"
                " border:1px solid rgba(%d,%d,%d,%.2f); border-radius:8px;"
                " padding:4px 12px; color:%s;}"
                "QPushButton:hover{background: rgba(%d,%d,%d,%.2f);}"
                "QPushButton:checked{background: rgba(%d,%d,%d,0.55); border-color:%s;"
                " color:%s; font-weight:600;}"
                % (g[0], g[1], g[2], g[3], b[0], b[1], b[2], b[3], TH["text"],
                   g[0], g[1], g[2], min(1.0, g[3] + 0.14),
                   b[0], b[1], b[2], TH["accent"], TH["accent"]))
        if slot is not None:
            button.clicked.connect(slot)
        return button

    def check_box(self, text: str, checked: bool = False) -> QCheckBox:
        box = QCheckBox(text)
        box.setChecked(bool(checked))
        box.setCursor(Qt.PointingHandCursor)
        f = TH["field"]
        b = TH["field_border"]
        ac = QColor(TH["accent"]).name()
        box.setStyleSheet(
            "QCheckBox{color:%s;}"
            "QCheckBox::indicator{width:15px; height:15px; border-radius:4px;"
            " border:1px solid rgba(%d,%d,%d,%.2f); background: rgba(%d,%d,%d,%.2f);}"
            "QCheckBox::indicator:checked{background:%s; border-color:%s;}"
            % (TH["text"], b[0], b[1], b[2], b[3], f[0], f[1], f[2], f[3], ac, ac))
        return box

    def list_widget(self) -> QListWidget:
        widget = QListWidget()
        widget.setFrameShape(QFrame.NoFrame)
        widget.setStyleSheet(
            "QListWidget{background: rgba(255,255,255,0.07); border:1px solid rgba(%d,%d,%d,%.2f);"
            " border-radius:10px; padding:4px; color:%s;}"
            "QListWidget::item{padding:5px 7px; border-radius:6px;}"
            "QListWidget::item:selected{background: rgba(%d,%d,%d,0.55); color:%s;}"
            "QListWidget::item:hover{background: rgba(%d,%d,%d,0.28);}"
            % (TH["field_border"][0], TH["field_border"][1], TH["field_border"][2],
               TH["field_border"][3], TH["text"],
               TH["field"][0], TH["field"][1], TH["field"][2], TH["text"],
               TH["field"][0], TH["field"][1], TH["field"][2]))
        widget.setFont(QFont("Consolas", 9))
        widget.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        widget.setWordWrap(False)
        widget.setTextElideMode(Qt.ElideRight)
        return widget


class InstallTab(DlTab):
    """装 Minecraft 本体 / 加载器。"""

    KIND_LABELS = (("vanilla", "原版"), ("fabric", "Fabric"), ("forge", "Forge"),
                   ("neoforge", "NeoForge"), ("quilt", "Quilt"))

    def __init__(self, win: "MainWindow") -> None:
        super().__init__(win, "游戏本体",
                         "版本清单来自 Mojang 官方。选好版本和加载器就能装，装完回启动页刷一下。")
        self.rows: list[dict] = []
        self.shown: list[dict] = []
        self.kind = "vanilla"

        tools = QHBoxLayout()
        tools.setSpacing(8)
        self.search = self.field("过滤版本号，比如 1.21 或 26w")
        self.search.textChanged.connect(self._redraw)
        self.type_box = self.combo(["全部类型", "正式版", "快照", "远古版本"])
        self.type_box.currentIndexChanged.connect(self._redraw)
        self.only_new = self.check_box("只看未装")
        self.only_new.setMinimumWidth(88)
        self.only_new.stateChanged.connect(self._redraw)
        self.count_label = QLabel("正在读版本清单…")
        self.count_label.setStyleSheet("color: %s;" % TH["sub"])
        self.count_label.setFont(QFont(FONT_FAMILY, 9))
        tools.addWidget(self.search, 1)
        tools.addWidget(self.type_box)
        tools.addWidget(self.only_new)
        tools.addWidget(self.count_label)
        self.body.addLayout(tools)

        self.list = self.list_widget()
        self.list.currentRowChanged.connect(self._show_pick)
        self.body.addWidget(self.list, 1)

        kinds = QHBoxLayout()
        kinds.setSpacing(6)
        caption = QLabel("加载器")
        caption.setStyleSheet("color: %s;" % TH["sub"])
        caption.setFont(QFont(FONT_FAMILY, 9))
        kinds.addWidget(caption)
        self.kind_buttons: dict[str, QPushButton] = {}
        for value, text in self.KIND_LABELS:
            button = self.btn(text, lambda _=False, v=value: self.choose_kind(v), check=True)
            self.kind_buttons[value] = button
            kinds.addWidget(button)
        self.loader_edit = self.field("加载器版本，留空自动挑最新")
        kinds.addWidget(self.loader_edit, 1)
        self.body.addLayout(kinds)

        acts = QHBoxLayout()
        acts.setSpacing(8)
        self.pick_hint = QLabel("")
        self.pick_hint.setStyleSheet("color: %s;" % TH["sub"])
        self.pick_hint.setFont(QFont(FONT_FAMILY, 9))
        self.pick_hint.setWordWrap(True)
        acts.addWidget(self.pick_hint, 1)
        self.install_btn = self.btn("开始安装", self._start_install, primary=True)
        self.install_btn.setMinimumWidth(116)
        acts.addWidget(self.install_btn)
        self.body.addLayout(acts)
        self.choose_kind("vanilla")
        self.load()

    def choose_kind(self, value: str) -> None:
        self.kind = value
        for key, button in self.kind_buttons.items():
            button.setChecked(key == value)

    # ---- 清单
    def load(self) -> None:
        self.say("正在读版本清单…")

        def task():
            from minelight import mojang
            installer = mojang.Installer(_dl_game_dir(),
                                          source=str(CFG.get("source") or "auto"))
            rows = []
            for item in installer.list_versions():
                version_id = str(item.get("id") or "")
                if not version_id:
                    continue
                rows.append({"id": version_id, "type": str(item.get("type") or ""),
                             "time": str(item.get("releaseTime") or "")[:10]})
            rows.sort(key=lambda one: (one["time"], one["type"] == "release"), reverse=True)
            return rows

        self.run_bg(task, self._loaded, disable=[self.search, self.install_btn])

    def _loaded(self, rows) -> None:
        self.rows = list(rows or [])
        self._redraw()
        self.say("共 %d 个版本，本地已装 %d 个" % (len(self.rows), self._installed_count()))

    def _installed_ids(self) -> set[str]:
        ids = set()
        for row in (getattr(self.win, "_all_rows", None) or []):
            name = str(row.get("launch") or "")
            if name:
                ids.add(name)
        game_dir = _dl_game_dir()
        folder = os.path.join(game_dir, "versions")
        if os.path.isdir(folder):
            try:
                for name in os.listdir(folder):
                    if os.path.exists(os.path.join(folder, name, name + ".json")):
                        ids.add(name)
            except OSError:
                pass
        return ids

    def _installed_count(self) -> int:
        installed = self._installed_ids()
        return sum(1 for row in self.rows if row["id"] in installed)

    def _redraw(self) -> None:
        if not self.rows:
            return
        installed = self._installed_ids()
        keyword = self.search.text().strip().lower()
        index = self.type_box.currentIndex()
        wanted = ("", "release", "snapshot", "old")[max(0, min(3, index))]
        only_new = self.only_new.isChecked()
        self.shown = []
        for row in self.rows:
            if keyword and keyword not in row["id"].lower():
                continue
            kind = row.get("type") or ""
            if wanted == "old":
                if kind not in ("old_beta", "old_alpha"):
                    continue
            elif wanted and kind != wanted:
                continue
            if only_new and row["id"] in installed:
                continue
            self.shown.append(row)

        self.list.clear()
        labels = {"release": "正式版", "snapshot": "快照", "old_beta": "远古 beta",
                  "old_alpha": "远古 alpha"}
        for row in self.shown:
            mark = "  已装" if row["id"] in installed else ""
            self.list.addItem("%-16s %-9s %-11s%s" % (
                row["id"], labels.get(row.get("type") or "", row.get("type") or ""),
                row.get("time") or "", mark))
            if row["id"] in installed:
                self.list.item(self.list.count() - 1).setForeground(QColor(TH["muted"]))
        if self.shown:
            self.list.setCurrentRow(0)
        else:
            self.pick_hint.setText("没有符合条件的版本。")
        self.count_label.setText("%d / %d" % (len(self.shown), len(self.rows)))

    def _show_pick(self) -> None:
        position = self.list.currentRow()
        if position < 0 or position >= len(self.shown):
            return
        row = self.shown[position]
        if row["id"] in self._installed_ids():
            self.pick_hint.setText("%s 已经装过了，再装会覆盖一次。" % row["id"])
        else:
            self.pick_hint.setText("选了 %s（%s）→ 加载器选 %s"
                                   % (row["id"], row.get("time") or "",
                                      dict(self.KIND_LABELS).get(self.kind, self.kind)))

    # ---- 安装
    def _start_install(self) -> None:
        position = self.list.currentRow()
        if position < 0 or position >= len(self.shown):
            self.say("先在列表里选一个版本。")
            return
        if getattr(self.win, "_dl_installing", False):
            self.say("已经有一个安装任务在跑了，等它结束。")
            return
        mc = self.shown[position]["id"]
        loader = self.loader_edit.text().strip() or None
        kind = self.kind
        self.win._dl_installing = True
        self.install_btn.setEnabled(False)
        self.prog(0.0)
        self.say("开始安装 Minecraft %s（%s）…" % (mc, dict(self.KIND_LABELS)[kind]))
        self.note("开始安装：Minecraft %s / %s" % (mc, dict(self.KIND_LABELS)[kind]), "warn")

        def task():
            from minelight import fabric, forge, mojang, quilt
            installer = mojang.Installer(
                _dl_game_dir(), source=str(CFG.get("source") or "auto"),
                log=lambda message: self.note(str(message)),
                on_progress=lambda stage, fraction, detail="": (
                    self.prog(fraction), self.say(("%s %s" % (stage, detail)).strip())))
            if kind == "vanilla":
                installer.install(mc)
                return mc
            if kind == "fabric":
                return fabric.install(installer, mc, loader,
                                      on_stage=lambda stage, fraction, detail="": (
                                          self.prog(fraction),
                                          self.say(("%s %s" % (stage, detail)).strip())))
            if kind == "quilt":
                return quilt.install(installer, mc, loader,
                                     on_stage=lambda stage, fraction, detail="": (
                                         self.prog(fraction),
                                         self.say(("%s %s" % (stage, detail)).strip())))
            component = installer.java_component(installer.get_version_json(mc))
            java = installer.ensure_java(
                component,
                progress=lambda done, total, got, need, name="": (
                    self.prog((got / need) if need else 0.0),
                    self.say("准备 Java 运行时 %d/%d" % (got, need))))
            call = forge.install_neoforge if kind == "neoforge" else forge.install
            return call(installer, mc, loader, java_path=java,
                        on_stage=lambda stage, fraction, detail="": (
                            self.prog(fraction),
                            self.say(("%s %s" % (stage, detail)).strip())))

        self.run_bg(task, self._installed, on_fail=self._install_failed)

    def _install_failed(self, text: str) -> None:
        """安装失败要把「有任务在跑」的锁放掉，否则按钮永远点不动。"""
        self.win._dl_installing = False
        self.install_btn.setEnabled(True)
        self.prog(0.0)

    def _installed(self, result) -> None:
        self.win._dl_installing = False
        self.install_btn.setEnabled(True)
        self.prog(1.0)
        self.say("装好了：%s" % result)
        self.note("安装完成：%s" % result, "ok")
        self.win.log("安装完成，可以在启动页看到「%s」" % result, "ok")
        try:
            CFG["version_id"] = result
            self.win.save_config()
        except Exception:  # noqa: BLE001
            pass
        try:
            self.win.refresh_versions()
        except Exception:  # noqa: BLE001
            pass


class SearchTab(DlTab):
    """Modrinth 搜索：模组 / 资源包 / 光影共用一个面板。"""

    def __init__(self, win: "MainWindow", kind: str) -> None:
        titles = {"mod": ("模组", "从 Modrinth 搜模组，选中直接装进当前版本的 mods，前置模组会一起带上"),
                  "resourcepack": ("资源包", "从 Modrinth 搜资源包，装进当前版本的 resourcepacks"),
                  "shader": ("光影", "从 Modrinth 搜光影，装进当前版本的 shaderpacks")}
        title, desc = titles.get(kind, titles["mod"])
        super().__init__(win, title, desc)
        self.kind = kind
        self.hits: list[dict] = []

        tools = QHBoxLayout()
        tools.setSpacing(8)
        self.search = self.field("搜关键词；留空按下载量排")
        self.search.returnPressed.connect(self._search)
        sort_items = ["相关度", "下载量", "最近更新", "最新发布"]
        self.sort_box = self.combo(sort_items)
        self.sort_box.currentIndexChanged.connect(lambda _=0: self._search())
        self.ver_edit = self.field("游戏版本，如 1.21.1")
        _vid, mc, loader = _dl_ctx(self.win)
        self.ver_edit.setText(mc)
        self.ver_edit.setFixedWidth(120)
        self.go_btn = self.btn("搜索", self._search, primary=True)
        self.go_btn.setMinimumWidth(64)
        tools.addWidget(self.search, 1)
        tools.addWidget(self.sort_box)
        tools.addWidget(self.ver_edit)
        tools.addWidget(self.go_btn)
        self.body.addLayout(tools)

        self.list = self.list_widget()
        self.list.setFont(QFont(FONT_FAMILY, 9))
        self.body.addWidget(self.list, 1)

        acts = QHBoxLayout()
        acts.setSpacing(8)
        self.count_label = QLabel("")
        self.count_label.setStyleSheet("color: %s;" % TH["sub"])
        self.count_label.setFont(QFont(FONT_FAMILY, 9))
        acts.addWidget(self.count_label, 1)
        self.down_btn = self.btn("下载选中项", self._download, primary=True)
        self.down_btn.setMinimumWidth(116)
        acts.addWidget(self.down_btn)
        self.body.addLayout(acts)

        _vid, _mc, loader = _dl_ctx(self.win)
        if kind == "mod" and not loader:
            self.say("当前版本看不出加载器（原版装不了模组），下载前会按游戏版本筛。")
        QTimer.singleShot(400, self._first_search)

    def _first_search(self) -> None:
        if not self.hits and not self.list.count():
            self._search()

    def _sort_key(self) -> str:
        return ("relevance", "downloads", "updated", "newest")[
            max(0, min(3, self.sort_box.currentIndex()))]

    def _search(self) -> None:
        from_vid, _mc, loader = _dl_ctx(self.win)
        query = self.search.text().strip()
        mc = self.ver_edit.text().strip() or None
        sort = self._sort_key()
        kind = self.kind
        self.say("正在搜索…")

        def task():
            from minelight import modsearch
            use_loader = loader if kind == "mod" else None
            if kind == "mod":
                return modsearch.search(query, mc, use_loader or None, limit=30, sort=sort,
                                        project_type="mod")
            return modsearch.search_assets(query, mc, limit=30, sort=sort,
                                            project_type=kind)

        self.run_bg(task, self._show, disable=[self.go_btn, self.down_btn])

    def _fmt_row(self, hit: dict) -> str:
        """一行的文字：中文名（原文）+ 作者/下载量 + 简介。译文没回来就显示原文。"""
        tail = "%s · %s 次下载" % (hit.get("author") or "—",
                                   "{:,}".format(int(hit.get("downloads") or 0)))
        desc = str(hit.get("_zh_desc") or hit.get("description") or "")[:110]
        return "%s\n%s   %s" % (_zh_head(hit), tail, desc)

    def _show(self, data) -> None:
        hits = list((data or {}).get("hits") or [])
        self.hits = hits
        self.list.clear()
        for hit in hits:
            self.list.addItem(self._fmt_row(hit))
            self.list.item(self.list.count() - 1).setSizeHint(QSize(300, 46))
        if hits:
            self.list.setCurrentRow(0)
            mc = self.ver_edit.text().strip()
            self.count_label.setText(("筛 %s · " % mc if mc else "") + "%d 个结果" % len(hits))
            self.say("找到 %d 个结果" % len(hits))
            self.decorate(hits, self._fmt_row)
        else:
            self.count_label.setText("没搜到")
            self.say("没搜到符合条件的结果，换个关键词或去掉版本限制试试。")

    def _download(self) -> None:
        position = self.list.currentRow()
        if position < 0 or position >= len(self.hits):
            self.say("先在列表里选一个。")
            return
        hit = self.hits[position]
        pid = str(hit.get("project_id") or hit.get("slug") or "")
        if not pid:
            self.say("这个项目没有 id，下载不了。")
            return
        _vid, mc, loader = _dl_ctx(self.win)
        mc = self.ver_edit.text().strip() or None
        target = _dl_dir(self.win)
        kind = self.kind
        title = str(hit.get("title") or pid)
        self.say("正在准备下载 %s…" % title)

        def task():
            from minelight import modsearch
            if kind == "mod":
                items = modsearch.plan(pid, mc, loader or None)
                return modsearch.download(items, target, on_progress=lambda done, total,
                                           name: self.say("下载 %d/%d：%s" % (done, total, name)))
            items = modsearch.plan_asset(pid, mc, project_type=kind)
            return modsearch.download_assets(items, target, project_type=kind,
                                             on_progress=lambda done, total, name: self.say(
                                                 "下载 %d/%d：%s" % (done, total, name)))

        self.run_bg(task, self._downloaded)

    def _downloaded(self, result) -> None:
        added, replaced = (result or ([], []))[:2]
        names = list(added) + list(replaced)
        self.prog(1.0)
        if names:
            self.say("已装好 %d 个文件：%s（重启游戏生效）" % (len(names), "、".join(names[:4])))
            self.note("下载完成：" + "、".join(names), "ok")
        else:
            self.say("没下载到文件。")
            self.note("下载结束，但没有新文件", "warn")


class PackTab(DlTab):
    """整合包：搜 Modrinth 整合包，一键装成独立实例；也支持本地 zip / mrpack。"""

    def __init__(self, win: "MainWindow") -> None:
        super().__init__(win, "整合包",
                         "搜 Modrinth 整合包（.mrpack）直接装成独立实例；本地 zip / mrpack 也能导进来")
        self.hits: list[dict] = []

        tools = QHBoxLayout()
        tools.setSpacing(8)
        self.search = self.field("搜整合包；留空按下载量排")
        self.search.returnPressed.connect(self._search)
        self.ver_edit = self.field("游戏版本")
        _vid, mc, _loader = _dl_ctx(self.win)
        self.ver_edit.setText(mc)
        self.ver_edit.setFixedWidth(110)
        self.go_btn = self.btn("搜索", self._search, primary=True)
        self.go_btn.setMinimumWidth(64)
        self.local_btn = self.btn("从本地文件安装…", self._install_local)
        tools.addWidget(self.search, 1)
        tools.addWidget(self.ver_edit)
        tools.addWidget(self.go_btn)
        tools.addWidget(self.local_btn)
        self.body.addLayout(tools)

        self.list = self.list_widget()
        self.list.setFont(QFont(FONT_FAMILY, 9))
        self.body.addWidget(self.list, 1)

        acts = QHBoxLayout()
        acts.setSpacing(8)
        self.count_label = QLabel("")
        self.count_label.setStyleSheet("color: %s;" % TH["sub"])
        self.count_label.setFont(QFont(FONT_FAMILY, 9))
        acts.addWidget(self.count_label, 1)
        self.install_btn = self.btn("下载并安装", self._install, primary=True)
        self.install_btn.setMinimumWidth(116)
        acts.addWidget(self.install_btn)
        self.body.addLayout(acts)
        QTimer.singleShot(400, self._first_search)

    def _first_search(self) -> None:
        if not self.hits and not self.list.count():
            self._search()

    def _search(self) -> None:
        query = self.search.text().strip()
        mc = self.ver_edit.text().strip() or None
        self.say("正在搜索整合包…")

        def task():
            from minelight import modsearch
            return modsearch.search(query, mc, None, limit=30, sort="downloads",
                                    project_type="modpack")

        self.run_bg(task, self._show, disable=[self.go_btn, self.install_btn])

    def _fmt_row(self, hit: dict) -> str:
        desc = str(hit.get("_zh_desc") or hit.get("description") or "")[:64]
        return "%s\n%s · 下载量 %s" % (_zh_head(hit, 60), desc,
                                    "{:,}".format(int(hit.get("downloads") or 0)))

    def _show(self, data) -> None:
        hits = list((data or {}).get("hits") or [])
        self.hits = hits
        self.list.clear()
        for hit in hits:
            self.list.addItem(self._fmt_row(hit))
            self.list.item(self.list.count() - 1).setSizeHint(QSize(300, 46))
        if hits:
            self.list.setCurrentRow(0)
            mc = self.ver_edit.text().strip()
            self.count_label.setText(("筛 %s · " % mc if mc else "") + "%d 个" % len(hits))
            self.say("找到 %d 个整合包" % len(hits))
            self.decorate(hits, self._fmt_row)
        else:
            self.count_label.setText("没搜到")
            self.say("没搜到整合包。")

    def _install(self) -> None:
        position = self.list.currentRow()
        if position < 0 or position >= len(self.hits):
            self.say("先在列表里选一个整合包。")
            return
        hit = self.hits[position]
        pid = str(hit.get("project_id") or hit.get("slug") or "")
        title = str(hit.get("title") or pid)
        mc = self.ver_edit.text().strip() or None
        self._run_install(pid, title, str(hit.get("description") or ""), mc)

    def _run_install(self, pid: str, title: str, summary: str, mc: str | None,
                     local_path: str = "") -> None:
        if getattr(self.win, "_dl_installing", False):
            self.say("已经有一个安装任务在跑了，等它结束。")
            return
        self.win._dl_installing = True
        self.prog(0.0)
        self.say("开始处理整合包 %s…" % title)

        def task():
            from minelight import modpack, mojang, modsearch, net
            game_dir = _dl_game_dir()
            path = local_path
            plan = {}
            if not path:
                plan = modsearch.plan_pack(pid, mc)
                filename = os.path.basename(str(plan.get("filename") or "").replace("\\", "/"))
                if not filename or filename in (".", ".."):
                    filename = "pack.mrpack"
                cache = os.path.join(APP_DIR, "cache", "packs")
                os.makedirs(cache, exist_ok=True)
                path = os.path.join(cache, filename)
                self.say("正在下载 %s…" % filename)
                net.download_file(plan["url"], path, sha1=plan.get("sha1") or None,
                                  size=plan.get("size") or None, source="official")
            installer = mojang.Installer(
                game_dir, source=str(CFG.get("source") or "auto"),
                log=lambda message: self.note(str(message)),
                on_progress=lambda stage, fraction, detail="": (
                    self.prog(fraction * 0.2),
                    self.say(("%s %s" % (stage, detail)).strip())))
            meta = modpack.install(
                path, game_dir, installer, name=title, summary=summary,
                project_id=pid, pack_version=str(plan.get("version_number") or ""),
                on_stage=lambda stage, fraction, detail="": (
                    self.prog(0.2 + fraction * 0.8),
                    self.say(("%s %s" % (stage, detail)).strip())),
                log=lambda message: self.note(str(message)),
                cache_dir=os.path.join(APP_DIR, "cache", "cf"))
            return meta

        self.run_bg(task, self._installed, on_fail=self._install_failed,
                    disable=[self.go_btn, self.install_btn, self.local_btn])

    def _install_failed(self, text: str) -> None:
        self.win._dl_installing = False
        self.prog(0.0)

    def _installed(self, meta) -> None:
        self.win._dl_installing = False
        self.install_btn.setEnabled(True)
        self.prog(1.0)
        name = (meta or {}).get("name") or "整合包"
        self.say("整合包装好了：%s" % name)
        self.note("整合包安装完成：%s" % name, "ok")
        try:
            self.win.refresh_versions()
        except Exception:  # noqa: BLE001
            pass

    def _install_local(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self, "选整合包文件", str(CFG.get("game_dir") or ""),
            "整合包 (*.mrpack *.zip);;所有文件 (*)")
        if not path:
            return
        title = os.path.splitext(os.path.basename(path))[0]
        self._run_install("", title, "", None, local_path=path)


class ManageTab(DlTab):
    """当前版本的 mods 列表：启用 / 禁用 / 删除。"""

    def __init__(self, win: "MainWindow") -> None:
        super().__init__(win, "模组管理", "看当前版本的 mods 目录，能启停和删除；改完重启游戏生效")
        self.items: list[dict] = []

        tools = QHBoxLayout()
        tools.setSpacing(8)
        self.count_label = QLabel("")
        self.count_label.setStyleSheet("color: %s;" % TH["sub"])
        self.count_label.setFont(QFont(FONT_FAMILY, 9))
        tools.addWidget(self.count_label, 1)
        tools.addWidget(self.btn("打开 mods 目录", self._open_folder))
        refresh = self.btn("刷新", self._load, primary=True)
        refresh.setMinimumWidth(64)
        tools.addWidget(refresh)
        self.body.addLayout(tools)

        self.list = self.list_widget()
        self.list.setFont(QFont(FONT_FAMILY, 9))
        self.body.addWidget(self.list, 1)

        acts = QHBoxLayout()
        acts.setSpacing(8)
        self.toggle_btn = self.btn("启用 / 禁用", self._toggle)
        self.del_btn = self.btn("删除选中", self._delete)
        acts.addWidget(self.toggle_btn)
        acts.addWidget(self.del_btn)
        acts.addWidget(self.btn("添加模组…", self._add_mods, primary=True))
        acts.addStretch(1)
        self.body.addLayout(acts)
        self._load()

    def _load(self) -> None:
        folder = _dl_dir(self.win)

        def task():
            from minelight import mods
            return mods.scan(folder)

        self.run_bg(task, self._shown)

    def _shown(self, items) -> None:
        self.items = list(items or [])
        self.list.clear()
        for row in self.items:
            flag = "启用" if row.get("enabled") else "已禁用"
            size = int(row.get("size") or 0)
            self.list.addItem("%-28s %-16s %-5s %s" % (
                (row.get("name") or row.get("file") or "")[:28],
                (row.get("version") or "—")[:16], flag,
                ("%d KB" % (size // 1024)) if size else ""))
            if not row.get("enabled"):
                self.list.item(self.list.count() - 1).setForeground(QColor(TH["muted"]))
        self.count_label.setText("这个版本有 %d 个模组文件" % len(self.items))
        self.say("扫到 %d 个模组文件" % len(self.items))

    def _current(self) -> dict | None:
        position = self.list.currentRow()
        if position < 0 or position >= len(self.items):
            self.say("先在列表里选一个模组。")
            return None
        return self.items[position]

    def _toggle(self) -> None:
        row = self._current()
        if not row:
            return
        try:
            from minelight import mods
            was_on = bool(row.get("enabled"))
            path = mods.set_enabled(row["path"], not was_on)
            self.note("%s → %s" % (row.get("name") or row.get("file"),
                                    "禁用" if was_on else "启用"), "muted")
            self.say("已%s：%s" % ("禁用" if was_on else "启用", os.path.basename(path)))
        except Exception as exc:  # noqa: BLE001
            self.say("改不了：%s" % exc)
        self._load()

    def _delete(self) -> None:
        row = self._current()
        if not row:
            return
        answer = QMessageBox.question(
            self, "删除模组", "删掉「%s」？放进回收站，不会直接抹掉。"
            % (row.get("name") or row.get("file")), QMessageBox.Yes | QMessageBox.No)
        if answer != QMessageBox.Yes:
            return
        try:
            from minelight import mods
            mods.remove(row["path"])
            self.note("已删除：%s" % (row.get("file") or ""), "warn")
        except Exception as exc:  # noqa: BLE001
            self.say("删不掉：%s" % exc)
        self._load()

    def _open_folder(self) -> None:
        folder = _dl_dir(self.win)
        path = os.path.join(folder, "mods")
        try:
            os.makedirs(path, exist_ok=True)
            os.startfile(path)  # noqa: S606
        except OSError as exc:
            self.say("打不开目录：%s" % exc)

    def _add_mods(self) -> None:
        """从本地挑 jar 装进当前版本（拖放之外的另一种入口）。"""
        files, _ = QFileDialog.getOpenFileNames(
            self, "添加模组", str(CFG.get("game_dir") or ""),
            "模组 (*.jar);;所有文件 (*.*)")
        if not files:
            return
        try:
            from minelight import mods
            added, replaced, skipped = mods.install(files, _dl_dir(self.win))
        except Exception as exc:  # noqa: BLE001 - 装不进去要说原因
            self.say("添加失败：%s" % exc)
            return
        self.note("添加：新装 %d、覆盖 %d、跳过 %d" % (len(added), len(replaced), skipped), "ok")
        self.say("已添加 %d 个模组，重启游戏生效" % (len(added) + len(replaced)))
        self._load()


class DownloadPage(QWidget):
    """PCL 版式：左边一列下载类别，右边是所选类别的内容。"""

    def __init__(self, win: "MainWindow") -> None:
        super().__init__(win)
        self.win = win
        self.buttons: dict[str, QPushButton] = {}
        self.tabs: dict[str, QWidget] = {}

        outer = QVBoxLayout(self)
        outer.setContentsMargins(28, 22, 28, 22)
        outer.setSpacing(14)

        head = QHBoxLayout()
        head.setSpacing(10)
        title = QLabel("下载")
        title.setStyleSheet("color: %s;" % TH["text"])
        title.setFont(QFont(FONT_FAMILY, 20, QFont.Bold))
        sub = QLabel("装游戏本体、找模组和整合包；搜索走 Modrinth 官方源")
        sub.setStyleSheet("color: %s;" % TH["sub"])
        sub.setFont(QFont(FONT_FAMILY, 10))
        head.addWidget(title)
        head.addWidget(sub, 0, Qt.AlignBottom)
        head.addStretch(1)
        outer.addLayout(head)

        body = QHBoxLayout()
        body.setSpacing(14)

        nav_card = GlassPanel(win, radius=16)
        nav_card.setFixedWidth(232)
        nav = QVBoxLayout(nav_card)
        nav.setContentsMargins(10, 14, 10, 14)
        nav.setSpacing(4)
        cap = QLabel("下载内容")
        cap.setStyleSheet("color: %s;" % TH["text"])
        cap.setFont(QFont(FONT_FAMILY, 11, QFont.DemiBold))
        nav.addWidget(cap)
        hint = QLabel("挑一个类别")
        hint.setStyleSheet("color: %s;" % TH["sub"])
        hint.setFont(QFont(FONT_FAMILY, 8))
        nav.addWidget(hint)
        nav.addSpacing(6)

        entries = (("install", "游戏本体", "Minecraft 原版 / 加载器"),
                   ("mods", "模组", "Modrinth 搜索下载"),
                   ("pack", "整合包", "一键装成实例"),
                   ("packs", "资源包", "Modrinth 搜索下载"),
                   ("shaders", "光影", "Modrinth 搜索下载"),
                   ("manage", "模组管理", "当前版本的 mods"))
        for key, text, tail in entries:
            button = QPushButton("%s\n%s" % (text, tail))
            button.setCursor(Qt.PointingHandCursor)
            button.setCheckable(True)
            button.setMinimumHeight(50)
            # 选中态只加「背景 + 左侧强调条 + 加粗」，不把两行文字一起染成强调色：
            # 一行标题一行副标题全长成一个颜色，看着像糊在一起
            button.setStyleSheet(
                "QPushButton{text-align:left; padding:6px 12px; border:0; border-radius:10px;"
                " background: transparent; color:%s; font-size:12px;}"
                "QPushButton:hover{background: rgba(%d,%d,%d,0.22);}"
                "QPushButton:checked{background: rgba(%d,%d,%d,0.45); color:%s;"
                " border-left:3px solid %s; padding-left:9px; font-weight:600;}"
                % (TH["text"], TH["field"][0], TH["field"][1], TH["field"][2],
                   TH["field"][0], TH["field"][1], TH["field"][2], TH["text"],
                   TH["accent"]))
            button.clicked.connect(lambda _=False, k=key: self.show_tab(k))
            self.buttons[key] = button
            nav.addWidget(button)
        nav.addStretch(1)
        body.addWidget(nav_card)

        self.stack = QStackedWidget()
        self.stack.setStyleSheet("QStackedWidget{background: transparent;}")
        holders: dict[str, QWidget] = {}
        for key in ("install", "mods", "pack", "packs", "shaders", "manage"):
            holder = GlassPanel(win, radius=16)
            lay = QVBoxLayout(holder)
            lay.setContentsMargins(20, 16, 20, 16)
            holders[key] = holder
            self.stack.addWidget(holder)
        body.addWidget(self.stack, 1)
        outer.addLayout(body, 1)

        self.holders = holders
        self._built: set[str] = set()
        self.show_tab("install")

    # ---- 懒建面板：第一次点开才实例化，省内存也省网络
    def _ensure(self, key: str) -> None:
        if key in self._built:
            return
        builder = {"install": lambda: InstallTab(self.win),
                   "mods": lambda: SearchTab(self.win, "mod"),
                   "pack": lambda: PackTab(self.win),
                   "packs": lambda: SearchTab(self.win, "resourcepack"),
                   "shaders": lambda: SearchTab(self.win, "shader"),
                   "manage": lambda: ManageTab(self.win)}.get(key)
        if builder is None:
            return
        widget = builder()
        self.holders[key].layout().addWidget(widget)
        self.tabs[key] = widget
        self._built.add(key)

    def show_tab(self, key: str) -> None:
        order = ["install", "mods", "pack", "packs", "shaders", "manage"]
        if key not in order:
            key = "install"
        self._ensure(key)
        self.stack.setCurrentIndex(order.index(key))
        for name, button in self.buttons.items():
            button.setChecked(name == key)

    def refresh_on_show(self) -> None:
        for key, tab in list(self.tabs.items()):
            if key == "manage" and hasattr(tab, "_load"):
                tab._load()
            if key == "install" and not tab.rows:
                tab.load()





# ---------------------------------------------------------------- 联机 / 关于

def _light_ui() -> bool:
    return TH["text"] == "#1f2329"


def _solid_bg(alpha: float = 1.0) -> str:
    """对话框/菜单这种不能透明的地方，用与主题匹配的实色底。"""
    return "rgba(%d,%d,%d,%.2f)" % ((250, 250, 252, alpha) if _light_ui()
                                    else (26, 28, 33, alpha))


def _field_style() -> str:
    """对话框里的输入框：对话框是实色底，字段不能再用玻璃那套半透明白。"""
    b = TH["field_border"]
    if _light_ui():
        bg = "rgba(255,255,255,0.98)"
        border = "rgba(20,26,34,0.18)"
    else:
        bg = "rgba(255,255,255,0.07)"
        border = "rgba(%d,%d,%d,0.20)" % (b[0], b[1], b[2])
    return ("QLineEdit{background: %s; border:1px solid %s; border-radius:8px;"
            " padding:6px 9px; color:%s; selection-background-color:%s;}"
            "QLineEdit:focus{border-color:%s;}"
            % (bg, border, TH["text"], TH["accent"], TH["accent"]))


def _ghost_style() -> str:
    g = TH["btn_ghost"]
    b = TH["field_border"]
    return ("QPushButton{background: rgba(%d,%d,%d,%.2f);"
            " border:1px solid rgba(%d,%d,%d,%.2f); border-radius:8px;"
            " padding:4px 12px; color:%s;}"
            "QPushButton:hover{background: rgba(%d,%d,%d,%.2f);}"
            "QPushButton:disabled{color:%s;}"
            % (g[0], g[1], g[2], g[3], b[0], b[1], b[2], b[3], TH["text"],
               g[0], g[1], g[2], min(1.0, g[3] + 0.14), TH["muted"]))


def _menu_style() -> str:
    if _light_ui():
        hover = "rgba(15,130,255,0.14)"
        line = "rgba(20,26,34,0.12)"
        edge = "rgba(20,26,34,0.14)"
    else:
        hover = "rgba(255,255,255,0.10)"
        line = "rgba(255,255,255,0.14)"
        edge = "rgba(255,255,255,0.16)"
    return ("QMenu{background: %s; color:%s; border:1px solid %s;"
            " border-radius:8px; padding:5px;}"
            "QMenu::item{padding:6px 20px; border-radius:5px;}"
            "QMenu::item:selected{background: %s;}"
            "QMenu::separator{height:1px; background: %s; margin:4px 6px;}"
            % (_solid_bg(), TH["text"], edge, hover, line))


def _table_style() -> str:
    f = TH["field"]
    b = TH["field_border"]
    return (
        "QTableWidget{background: rgba(255,255,255,%.2f);"
        " border:1px solid rgba(%d,%d,%d,%.2f); border-radius:10px; color:%s;"
        " selection-background-color: rgba(%d,%d,%d,0.55); selection-color:%s; outline:0;}"
        "QTableWidget::item{padding:0 8px; border:0;}"
        "QHeaderView::section{background: transparent; color:%s; border:0;"
        " border-bottom:1px solid rgba(%d,%d,%d,%.2f); padding:0 8px; font-weight:600;}"
        "QTableCornerButton::section{background: transparent; border:0;}"
        "QScrollBar:vertical{background: transparent; width:9px; margin:2px;}"
        "QScrollBar::handle:vertical{background: rgba(%d,%d,%d,0.28); border-radius:4px;"
        " min-height:26px;}"
        "QScrollBar::add-line:vertical,QScrollBar::sub-line:vertical{height:0;}"
        "QScrollBar::add-page:vertical,QScrollBar::sub-page:vertical{background: transparent;}"
        % (0.07 if not _light_ui() else 0.10, b[0], b[1], b[2], b[3], TH["text"],
           f[0], f[1], f[2], TH["text"], TH["sub"],
           b[0], b[1], b[2], b[3], 255, 255, 255))


def _list_style() -> str:
    f = TH["field"]
    b = TH["field_border"]
    return ("QListWidget{background: rgba(255,255,255,%.2f);"
            " border:1px solid rgba(%d,%d,%d,%.2f); border-radius:10px; padding:4px;"
            " color:%s; outline:0;}"
            "QListWidget::item{padding:5px 7px; border-radius:6px;}"
            "QListWidget::item:selected{background: rgba(%d,%d,%d,0.55); color:%s;}"
            "QListWidget::item:hover{background: rgba(%d,%d,%d,0.24);}"
            % (0.07 if not _light_ui() else 0.10, b[0], b[1], b[2], b[3], TH["text"],
               f[0], f[1], f[2], TH["text"], f[0], f[1], f[2]))


class GlassDialog(QDialog):
    """自绘圆角对话框：跟主题配色、Enter 确认、Esc 取消、可拖动。"""

    def __init__(self, win: "MainWindow", title: str, width: int = 470) -> None:
        super().__init__(win)
        self.win = win
        self.setWindowFlags(Qt.Dialog | Qt.FramelessWindowHint)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setModal(True)
        self.setFixedWidth(width)
        self._drag_at = None
        self._centered = False

        shell = QVBoxLayout(self)
        shell.setContentsMargins(0, 0, 0, 0)
        shell.setSpacing(0)

        head = QHBoxLayout()
        head.setContentsMargins(20, 16, 14, 4)
        cap = QLabel(title)
        cap.setStyleSheet("color: %s;" % TH["text"])
        cap.setFont(QFont(FONT_FAMILY, 12, QFont.DemiBold))
        close = QPushButton("✕")
        close.setCursor(Qt.PointingHandCursor)
        close.setFixedSize(26, 24)
        close.setStyleSheet(
            "QPushButton{background: transparent; border:0; color:%s;}"
            "QPushButton:hover{background: rgba(120,120,120,0.22); border-radius:6px;}"
            % TH["muted"])
        close.clicked.connect(self.reject)
        head.addWidget(cap)
        head.addStretch(1)
        head.addWidget(close)
        shell.addLayout(head)

        self.content = QVBoxLayout()
        self.content.setContentsMargins(20, 6, 20, 4)
        self.content.setSpacing(6)
        shell.addLayout(self.content)

        self.buttons = QHBoxLayout()
        self.buttons.setContentsMargins(20, 10, 20, 18)
        self.buttons.setSpacing(8)
        self.buttons.addStretch(1)
        shell.addLayout(self.buttons)

    # ---------------------------------------------------------- 小件
    def note(self, text: str) -> QLabel:
        lab = QLabel(text)
        lab.setStyleSheet("color: %s;" % TH["muted"])
        lab.setFont(QFont(FONT_FAMILY, 9))
        lab.setWordWrap(True)
        return lab

    def field(self, placeholder: str = "") -> QLineEdit:
        edit = QLineEdit()
        if placeholder:
            edit.setPlaceholderText(placeholder)
        edit.setMinimumHeight(32)
        edit.setStyleSheet(_field_style())
        return edit

    def add_buttons(self, *specs) -> None:
        """specs 里每项是 (文案, 槽, 是否主按钮)。"""
        for text, slot, primary in specs:
            btn = QPushButton(text)
            btn.setCursor(Qt.PointingHandCursor)
            btn.setMinimumHeight(32)
            btn.setMinimumWidth(92)
            btn.setStyleSheet(self.win._accent_css(compact=True) if primary
                              else _ghost_style())
            if primary:
                btn.setDefault(True)
            if slot is not None:
                btn.clicked.connect(slot)
            self.buttons.addWidget(btn)

    # ---------------------------------------------------------- 外观
    def paintEvent(self, event) -> None:  # noqa: N802 - Qt 命名
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        rect = QRectF(self.rect()).adjusted(1.0, 1.0, -1.0, -1.0)
        path = QPainterPath()
        path.addRoundedRect(rect, 14, 14)
        painter.setClipPath(path)
        base = (250, 250, 252) if _light_ui() else (26, 28, 33)
        painter.fillPath(path, QColor(base[0], base[1], base[2], 247))
        f = TH["film"]
        painter.fillPath(path, QColor(f[0], f[1], f[2], 70))
        painter.setClipping(False)
        b = TH["border"]
        painter.setPen(QPen(QColor(b[0], b[1], b[2],
                                   max(80, int(b[3] * 255))), 1))
        painter.drawRoundedRect(rect, 14, 14)

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        if self._centered:
            return
        self._centered = True
        parent = self.parentWidget()
        if parent is not None:
            center = parent.mapToGlobal(parent.rect().center())
            self.move(center.x() - self.width() // 2,
                      center.y() - self.height() // 2)

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.LeftButton:
            self._drag_at = event.globalPosition().toPoint() - self.pos()
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:  # noqa: N802
        if self._drag_at is not None and event.buttons() & Qt.LeftButton:
            self.move(event.globalPosition().toPoint() - self._drag_at)
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        self._drag_at = None
        super().mouseReleaseEvent(event)


class SelfCheckDialog(GlassDialog):
    """版本自检：把启动这个版本要用到的文件挨个点一遍，缺的顺手补。

    检查在后台线程跑（资源文件几千个，主线程卡住界面就白了），结果经信号回主线程渲染；
    「修复缺失」走 minelight.selfcheck.repair，复用启动器那套测速选源 + 失败补下。
    """

    sig_done = Signal(dict)
    sig_failed = Signal(str)
    sig_progress = Signal(str)
    sig_recheck = Signal()

    def __init__(self, win: "MainWindow", row: dict) -> None:
        super().__init__(win, "版本自检", width=600)
        self.row = dict(row or {})
        self.version_id = str(self.row.get("launch") or "")
        self.result: dict | None = None
        self._busy = False
        self._cancel = threading.Event()

        head = QLabel(str(self.row.get("name") or self.version_id or "这个版本"))
        head.setStyleSheet("color: %s;" % TH["text"])
        head.setFont(QFont(FONT_FAMILY, 12, QFont.DemiBold))
        self.content.addWidget(head)

        self.hint = self.note("准备检查…")
        self.content.addWidget(self.hint)

        self.body = QTextEdit()
        self.body.setReadOnly(True)
        self.body.setMinimumHeight(300)
        self.body.setFont(QFont(FONT_FAMILY, 9))
        if _light_ui():
            bg, border = "rgba(255,255,255,0.98)", "rgba(20,26,34,0.18)"
        else:
            b = TH["field_border"]
            bg, border = "rgba(255,255,255,0.06)", "rgba(%d,%d,%d,0.20)" % (b[0], b[1], b[2])
        self.body.setStyleSheet(
            "QTextEdit{background:%s; border:1px solid %s; border-radius:10px;"
            " padding:8px 10px; color:%s;}"
            % (bg, border, TH["sub"]))
        self.content.addWidget(self.body)

        self.dir_btn = self._button("打开游戏目录", lambda: self.win._open_game_dir())
        self.again_btn = self._button("重新检查", self.start_check)
        self.fix_btn = self._button("修复缺失", self.start_fix, primary=True)
        self._button("关闭", self._close)
        self.fix_btn.setEnabled(False)

        self.sig_done.connect(self._on_done)
        self.sig_failed.connect(self._on_failed)
        self.sig_progress.connect(self.hint.setText)
        self.sig_recheck.connect(self.start_check)
        QTimer.singleShot(0, self.start_check)

    # ---------------------------------------------------------- 小件
    def _button(self, text: str, slot, primary: bool = False) -> QPushButton:
        btn = QPushButton(text)
        btn.setCursor(Qt.PointingHandCursor)
        btn.setMinimumHeight(32)
        btn.setMinimumWidth(96)
        btn.setStyleSheet(self.win._accent_css(compact=True) if primary else _ghost_style())
        btn.clicked.connect(lambda _=False: slot())
        self.buttons.addWidget(btn)
        return btn

    def _installer(self):
        from minelight import mojang
        return mojang.Installer(
            str(CFG.get("game_dir") or ""), source=str(CFG.get("source") or "auto"),
            log=lambda message: self.sig_progress.emit(str(message)),
            cancel=threading.Event(), on_progress=None)

    # ---------------------------------------------------------- 检查
    def start_check(self) -> None:
        if self._busy:
            return
        self._busy = True
        self.result = None
        self.body.setPlainText("")
        self.fix_btn.setEnabled(False)
        self.again_btn.setEnabled(False)
        self.hint.setText("正在检查：版本描述 → 客户端 jar → 依赖库 → 资源文件 → Java…")
        threading.Thread(target=self._work_check, name="selfcheck", daemon=True).start()

    def _work_check(self) -> None:
        try:
            from minelight import selfcheck
            if not self.version_id:
                raise RuntimeError("没有选中版本")
            result = selfcheck.check(self._installer(), self.version_id,
                                     active_dir=_active_game_dir(self.row),
                                     java_exe=str(CFG.get("java_path") or ""))
        except Exception as error:      # noqa: BLE001 - 自检失败要把原因说给人听
            self.sig_failed.emit(str(error))
            return
        self.sig_done.emit(result)

    def _on_done(self, result: dict) -> None:
        from minelight import selfcheck
        self._busy = False
        self.result = result
        self.body.setPlainText("\n".join(selfcheck.summary_lines(result)))
        self.again_btn.setEnabled(True)
        self.fix_btn.setEnabled(bool(result.get("repairs")))
        stats = result.get("stats") or {}
        self.hint.setText("检查完成，用时 %.1f 秒" % float(stats.get("seconds") or 0))
        if result.get("issues"):
            self.win.log("版本自检「%s」：%d 个问题，%d 个文件可补"
                         % (self.version_id, len(result["issues"]),
                            len(result.get("repairs") or [])),
                         "warn" if result.get("blocking") else "muted")
        else:
            self.win.log("版本自检「%s」：文件齐全" % self.version_id, "ok")

    def _on_failed(self, message: str) -> None:
        self._busy = False
        self.body.setPlainText("自检没跑起来：\n%s" % message)
        self.hint.setText("检查失败")
        self.again_btn.setEnabled(True)
        self.win.log("版本自检失败：%s" % message, "warn")

    # ---------------------------------------------------------- 修复
    def start_fix(self) -> None:
        tasks = list((self.result or {}).get("repairs") or [])
        if self._busy or not tasks:
            return
        self._busy = True
        self._cancel.clear()
        self.fix_btn.setEnabled(False)
        self.again_btn.setEnabled(False)
        self.body.append("")
        self.body.append("开始补 %d 个文件…（关掉窗口会停下）" % len(tasks))
        self.hint.setText("正在修复…")
        threading.Thread(target=self._work_fix, args=(tasks,), name="selfcheck-fix",
                         daemon=True).start()

    def _work_fix(self, tasks: list[dict]) -> None:
        try:
            from minelight import selfcheck
            outcome = selfcheck.repair(
                tasks, source=str(CFG.get("source") or "auto"),
                log=lambda message: self.sig_progress.emit(str(message)),
                on_progress=lambda done, total, got, need, name="":
                self.sig_progress.emit("修复中 %d/%d %s" % (done, total, name)),
                cancel=self._cancel)
        except Exception as error:      # noqa: BLE001
            self.sig_failed.emit(str(error))
            return
        if not outcome.get("ok"):
            self.sig_failed.emit(str(outcome.get("error") or "下载失败"))
            return
        self.win.log("版本自检修复：补回 %d 个文件" % int(outcome.get("count") or 0), "ok")
        self._busy = False
        self.sig_recheck.emit()

    # ---------------------------------------------------------- 关闭
    def _close(self) -> None:
        self.reject()

    def reject(self) -> None:
        self._cancel.set()          # 修复还在跑就让它停，别留个后台线程继续下
        super().reject()


class OnlinePage(QWidget):
    """联机：servers.dat 里的服务器 + 局域网广播扫到的世界。"""

    sig_ping = Signal(int, int, object)
    sig_lan = Signal(object)

    def __init__(self, win: "MainWindow") -> None:
        super().__init__(win)
        self.win = win
        self.entries: list[dict] = []
        self.lan_entries: list[dict] = []
        self._seq = 0
        self._pending: set[int] = set()
        self._scanning = False
        self._build()
        self.sig_ping.connect(self._apply_ping)
        self.sig_lan.connect(self._apply_lan)

    # ---------------------------------------------------------- 小件
    def _label(self, text: str = "", muted: bool = True, size: int = 9) -> QLabel:
        lab = QLabel(text)
        lab.setStyleSheet("color: %s;" % (TH["sub"] if muted else TH["text"]))
        lab.setFont(QFont(FONT_FAMILY, size))
        lab.setWordWrap(True)
        return lab

    def _ghost(self, text: str, slot=None, primary: bool = False) -> QPushButton:
        btn = QPushButton(text)
        btn.setCursor(Qt.PointingHandCursor)
        btn.setMinimumHeight(30)
        btn.setMinimumWidth(72)
        btn.setStyleSheet(self.win._accent_css(compact=True) if primary
                          else _ghost_style())
        if slot is not None:
            btn.clicked.connect(slot)
        return btn

    def _table(self, headers, widths) -> QTableWidget:
        table = QTableWidget(0, len(headers))
        table.setHorizontalHeaderLabels(list(headers))
        table.verticalHeader().setVisible(False)
        table.verticalHeader().setDefaultSectionSize(32)
        table.setShowGrid(False)
        table.setFrameShape(QFrame.NoFrame)
        table.setSelectionBehavior(QAbstractItemView.SelectRows)
        table.setSelectionMode(QAbstractItemView.SingleSelection)
        table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        table.setWordWrap(False)
        table.setTextElideMode(Qt.ElideRight)
        table.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel)
        table.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        table.horizontalHeader().setHighlightSections(False)
        table.horizontalHeader().setFixedHeight(32)
        header = table.horizontalHeader()
        for column, width in enumerate(widths):
            if width is None:
                header.setSectionResizeMode(column, QHeaderView.Stretch)
            else:
                header.setSectionResizeMode(column, QHeaderView.Fixed)
                table.setColumnWidth(column, int(width))
        table.setStyleSheet(_table_style())
        table.setFont(QFont(FONT_FAMILY, 9))
        return table

    # ---------------------------------------------------------- 骨架
    def _build(self) -> None:
        outer = QVBoxLayout(self)
        outer.setContentsMargins(28, 22, 28, 22)
        outer.setSpacing(14)

        head = QHBoxLayout()
        head.setSpacing(10)
        title = QLabel("联机")
        title.setStyleSheet("color: %s;" % TH["text"])
        title.setFont(QFont(FONT_FAMILY, 20, QFont.Bold))
        sub = QLabel("服务器列表 + 同一 WiFi 下的局域网世界")
        sub.setStyleSheet("color: %s;" % TH["sub"])
        sub.setFont(QFont(FONT_FAMILY, 10))
        head.addWidget(title)
        head.addWidget(sub, 0, Qt.AlignBottom)
        head.addStretch(1)
        head.addWidget(self._ghost("刷新状态", self.refresh))
        outer.addLayout(head)

        body = QHBoxLayout()
        body.setSpacing(14)

        left = GlassPanel(self.win, radius=16)
        lay = QVBoxLayout(left)
        lay.setContentsMargins(18, 14, 18, 14)
        lay.setSpacing(8)
        bar = QHBoxLayout()
        bar.setSpacing(8)
        cap = QLabel("服务器列表")
        cap.setStyleSheet("color: %s;" % TH["text"])
        cap.setFont(QFont(FONT_FAMILY, 11, QFont.DemiBold))
        bar.addWidget(cap)
        bar.addStretch(1)
        bar.addWidget(self._ghost("打开 servers.dat 目录", self._open_folder))
        bar.addWidget(self._ghost("添加服务器", self._add_dialog, primary=True))
        lay.addLayout(bar)

        self.counter = self._label("", size=9)
        lay.addWidget(self.counter)

        self.table = self._table(("服务器", "地址", "状态", "延迟"),
                                 (132, None, 112, 70))
        if self.table.horizontalHeaderItem(3) is not None:
            self.table.horizontalHeaderItem(3).setTextAlignment(
                Qt.AlignRight | Qt.AlignVCenter)
        self.table.doubleClicked.connect(lambda index: self._join(index.row()))
        self.table.setContextMenuPolicy(Qt.CustomContextMenu)
        self.table.customContextMenuRequested.connect(self._menu)
        lay.addWidget(self.table, 1)
        tip = self._label("双击一行直接进去；右键可复制地址或删除。", size=9)
        tip.setMinimumHeight(18)
        lay.addWidget(tip)
        body.addWidget(left, 1)

        right = GlassPanel(self.win, radius=16)
        right.setFixedWidth(312)
        lay2 = QVBoxLayout(right)
        lay2.setContentsMargins(18, 14, 18, 14)
        lay2.setSpacing(8)
        cap2 = QLabel("局域网世界")
        cap2.setStyleSheet("color: %s;" % TH["text"])
        cap2.setFont(QFont(FONT_FAMILY, 11, QFont.DemiBold))
        lay2.addWidget(cap2)
        lay2.addWidget(self._label("同一 WiFi 下别人开了「对局域网开放」，这里就能扫到。",
                                   size=9))
        self.scan_btn = self._ghost("扫描局域网世界", self._scan, primary=True)
        self.scan_btn.setMinimumHeight(34)
        lay2.addWidget(self.scan_btn)
        self.lan_status = self._label("还没扫描", size=9)
        lay2.addWidget(self.lan_status)

        self.lan_list = QListWidget()
        self.lan_list.setFrameShape(QFrame.NoFrame)
        self.lan_list.setStyleSheet(_list_style())
        self.lan_list.setFont(QFont(FONT_FAMILY, 9))
        self.lan_list.setWordWrap(False)
        self.lan_list.setTextElideMode(Qt.ElideRight)
        self.lan_list.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.lan_list.itemDoubleClicked.connect(self._join_lan)
        lay2.addWidget(self.lan_list, 1)
        lan_tip = self._label("双击一行进入；扫不到就确认防火墙放行了 javaw.exe。",
                              size=9)
        lan_tip.setMinimumHeight(34)
        lay2.addWidget(lan_tip)
        body.addWidget(right, 0)

        outer.addLayout(body, 1)

    # ---------------------------------------------------------- 数据
    def refresh_on_show(self) -> None:
        self.refresh()

    def refresh(self) -> None:
        try:
            from minelight import servers
        except Exception as exc:  # noqa: BLE001
            self.win.log("联机模块不可用：%s" % exc, "err")
            return
        game_dir = str(CFG.get("game_dir") or "")
        try:
            self.entries = list(servers.load(game_dir)) if game_dir else []
        except OSError as exc:
            self.entries = []
            self.win.log("读 servers.dat 失败：%s" % exc, "warn")

        self.table.setRowCount(0)
        self.table.setRowCount(len(self.entries))
        for row, item in enumerate(self.entries):
            values = (item.get("name") or item.get("ip") or "服务器",
                      item.get("ip") or "", "检测中…", "")
            for column, text in enumerate(values):
                cell = QTableWidgetItem(str(text))
                cell.setFlags(Qt.ItemIsEnabled | Qt.ItemIsSelectable)
                cell.setToolTip(str(text))
                if column == 3:
                    cell.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
                self.table.setItem(row, column, cell)

        count = len(self.entries)
        self.counter.setText("%d 个服务器 · 正在测延迟" % count if count
                             else "还没有服务器，点右上「添加服务器」")
        if not count:
            self._pending = set()
            return
        self.win.log("联机：读到 %d 个服务器，正在测延迟" % count, "muted")
        self._seq += 1
        self._pending = set(range(count))
        payload = [dict(item) for item in self.entries]
        threading.Thread(target=self._probe_all, args=(self._seq, payload),
                         daemon=True).start()

    def _probe_all(self, seq: int, items: list[dict]) -> None:
        try:
            from minelight import servers
        except Exception:  # noqa: BLE001
            return
        for index, item in enumerate(items):
            if seq != self._seq:  # 又刷新了一次，这批结果作废
                return
            try:
                result = servers.ping(str(item.get("host") or ""),
                                      str(item.get("port") or "25565"))
            except Exception as exc:  # noqa: BLE001
                result = {"online": False, "error": str(exc), "latency": 0}
            self.sig_ping.emit(seq, index, result)

    def _apply_ping(self, seq: int, index: int, result: dict) -> None:
        if seq != self._seq or index >= self.table.rowCount():
            return
        status = self.table.item(index, 2)
        ping = self.table.item(index, 3)
        if status is None or ping is None:
            return
        if result.get("online"):
            players = str(result.get("players") or "")
            online = players.split("/")[0] if players else ""
            status.setText(("在线 " + online).strip())
            ping.setText("%d ms" % int(result.get("latency") or 0))
            status.setForeground(QColor(TH["ok"]))
            ping.setForeground(QColor(TH["ok"]))
            tip = []
            if players:
                tip.append("在线玩家 %s" % players)
            if result.get("version"):
                tip.append("版本 %s" % result.get("version"))
            if result.get("motd"):
                tip.append(str(result.get("motd")))
            status.setToolTip("\n".join(tip))
        else:
            status.setText("连不上")
            ping.setText("—")
            status.setForeground(QColor(TH["muted"]))
            ping.setForeground(QColor(TH["muted"]))
            status.setToolTip(str(result.get("error") or "没有响应"))
        self._pending.discard(index)
        if not self._pending:
            self.counter.setText("%d 个服务器" % len(self.entries))

    # ---------------------------------------------------------- 行为
    def _open_folder(self) -> None:
        path = str(CFG.get("game_dir") or "")
        if not path:
            QMessageBox.information(self, "联机", "还没设游戏目录。")
            return
        try:
            os.makedirs(path, exist_ok=True)
            os.startfile(path)  # noqa: S606
        except OSError as exc:
            QMessageBox.warning(self, "打不开目录", "%s\n\n%s" % (path, exc))

    def _add_dialog(self) -> None:
        game_dir = str(CFG.get("game_dir") or "")
        if not game_dir:
            QMessageBox.information(self, "联机", "先到「设置」里选一个游戏目录。")
            return
        dlg = GlassDialog(self.win, "添加服务器", 480)
        dlg.content.addWidget(dlg.note("名字（留空就用地址）"))
        name = dlg.field()
        dlg.content.addWidget(name)
        dlg.content.addWidget(dlg.note("地址（IP 或域名，可带 :端口，默认 25565）"))
        addr = dlg.field("mc.example.com:25565")
        dlg.content.addWidget(addr)
        dlg.content.addSpacing(4)
        addr.setFocus()

        def commit() -> None:
            text = addr.text().strip()
            if not text:
                QMessageBox.information(dlg, "提示", "地址不能为空。")
                return
            try:
                from minelight import servers
                host, port = servers.parse_address(text)
                if not host:
                    QMessageBox.information(dlg, "提示", "地址看起来不对，检查一下。")
                    return
                servers.add(game_dir, name.text(), "%s:%s" % (host, port))
            except OSError as exc:
                QMessageBox.warning(dlg, "添加失败", str(exc))
                return
            self.win.log("联机：添加服务器 %s:%s" % (host, port), "ok")
            dlg.accept()
            self.refresh()

        dlg.add_buttons(("取消", dlg.reject, False), ("添加", commit, True))
        dlg.exec()

    def _menu(self, pos) -> None:  # noqa: ANN001 - Qt 槽
        row = self.table.rowAt(pos.y())
        if not (0 <= row < len(self.entries)):
            return
        self.table.selectRow(row)
        menu = QMenu(self)
        menu.setStyleSheet(_menu_style())
        act_join = menu.addAction("进入这个服务器")
        act_copy = menu.addAction("复制地址")
        menu.addSeparator()
        act_delete = menu.addAction("删除")
        picked = menu.exec(self.table.viewport().mapToGlobal(pos))
        if picked is act_join:
            self._join(row)
        elif picked is act_copy:
            self._copy(row)
        elif picked is act_delete:
            self._delete(row)

    def _copy(self, row: int) -> None:
        address = str(self.entries[row].get("ip") or "")
        QApplication.clipboard().setText(address)
        self.win.log("已复制服务器地址：%s" % address, "muted")

    def _delete(self, row: int) -> None:
        item = self.entries[row]
        answer = QMessageBox.question(
            self, "删除服务器",
            "从列表里去掉「%s」？\n\n只改 servers.dat，不影响游戏本身。" % item.get("name"),
            QMessageBox.Yes | QMessageBox.No)
        if answer != QMessageBox.Yes:
            return
        try:
            from minelight import servers
            servers.remove(str(CFG.get("game_dir") or ""), row)
        except OSError as exc:
            QMessageBox.warning(self, "删除失败", str(exc))
            return
        self.win.log("联机：删除服务器 %s" % item.get("name"), "muted")
        self.refresh()

    def _join(self, row: int) -> None:
        if not (0 <= row < len(self.entries)):
            return
        if self.win._launching:
            QMessageBox.information(self, "联机", "有任务正在跑，等它结束再进服务器。")
            return
        address = str(self.entries[row].get("ip") or "")
        self.win.log("联机：准备进入 %s" % address, "muted")
        self.win.start_launch(server=address)

    def _join_lan(self, item: QListWidgetItem) -> None:
        index = self.lan_list.row(item)
        if not (0 <= index < len(self.lan_entries)):
            return
        if self.win._launching:
            QMessageBox.information(self, "联机", "有任务正在跑，等它结束再进服务器。")
            return
        address = str(self.lan_entries[index].get("ip") or "")
        self.win.log("联机：准备进入 %s" % address, "muted")
        self.win.start_launch(server=address)

    def _scan(self) -> None:
        if self._scanning:
            return
        self._scanning = True
        self.scan_btn.setEnabled(False)
        self.scan_btn.setText("扫描中…")
        self.lan_status.setText("正在听 224.0.2.60:4445 的广播…")
        self.lan_list.clear()
        self.lan_entries = []

        def worker() -> None:
            try:
                from minelight import servers
                found = servers.scan_lan(3.0)
            except Exception as exc:  # noqa: BLE001
                found = []
                self.win.log("局域网扫描失败：%s" % exc, "warn")
            self.sig_lan.emit(found)

        threading.Thread(target=worker, daemon=True).start()

    def _apply_lan(self, found) -> None:  # noqa: ANN001 - Qt 槽
        self._scanning = False
        self.scan_btn.setEnabled(True)
        self.scan_btn.setText("扫描局域网世界")
        self.lan_entries = list(found or [])
        for item in self.lan_entries:
            text = "%s    %s" % (item.get("name") or "世界", item.get("ip") or "")
            self.lan_list.addItem(QListWidgetItem(text))
        if self.lan_entries:
            self.lan_status.setText("扫到 %d 个世界，双击进入" % len(self.lan_entries))
            self.lan_status.setStyleSheet("color: %s;" % TH["accent"])
            self.win.log("联机：扫到 %d 个局域网世界" % len(self.lan_entries), "ok")
        else:
            self.lan_status.setText("没扫到。确认对方开了「对局域网开放」，"
                                    "且防火墙放行了 javaw.exe。")
            self.lan_status.setStyleSheet("color: %s;" % TH["muted"])


class AboutPage(QWidget):
    """关于：版本、几条约定、目录快捷键。"""

    def __init__(self, win: "MainWindow") -> None:
        super().__init__(win)
        self.win = win
        self._build()
        win.sig_update.connect(self._apply_update)

    def _label(self, text: str = "", size: int = 9, mono: bool = False,
               width: int = 800) -> QLabel:
        lab = QLabel(text)
        lab.setStyleSheet("color: %s;" % TH["sub"])
        lab.setFont(QFont("Consolas" if mono else FONT_FAMILY, size))
        lab.setWordWrap(True)
        # wordWrap 的 QLabel 默认 minimumSizeHint 只有一行高，父布局会把多行文字压掉，
        # 按实际可用宽度先量一遍，给个够用的最小高度。
        lab.setMinimumHeight(max(18, lab.heightForWidth(width)))
        return lab

    def _ghost(self, text: str, slot=None) -> QPushButton:
        btn = QPushButton(text)
        btn.setCursor(Qt.PointingHandCursor)
        btn.setMinimumHeight(32)
        btn.setMinimumWidth(112)
        btn.setStyleSheet(_ghost_style())
        if slot is not None:
            btn.clicked.connect(slot)
        return btn

    def _build(self) -> None:
        outer = QVBoxLayout(self)
        outer.setContentsMargins(28, 22, 28, 22)
        outer.setSpacing(14)

        head = QHBoxLayout()
        head.setSpacing(10)
        title = QLabel("关于")
        title.setStyleSheet("color: %s;" % TH["text"])
        title.setFont(QFont(FONT_FAMILY, 20, QFont.Bold))
        sub = QLabel("这一版是 Qt 界面，后端和 Tk 版共用")
        sub.setStyleSheet("color: %s;" % TH["sub"])
        sub.setFont(QFont(FONT_FAMILY, 10))
        head.addWidget(title)
        head.addWidget(sub, 0, Qt.AlignBottom)
        head.addStretch(1)
        outer.addLayout(head)

        scroll = QScrollArea(self)
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        scroll.setStyleSheet("QScrollArea{background: transparent;}")
        holder = QWidget()
        holder.setStyleSheet("background: transparent;")
        host = QVBoxLayout(holder)
        host.setContentsMargins(0, 0, 10, 0)
        host.setSpacing(14)
        scroll.setWidget(holder)
        outer.addWidget(scroll, 1)

        card = GlassPanel(self.win, radius=16)
        lay = QVBoxLayout(card)
        lay.setContentsMargins(22, 18, 22, 20)
        lay.setSpacing(9)
        name = QLabel("MineLight    v" + _version())
        name.setStyleSheet("color: %s;" % TH["text"])
        name.setFont(QFont(FONT_FAMILY, 16, QFont.Bold))
        lay.addWidget(name)

        self.upd_label = QLabel("")
        self.upd_label.setStyleSheet("color: %s;" % TH["muted"])
        self.upd_label.setFont(QFont(FONT_FAMILY, 9))
        self.upd_label.setWordWrap(True)
        lay.addWidget(self.upd_label)
        intro = QLabel("纯 Python 写的自研 Minecraft 启动器，界面照 PCL 的布局做；"
                       "功能和 PCL 共用同一个 .minecraft。")
        intro.setStyleSheet("color: %s;" % TH["sub"])
        intro.setFont(QFont(FONT_FAMILY, 9))
        intro.setWordWrap(True)
        intro.setMinimumHeight(max(18, intro.heightForWidth(800)))
        lay.addWidget(intro)

        self.path_label = self._label("· 游戏目录：%s" % (CFG.get("game_dir") or "还没设"),
                                      mono=False)
        lay.addWidget(self.path_label)
        for text in (
            "· 版本隔离：每个版本的 mods / 存档 / 日志都在 versions\\<版本 id> 里",
            "· PCL 建的实例标着「PCL」，这里只读取不删，删除请回 PCL",
            "· 下载源与代理在「设置」里改，整合包和模组走同一套",
        ):
            lay.addWidget(self._label(text))
        host.addWidget(card)

        card2 = GlassPanel(self.win, radius=16)
        lay2 = QVBoxLayout(card2)
        lay2.setContentsMargins(22, 18, 22, 20)
        lay2.setSpacing(9)
        cap = QLabel("这一版换了界面框架")
        cap.setStyleSheet("color: %s;" % TH["text"])
        cap.setFont(QFont(FONT_FAMILY, 11, QFont.DemiBold))
        lay2.addWidget(cap)
        for text in (
            "· 界面从 Tkinter 换成 PySide6（Qt 6）：面板是真磨砂玻璃 —— 先把整张壁纸"
            "模糊掉，再按面板位置裁一块盖上半透明薄膜，不是把面板刷成纯色假装透明。",
            "· 启动页、版本设置、下载、联机、设置、关于六页都已经在 Qt 里；启动、"
            "装版本、装模组、读 servers.dat 仍走 minelight 包，和 Tk 版 2.1.1 是同一套后端。",
            "· Tk 版 2.1.1（MineLight.exe）保留着，功能最全，哪一页不对劲可以随时回退。",
            "· 壁纸、浅色/深色、界面缩放在「设置」里改；壁纸越花，玻璃后面的颜色越丰富。",
        ):
            lay2.addWidget(self._label(text))
        host.addWidget(card2)

        row = QHBoxLayout()
        row.setSpacing(8)
        row.addWidget(self._ghost("打开游戏目录", self._open_game))
        row.addWidget(self._ghost("打开程序目录", self._open_app))
        row.addWidget(self._ghost("清空日志", self._clear_log))
        self.upd_btn = self._ghost("检查更新", self._check_update)
        row.addWidget(self.upd_btn)
        row.addStretch(1)
        self._refresh_update_hint()
        host.addLayout(row)
        host.addStretch(1)

    # ---------------------------------------------------------- 行为
    def _open_game(self) -> None:
        path = str(CFG.get("game_dir") or "")
        if not path:
            QMessageBox.information(self, "关于", "还没设游戏目录。")
            return
        try:
            os.makedirs(path, exist_ok=True)
            os.startfile(path)  # noqa: S606
        except OSError as exc:
            QMessageBox.warning(self, "打不开目录", "%s\n\n%s" % (path, exc))

    def _open_app(self) -> None:
        try:
            os.startfile(APP_DIR)  # noqa: S606
        except OSError as exc:
            QMessageBox.warning(self, "打不开目录", "%s\n\n%s" % (APP_DIR, exc))

    def _clear_log(self) -> None:
        self.win.logview.clear()
        self.win.log("日志已清空", "muted")

    # ------------------------------------------------------------ 检查更新
    def refresh_on_show(self) -> None:
        """切回这一页时对一下配置：在设置里刚填了更新源，这里别还说「还没设」。"""
        self._refresh_update_hint()

    def _refresh_update_hint(self) -> None:
        if self.win.update_url():
            self.upd_label.setText(
                "检查更新：启动 3.5 秒后静默查一次，24 小时内不重复；也可以点右边按钮手动查。")
        else:
            self.upd_label.setText(
                "检查更新：还没设更新源。「设置 → 更新」里填一个 latest.json 的地址就能用。")

    def _check_update(self) -> None:
        if not self.win.update_url():
            self.upd_label.setText("还没设更新源：「设置 → 更新」里填 latest.json 的地址")
            return
        # 已经有一次在跑就别再摁：那次的结果回来会自己恢复按钮
        if getattr(self.win, "_upd_busy", False):
            self.upd_label.setText("正在检查更新，稍等…")
            return
        self.upd_btn.setEnabled(False)
        self.upd_label.setText("正在检查更新…")
        self.win.check_update(manual=True)

    def _apply_update(self, payload: dict) -> None:
        self.upd_btn.setEnabled(True)
        if not payload.get("ok"):
            detail = "；".join(payload.get("errors") or []) or "未知错误"
            self.upd_label.setText("检查更新失败：%s" % detail)
            return
        info = payload.get("info")
        if newer_than(APP_VERSION, info["version"]):
            self.upd_label.setText("有新版本 %s（当前 %s），点「检查更新」看详情"
                                   % (info["version"], APP_VERSION))
        else:
            self.upd_label.setText("已是最新版本（%s）" % APP_VERSION)


class VersionsPage(QWidget):
    """版本设置：选中版本的目录、隔离与启动参数覆盖。"""

    def __init__(self, win: "MainWindow") -> None:
        super().__init__(win)
        self.win = win
        self.rows: list[dict] = []
        self.current: dict | None = None
        self._loading = False
        self._build()

    # ---------------------------------------------------------------- 小件
    def _label(self, text: str = "", muted: bool = True, mono: bool = False) -> QLabel:
        lab = QLabel(text)
        lab.setStyleSheet("color: %s;" % (TH["sub"] if muted else TH["text"]))
        lab.setFont(QFont("Consolas" if mono else FONT_FAMILY, 9))
        lab.setWordWrap(True)
        return lab

    def _field(self, value: str = "", placeholder: str = "") -> QLineEdit:
        edit = QLineEdit(value)
        if placeholder:
            edit.setPlaceholderText(placeholder)
        f = TH["field"]
        b = TH["field_border"]
        edit.setStyleSheet(
            "QLineEdit{background: rgba(%d,%d,%d,%.2f); border:1px solid rgba(%d,%d,%d,%.2f);"
            " border-radius:8px; padding:6px 9px; color:%s;}"
            % (f[0], f[1], f[2], f[3], b[0], b[1], b[2], b[3], TH["text"]))
        return edit

    def _spin(self, value: int, low: int, high: int, step: int) -> QSpinBox:
        box = QSpinBox()
        box.setRange(low, high)
        box.setSingleStep(step)
        box.setValue(int(value))
        box.setButtonSymbols(QSpinBox.NoButtons)
        f = TH["field"]
        b = TH["field_border"]
        box.setStyleSheet(
            "QSpinBox{background: rgba(%d,%d,%d,%.2f); border:1px solid rgba(%d,%d,%d,%.2f);"
            " border-radius:8px; padding:6px 9px; color:%s;}"
            % (f[0], f[1], f[2], f[3], b[0], b[1], b[2], b[3], TH["text"]))
        return box

    def _combo(self) -> QComboBox:
        box = QComboBox()
        box.setCursor(Qt.PointingHandCursor)
        box.setMinimumWidth(240)
        f = TH["field"]
        b = TH["field_border"]
        box.setStyleSheet(
            "QComboBox{background: rgba(%d,%d,%d,%.2f); border:1px solid rgba(%d,%d,%d,%.2f);"
            " border-radius:8px; padding:5px 10px; color:%s;}"
            "QComboBox QAbstractItemView{background: rgb(30,32,36); color:#e9edf2;"
            " selection-background-color: rgba(120,120,120,0.35); border:0;}"
            % (f[0], f[1], f[2], f[3], b[0], b[1], b[2], b[3], TH["text"]))
        return box

    def _ghost(self, text: str, slot=None, primary: bool = False) -> QPushButton:
        btn = QPushButton(text)
        btn.setCursor(Qt.PointingHandCursor)
        btn.setMinimumHeight(30)
        if primary:
            btn.setStyleSheet(self.win._accent_css(compact=True))
        else:
            g = TH["btn_ghost"]
            b = TH["field_border"]
            btn.setStyleSheet(
                "QPushButton{background: rgba(%d,%d,%d,%.2f);"
                " border:1px solid rgba(%d,%d,%d,%.2f); border-radius:8px;"
                " padding:5px 12px; color:%s;}"
                "QPushButton:hover{background: rgba(%d,%d,%d,%.2f);}"
                % (g[0], g[1], g[2], g[3], b[0], b[1], b[2], b[3], TH["text"],
                   g[0], g[1], g[2], min(1.0, g[3] + 0.14)))
        if slot is not None:
            btn.clicked.connect(slot)
        return btn

    def _check(self, text: str, checked: bool = False) -> QCheckBox:
        box = QCheckBox(text)
        box.setChecked(bool(checked))
        box.setCursor(Qt.PointingHandCursor)
        f = TH["field"]
        b = TH["field_border"]
        ac = QColor(TH["accent"]).name()
        box.setStyleSheet(
            "QCheckBox{color:%s;}"
            "QCheckBox::indicator{width:15px; height:15px; border-radius:4px;"
            " border:1px solid rgba(%d,%d,%d,%.2f); background: rgba(%d,%d,%d,%.2f);}"
            "QCheckBox::indicator:checked{background:%s; border-color:%s;}"
            % (TH["text"], b[0], b[1], b[2], b[3], f[0], f[1], f[2], f[3], ac, ac))
        return box

    def _card(self, title: str, host: QVBoxLayout) -> QVBoxLayout:
        card = GlassPanel(self.win, radius=16)
        lay = QVBoxLayout(card)
        lay.setContentsMargins(18, 14, 18, 16)
        lay.setSpacing(9)
        cap = QLabel(title)
        cap.setStyleSheet("color: %s;" % TH["text"])
        cap.setFont(QFont(FONT_FAMILY, 11, QFont.DemiBold))
        lay.addWidget(cap)
        host.addWidget(card)
        return lay

    # ---------------------------------------------------------------- 骨架
    def _build(self) -> None:
        outer = QVBoxLayout(self)
        outer.setContentsMargins(28, 22, 28, 22)
        outer.setSpacing(14)

        head = QHBoxLayout()
        head.setSpacing(10)
        title = QLabel("版本设置")
        title.setStyleSheet("color: %s;" % TH["text"])
        title.setFont(QFont(FONT_FAMILY, 20, QFont.Bold))
        sub = QLabel("选一个版本，调它的隔离与启动参数")
        sub.setStyleSheet("color: %s;" % TH["sub"])
        sub.setFont(QFont(FONT_FAMILY, 10))
        self.picker = self._combo()
        self.picker.currentIndexChanged.connect(self._on_pick)
        head.addWidget(title)
        head.addWidget(sub, 0, Qt.AlignBottom)
        head.addStretch(1)
        head.addWidget(self.picker)
        head.addWidget(self._ghost("返回启动页", lambda: self.win.switch_page("launch")))
        outer.addLayout(head)

        scroll = QScrollArea(self)
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        scroll.setStyleSheet("QScrollArea{background: transparent;}")
        holder = QWidget()
        holder.setStyleSheet("background: transparent;")
        host = QVBoxLayout(holder)
        host.setContentsMargins(0, 0, 10, 0)
        host.setSpacing(14)
        scroll.setWidget(holder)
        outer.addWidget(scroll, 1)

        # 版本信息
        lay = self._card("当前版本", host)
        self.name_label = QLabel("未选择版本")
        self.name_label.setStyleSheet("color: %s;" % TH["text"])
        self.name_label.setFont(QFont(FONT_FAMILY, 16, QFont.DemiBold))
        self.name_label.setWordWrap(True)
        lay.addWidget(self.name_label)
        self.meta_label = self._label("")
        lay.addWidget(self.meta_label)
        self.path_label = self._label("", mono=True)
        lay.addWidget(self.path_label)
        self.play_label = self._label("")
        lay.addWidget(self.play_label)

        # 目录
        lay = self._card("版本目录", host)
        row = QHBoxLayout()
        row.setSpacing(8)
        for text, sub_folder in (("版本目录", ""), ("mods", "mods"), ("存档", "saves"),
                                 ("资源包", "resourcepacks"), ("日志", "logs")):
            row.addWidget(self._ghost(text,
                                      lambda name=sub_folder: self._open_folder(name)))
        row.addStretch(1)
        lay.addLayout(row)
        self.counts_label = self._label("")
        lay.addWidget(self.counts_label)
        self.iso_label = self._label("")
        lay.addWidget(self.iso_label)
        iso_row = QHBoxLayout()
        self.iso_check = self._check("开启版本隔离（mods / 存档 / 日志放在这个版本自己的目录）")
        self.iso_check.clicked.connect(self._toggle_iso)
        iso_row.addWidget(self.iso_check)
        iso_row.addStretch(1)
        lay.addLayout(iso_row)

        # 启动参数覆盖
        lay = self._card("启动参数覆盖（0 或留空 = 跟随全局设置）", host)
        grid = QGridLayout()
        grid.setHorizontalSpacing(12)
        grid.setVerticalSpacing(9)

        self.mem_spin = self._spin(0, 0, 131072, 256)
        self.mem_spin.setFixedWidth(112)
        self.w_spin = self._spin(0, 0, 16384, 10)
        self.w_spin.setFixedWidth(92)
        self.h_spin = self._spin(0, 0, 16384, 10)
        self.h_spin.setFixedWidth(92)
        self.java_edit = self._field("", "留空 = 自动选 Java")
        self.jvm_edit = self._field("", "例：-XX:+UseG1GC -XX:MaxGCPauseMillis=50")
        self.game_edit = self._field("", "例：--fullscreen")
        self.note_edit = self._field("", "给自己留一句备注")

        grid.addWidget(self._label("内存 (MB)"), 0, 0)
        grid.addWidget(self.mem_spin, 0, 1)
        grid.addWidget(self._label("窗口宽 × 高"), 0, 2)
        size_row = QHBoxLayout()
        size_row.setSpacing(6)
        size_row.addWidget(self.w_spin)
        size_row.addWidget(self._label("×"))
        size_row.addWidget(self.h_spin)
        size_row.addStretch(1)
        grid.addLayout(size_row, 0, 3)

        grid.addWidget(self._label("Java"), 1, 0)
        java_row = QHBoxLayout()
        java_row.setSpacing(8)
        java_row.addWidget(self.java_edit, 1)
        java_row.addWidget(self._ghost("浏览…", self._pick_java))
        grid.addLayout(java_row, 1, 1, 1, 3)

        grid.addWidget(self._label("JVM 参数"), 2, 0)
        grid.addWidget(self.jvm_edit, 2, 1, 1, 3)
        grid.addWidget(self._label("游戏参数"), 3, 0)
        grid.addWidget(self.game_edit, 3, 1, 1, 3)
        grid.addWidget(self._label("备注"), 4, 0)
        grid.addWidget(self.note_edit, 4, 1, 1, 3)
        grid.setColumnStretch(1, 1)
        grid.setColumnStretch(3, 1)
        lay.addLayout(grid)

        acts = QHBoxLayout()
        acts.setSpacing(8)
        save_btn = self._ghost("保存这个版本", self._save, primary=True)
        save_btn.setMinimumWidth(112)
        acts.addWidget(save_btn)
        acts.addWidget(self._ghost("恢复全局设置", self._reset))
        acts.addStretch(1)
        lay.addLayout(acts)

    # ---------------------------------------------------------------- 数据
    def _vid(self) -> str:
        row = self.current or {}
        return str(row.get("launch") or row.get("name") or "")

    def _bucket(self) -> dict:
        bucket = CFG.get("version_settings")
        if not isinstance(bucket, dict):
            bucket = {}
            CFG["version_settings"] = bucket
        return bucket

    def _entry(self, vid: str) -> dict:
        entry = self._bucket().get(vid)
        if not isinstance(entry, dict):
            entry = {}
        return entry

    def _isolation(self, row: dict) -> bool:
        """跟启动时算目录的规则保持一致：_active_game_dir 是唯一真源。

        以前这里末尾是 `return True`（一律显示「隔离已开启」），但启动实际按
        目录 / 标记判断，隔离没开时用的是共享根目录——界面说一套、启动做一套。
        """
        if str(row.get("key") or "").startswith("@"):
            return True
        base = str(CFG.get("game_dir") or "")
        active = self._active_dir(row)
        if not base or not active:
            return True
        return os.path.abspath(active) != os.path.abspath(base)

    def _active_dir(self, row: dict) -> str:
        return _active_game_dir(row)

    def _count(self, base: str, folder: str) -> str:
        path = os.path.join(base, folder)
        if not os.path.isdir(path):
            return "0"
        try:
            items = [n for n in os.listdir(path) if not n.startswith(".")]
        except OSError:
            return "?"
        files = 0
        for name in items:
            if os.path.isfile(os.path.join(path, name)):
                files += 1
        return str(files)

    def _log(self, text: str, level: str = "muted") -> None:
        for name in ("append_log", "log"):
            func = getattr(self.win, name, None)
            if callable(func):
                try:
                    func(text, level)
                except TypeError:
                    func(text)
                return

    # ---------------------------------------------------------------- 刷新
    def refresh_on_show(self) -> None:
        self.refresh()

    def refresh(self) -> None:
        self.rows = list(getattr(self.win, "_all_rows", []) or [])
        keep = self._vid()
        self._loading = True
        self.picker.clear()
        for row in self.rows:
            label = row.get("name") or row.get("key") or ""
            if row.get("kind"):
                label = "%s  (%s)" % (label, row["kind"])
            self.picker.addItem(label)
        self._loading = False
        if not self.rows:
            self.current = None
            self.name_label.setText("还没有安装任何版本")
            self.meta_label.setText("")
            self.path_label.setText("")
            self.play_label.setText("")
            self.counts_label.setText("")
            self.iso_label.setText("")
            self.iso_check.setEnabled(False)
            return
        index = 0
        for i, row in enumerate(self.rows):
            if self._vid_of(row) == keep:
                index = i
                break
        self.picker.setCurrentIndex(index)
        self._on_pick(index)

    @staticmethod
    def _vid_of(row: dict) -> str:
        return str(row.get("launch") or row.get("name") or "")

    def _on_pick(self, index: int) -> None:
        if index < 0 or index >= len(self.rows):
            return
        row = self.rows[index]
        self.current = row
        self._loading = True
        vid = self._vid()
        entry = self._entry(vid)

        self.name_label.setText(str(row.get("name") or vid))
        bits = []
        if row.get("kind"):
            bits.append(str(row["kind"]))
        if row.get("mc"):
            bits.append(str(row["mc"]))
        if row.get("pcl"):
            bits.append("PCL 版本")
        if str(row.get("key") or "").startswith("@"):
            bits.append("整合包实例")
        self.meta_label.setText(" · ".join(bits))

        active = self._active_dir(row)
        self.path_label.setText("游戏目录  %s" % active)
        self.play_label.setText(self._play_text(vid))

        self.mem_spin.setValue(int(entry.get("memory_mb") or 0))
        self.w_spin.setValue(int(entry.get("width") or 0))
        self.h_spin.setValue(int(entry.get("height") or 0))
        self.java_edit.setText(str(entry.get("java_path") or ""))
        self.jvm_edit.setText(str(entry.get("extra_jvm") or ""))
        self.game_edit.setText(str(entry.get("extra_game") or ""))
        self.note_edit.setText(str(entry.get("note") or ""))

        packed = str(row.get("key") or "").startswith("@")
        iso = self._isolation(row)
        self.iso_check.setEnabled(not packed)
        self.iso_check.setChecked(iso)
        self.iso_label.setText(self._iso_text(row, iso))

        self.counts_label.setText(
            "mods %s 个 · 存档 %s 个 · 资源包 %s 个 · 日志 %s 个"
            % (self._count(active, "mods"), self._count(active, "saves"),
               self._count(active, "resourcepacks"), self._count(active, "logs")))
        if not os.path.isdir(active):
            self.path_label.setText("游戏目录  %s  （还没生成，第一次启动会建）" % active)
        self._loading = False

    def _iso_text(self, row: dict, iso: bool) -> str:
        vid = str(row.get("launch") or "")
        if str(row.get("key") or "").startswith("@"):
            return "整合包实例天生隔离，mods / 存档 / 日志都在实例目录里，不能关。"
        if iso:
            return "隔离已开启：这个版本用 versions\\%s\\ 里的 mods、存档、日志。" % vid
        return "隔离已关闭：这个版本和共享 .minecraft 共用 mods、存档、日志。"

    def _play_text(self, vid: str) -> str:
        stats = CFG.get("play_stats")
        entry = stats.get(vid) if isinstance(stats, dict) else None
        if not isinstance(entry, dict):
            return "还没启动过这个版本"
        last = float(entry.get("last") or 0)
        total = float(entry.get("total") or entry.get("seconds") or 0)
        bits = []
        if last:
            days = int((time.time() - last) / 86400)
            bits.append("今天启动过" if days <= 0 else "%d 天前启动" % days)
        if total:
            bits.append("累计 %d 分钟" % int(total / 60))
        return " · ".join(bits) or "还没启动过这个版本"

    # ---------------------------------------------------------------- 动作
    def _open_folder(self, folder: str) -> None:
        row = self.current
        if not row:
            self._log("还没有选版本。", "muted")
            return
        base = self._active_dir(row)
        path = os.path.join(base, folder) if folder else base
        try:
            if not os.path.isdir(path):
                os.makedirs(path, exist_ok=True)
            os.startfile(path)  # noqa: S606
        except OSError as exc:
            self._log("打不开目录：%s（%s）" % (path, exc), "err")

    def _toggle_iso(self) -> None:
        row = self.current
        if not row or self._loading:
            return
        vid = self._vid()
        if str(row.get("key") or "").startswith("@"):
            return
        enabled = bool(self.iso_check.isChecked())
        entry = self._bucket().get(vid)
        if not isinstance(entry, dict):
            entry = {}
            self._bucket()[vid] = entry
        entry["isolated"] = enabled
        if self.win.save_config():
            self._log("版本隔离已%s：%s" % ("开启" if enabled else "关闭", vid),
                      "ok" if enabled else "muted")
        self.iso_check.setChecked(enabled)
        self.iso_label.setText(self._iso_text(row, enabled))

    def _pick_java(self) -> None:
        start = self.java_edit.text().strip() or str(CFG.get("game_dir") or "")
        path, _ = QFileDialog.getOpenFileName(self, "选择 java.exe", start,
                                              "Java 运行时 (java.exe javaw.exe);;所有文件 (*)")
        if path:
            self.java_edit.setText(path)

    def _save(self) -> None:
        row = self.current
        if not row:
            QMessageBox.information(self, "版本设置", "先选一个版本。")
            return
        vid = self._vid()
        values: dict = {}
        mem = int(self.mem_spin.value())
        if mem:
            if mem < 512 or mem > 131072:
                QMessageBox.warning(self, "内存不合适", "内存要在 512 到 131072 MB 之间。")
                return
            values["memory_mb"] = mem
        java = self.java_edit.text().strip()
        if java:
            if not os.path.isfile(java):
                QMessageBox.warning(self, "Java 路径不对", "这个路径下没有文件：\n%s" % java)
                return
            values["java_path"] = java
        for key, box, label in (("width", self.w_spin, "宽度"),
                                ("height", self.h_spin, "高度")):
            number = int(box.value())
            if number:
                if number < 0 or number > 16384:
                    QMessageBox.warning(self, "窗口尺寸不合适",
                                        "%s 要在 0 到 16384 之间。" % label)
                    return
                values[key] = number
        for key, widget in (("extra_jvm", self.jvm_edit),
                            ("extra_game", self.game_edit),
                            ("note", self.note_edit)):
            text = widget.text().strip()
            if text:
                values[key] = text

        entry = self._bucket().get(vid)
        if not isinstance(entry, dict):
            entry = {}
        for key in ("memory_mb", "java_path", "width", "height",
                    "extra_jvm", "extra_game", "note"):
            entry.pop(key, None)
        entry.update(values)
        self._bucket()[vid] = entry
        if not self.win.save_config():
            QMessageBox.warning(self, "保存失败", "写不进 config.json，看日志。")
            return
        pieces = []
        if "memory_mb" in values:
            pieces.append("内存 %dMB" % values["memory_mb"])
        if "java_path" in values:
            pieces.append("Java 路径")
        if "width" in values and "height" in values:
            pieces.append("窗口 %d×%d" % (values["width"], values["height"]))
        if "extra_jvm" in values or "extra_game" in values:
            pieces.append("附加参数")
        if "note" in values:
            pieces.append("备注")
        if pieces:
            self._log("%s 的启动参数已保存：%s" % (row.get("name") or vid,
                                                  "、".join(pieces)), "ok")
        else:
            self._log("%s 已恢复成跟随全局设置" % (row.get("name") or vid), "muted")

    def _reset(self) -> None:
        row = self.current
        if not row:
            return
        vid = self._vid()
        entry = self._bucket().get(vid)
        if isinstance(entry, dict):
            for key in ("memory_mb", "java_path", "width", "height",
                        "extra_jvm", "extra_game", "note"):
                entry.pop(key, None)
        self.win.save_config()
        self._log("%s 的启动参数已恢复全局设置" % (row.get("name") or vid), "muted")
        self._on_pick(self.picker.currentIndex())





class SettingsPage(QWidget):
    """设置页：游戏 / 下载 / 外观（壁纸热切换）/ 启动器行为 / 主页公告。

    所有改动即时写回 config.json；主题和壁纸会立刻重建界面，缩放要重开才生效。
    """

    sig_speed = Signal(dict)

    SOURCES = [("auto", "自动（推荐）"), ("official", "官方源"), ("mirror", "镜像源")]
    SCALES = [(1.0, "100%"), (1.1, "110%"), (1.25, "125%"), (1.5, "150%")]

    def __init__(self, win: "MainWindow") -> None:
        super().__init__()
        self.win = win
        self._loading = True
        self._testing = False
        self.setStyleSheet("background: transparent;")
        self.sig_speed.connect(self._show_speed)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 2, 0, 0)
        outer.setSpacing(12)
        outer.addLayout(self._head())

        host, host_lay = win._scroll_area()
        outer.addWidget(host, 1)
        # 两列布局：左边游戏/下载，右边外观/行为/公告，一屏能看全
        holder = QWidget()
        holder.setStyleSheet("background: transparent;")
        columns = QHBoxLayout(holder)
        columns.setContentsMargins(0, 0, 0, 0)
        columns.setSpacing(14)
        left = QVBoxLayout()
        left.setSpacing(12)
        right = QVBoxLayout()
        right.setSpacing(12)
        columns.addLayout(left, 1)
        columns.addLayout(right, 1)
        left.addStretch(1)
        right.addStretch(1)
        host_lay.insertWidget(max(0, host_lay.count() - 1), holder)

        self._build_game(left)
        self._build_net(left)
        self._build_update(left)
        self._build_look(right)
        self._build_behavior(right)
        self._build_announce(right)
        self._loading = False

    # ---------------------------------------------------------------- 骨架
    def _head(self) -> QHBoxLayout:
        row = QHBoxLayout()
        row.setSpacing(10)
        title = QLabel("设置")
        title.setStyleSheet("color: %s;" % TH["text"])
        title.setFont(QFont(FONT_FAMILY, 20, QFont.Bold))
        sub = QLabel("改完即时保存；标了「重开生效」的要重启启动器")
        sub.setStyleSheet("color: %s;" % TH["sub"])
        sub.setFont(QFont(FONT_FAMILY, 10))
        save = QPushButton("保存全部")
        save.setFixedSize(96, 34)
        save.setCursor(Qt.PointingHandCursor)
        save.setStyleSheet(self.win._accent_css(compact=True))
        save.clicked.connect(self._save_all)
        row.addWidget(title)
        row.addWidget(sub, 0, Qt.AlignBottom)
        row.addStretch(1)
        row.addWidget(save)
        return row

    def _section(self, host_lay, title: str):
        card = GlassPanel(self.win, radius=16)
        # 设置页卡片按内容高度排：窗口高、界面缩放 125% 时内容放不下，
        # 默认策略会把卡片压扁、文字画出卡片背景压在下一张卡上（踩过），
        # 改成垂直 Fixed 让滚动区自己出滚动条。
        card.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)
        lay = QVBoxLayout(card)
        lay.setContentsMargins(18, 14, 18, 16)
        lay.setSpacing(10)
        cap = QLabel(title)
        cap.setStyleSheet("color: %s;" % TH["text"])
        cap.setFont(QFont(FONT_FAMILY, 11, QFont.DemiBold))
        lay.addWidget(cap)
        grid = QGridLayout()
        grid.setHorizontalSpacing(18)
        grid.setVerticalSpacing(6)
        lay.addLayout(grid)
        host_lay.insertWidget(max(0, host_lay.count() - 1), card)
        return card, grid

    def _label(self, text: str, muted: bool = True) -> QLabel:
        label = QLabel(text)
        label.setStyleSheet("color: %s;" % (TH["sub"] if muted else TH["text"]))
        label.setFont(QFont(FONT_FAMILY, 9))
        return label

    def _field(self, value: str = "", placeholder: str = "") -> QLineEdit:
        edit = QLineEdit(value)
        if placeholder:
            edit.setPlaceholderText(placeholder)
        f = TH["field"]
        b = TH["field_border"]
        edit.setStyleSheet(
            "QLineEdit{background: rgba(%d,%d,%d,%.2f); border:1px solid rgba(%d,%d,%d,%.2f);"
            " border-radius:8px; padding:6px 9px; color:%s;}"
            % (f[0], f[1], f[2], f[3], b[0], b[1], b[2], b[3], TH["text"]))
        return edit

    def _spin(self, value, low: int, high: int, step: int, suffix: str = "") -> QSpinBox:
        box = QSpinBox()
        box.setRange(low, high)
        box.setSingleStep(step)
        box.setValue(int(value))
        box.setButtonSymbols(QSpinBox.NoButtons)
        if suffix:
            box.setSuffix(suffix)
        f = TH["field"]
        b = TH["field_border"]
        box.setStyleSheet(
            "QSpinBox{background: rgba(%d,%d,%d,%.2f); border:1px solid rgba(%d,%d,%d,%.2f);"
            " border-radius:8px; padding:6px 9px; color:%s;}" % (
                f[0], f[1], f[2], f[3], b[0], b[1], b[2], b[3], TH["text"]))
        return box

    def _combo(self, items: list[str], current: str) -> QComboBox:
        box = QComboBox()
        box.addItems(items or [current])
        if current in items:
            box.setCurrentIndex(items.index(current))
        box.setCursor(Qt.PointingHandCursor)
        f = TH["field"]
        b = TH["field_border"]
        box.setStyleSheet(
            "QComboBox{background: rgba(%d,%d,%d,%.2f); border:1px solid rgba(%d,%d,%d,%.2f);"
            " border-radius:8px; padding:5px 10px; color:%s;}"
            "QComboBox::drop-down{border:none; width:18px;}"
            "QComboBox QAbstractItemView{background: %s; color:%s;"
            " border:1px solid rgba(%d,%d,%d,%.2f); selection-background-color:%s;"
            " outline:none;}" % (
                f[0], f[1], f[2], f[3], b[0], b[1], b[2], b[3], TH["text"],
                "#f2f4f7" if TH is THEMES["light"] else "#20242a", TH["text"],
                b[0], b[1], b[2], b[3], TH["accent"]))
        return box

    def _check(self, text: str, checked: bool) -> QCheckBox:
        box = QCheckBox(text)
        box.setChecked(bool(checked))
        box.setCursor(Qt.PointingHandCursor)
        f = TH["field_border"]
        box.setStyleSheet(
            "QCheckBox{color:%s; spacing:8px; font-size:9pt;}"
            "QCheckBox::indicator{width:15px; height:15px; border-radius:4px;"
            " border:1px solid rgba(%d,%d,%d,%.2f); background: rgba(255,255,255,0.10);}"
            "QCheckBox::indicator:checked{background:%s; border-color:%s;}"
            % (TH["text"], f[0], f[1], f[2], f[3], TH["accent"], TH["accent"]))
        return box

    def _btn(self, text: str) -> QPushButton:
        btn = QPushButton(text)
        btn.setCursor(Qt.PointingHandCursor)
        btn.setFixedHeight(32)
        btn.setStyleSheet(self.win._ghost_btn_css())
        return btn

    def _slider(self, value: int, low: int, high: int) -> QSlider:
        bar = QSlider(Qt.Horizontal)
        bar.setRange(low, high)
        bar.setValue(int(value))
        bar.setFixedWidth(150)
        bar.setCursor(Qt.PointingHandCursor)
        trail = TH["field_border"]
        bar.setStyleSheet(
            "QSlider{background: transparent;}"
            "QSlider::groove:horizontal{height:5px; background: rgba(%d,%d,%d,0.20);"
            " border-radius:3px;}"
            "QSlider::sub-page:horizontal{background:%s; border-radius:3px;}"
            "QSlider::handle:horizontal{width:13px; height:13px; margin:-5px 0;"
            " border-radius:7px; background:%s; border:1px solid rgba(%d,%d,%d,0.45);}"
            % (trail[0], trail[1], trail[2], TH["accent"], TH["text"], trail[0],
               trail[1], trail[2]))
        return bar

    # ---------------------------------------------------------------- 保存
    def _save(self, key: str, value) -> None:
        if self._loading:
            return
        if CFG.get(key) == value:
            return
        CFG[key] = value
        self.win.save_config()

    def _save_all(self) -> None:
        self._save("memory_mb", int(self.memory.value()))
        self._save("java_path", self.java.text().strip())
        self._save("width", int(self.width_box.value()))
        self._save("height", int(self.height_box.value()))
        self._save("proxy", self.proxy.text().strip())
        self._save("window_title", self.title_edit.text().strip()[:60])
        self._save("close_log_on_launch", self.chk_collapse.isChecked())
        CFG.setdefault("launcher", {})
        CFG["launcher"]["sound"] = self.chk_sound.isChecked()
        CFG["launcher"]["confirm_close"] = self.chk_confirm.isChecked()
        self._save_announce()
        self.win.save_config()
        self.win.log("设置已保存", "ok")

    # ---------------------------------------------------------------- 游戏
    def _build_game(self, host) -> None:
        card, grid = self._section(host, "游戏设置")
        self.memory = self._spin(CFG.get("memory_mb") or 4096, 512, 65536, 512, " MB")
        self.memory.setFixedWidth(120)
        self.memory.valueChanged.connect(
            lambda value: self._save("memory_mb", int(value)))
        grid.addWidget(self._label("内存上限"), 0, 0)
        grid.addWidget(self.memory, 1, 0)

        self.java = self._field(str(CFG.get("java_path") or ""),
                                "留空 = 用 .minecraft\\runtime 里的")
        self.java.editingFinished.connect(
            lambda: self._save("java_path", self.java.text().strip()))
        browse = self._btn("浏览")
        browse.clicked.connect(self._pick_java)
        java_row = QHBoxLayout()
        java_row.setSpacing(8)
        java_row.addWidget(self.java, 1)
        java_row.addWidget(browse)
        grid.addWidget(self._label("Java 路径"), 0, 1)
        grid.addLayout(java_row, 1, 1)
        grid.setColumnStretch(1, 1)

        self.width_box = self._spin(CFG.get("width") or 0, 0, 7680, 128)
        self.height_box = self._spin(CFG.get("height") or 0, 0, 4320, 128)
        self.width_box.setFixedWidth(96)
        self.height_box.setFixedWidth(96)
        self.width_box.valueChanged.connect(
            lambda value: self._save("width", int(value)))
        self.height_box.valueChanged.connect(
            lambda value: self._save("height", int(value)))
        size_row = QHBoxLayout()
        size_row.setSpacing(6)
        size_row.addWidget(self.width_box)
        size_row.addWidget(self._label("×"))
        size_row.addWidget(self.height_box)
        size_row.addWidget(self._label("0 = 用启动器的默认窗口尺寸"))
        size_row.addStretch(1)
        grid.addWidget(self._label("游戏窗口（宽 × 高）"), 2, 0, 1, 2)
        grid.addLayout(size_row, 3, 0, 1, 2)

        self.lang_box = self._combo([label for label, _code in GAME_LANGS],
                                    _lang_label(str(CFG.get("game_language") or GAME_LANG_DEFAULT)))
        self.lang_box.setFixedWidth(150)
        self.lang_box.currentTextChanged.connect(
            lambda label: self._save("game_language", _lang_code(label)))
        grid.addWidget(self._label("游戏语言"), 4, 0)
        grid.addWidget(self.lang_box, 5, 0)
        lang_tip = self._label("启动时按这里选的语言进游戏（PCL 同款 --language）；"
                               "1.8~1.10 老版本不认这个参数，会自动跳过。")
        lang_tip.setWordWrap(True)
        grid.addWidget(lang_tip, 5, 1)

        gd = self._label("游戏目录：" + str(CFG.get("game_dir") or ""))
        gd.setWordWrap(True)
        grid.addWidget(gd, 6, 0, 1, 2)

    def _pick_java(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self.win, "选择 java.exe", "", "java.exe (java.exe);;所有文件 (*.*)")
        if path:
            self.java.setText(path)
            self._save("java_path", path)

    # ---------------------------------------------------------------- 下载
    def _build_net(self, host) -> None:
        card, grid = self._section(host, "下载设置")
        values = [label for _key, label in self.SOURCES]
        current = dict(self.SOURCES).get(str(CFG.get("source") or "auto"),
                                         self.SOURCES[0][1])
        self.source_combo = self._combo(values, current)
        self.source_combo.setFixedWidth(180)
        self.source_combo.currentIndexChanged.connect(self._on_source)
        grid.addWidget(self._label("下载源"), 0, 0)
        grid.addWidget(self.source_combo, 1, 0)

        self.proxy = self._field(str(CFG.get("proxy") or ""), "http://127.0.0.1:7890")
        self.proxy.editingFinished.connect(self._on_proxy)
        grid.addWidget(self._label("代理（留空 = 系统代理）"), 0, 1)
        grid.addWidget(self.proxy, 1, 1)
        grid.setColumnStretch(1, 1)

        self.speed_btn = self._btn("测一下速")
        self.speed_btn.setFixedWidth(96)
        self.speed_btn.clicked.connect(self._speed_test)
        self.speed_label = self._label("点一下看官方源和镜像源各自多快", muted=True)
        self.speed_label.setWordWrap(True)
        self.speed_label.setMinimumHeight(18)
        grid.addWidget(self.speed_btn, 2, 0)
        grid.addWidget(self.speed_label, 2, 1)

    def _on_proxy(self) -> None:
        address = self.proxy.text().strip()
        self._save("proxy", address)
        try:
            from minelight import net
            net.set_proxy(address)
        except Exception:  # noqa: BLE001 - 代理设不上不该拦住保存
            pass
        self.win.log("代理已保存：%s" % (address or "系统默认"), "muted")

    def _speed_test(self) -> None:
        if getattr(self, "_testing", False):
            return
        self._testing = True
        self.speed_btn.setEnabled(False)
        self.speed_label.setText("正在测速（两个源各拉 1.5MB 比速度，最多十几秒）…")
        self.win.log("开始测下载源速度", "muted")

        def task() -> None:
            from minelight import net
            try:
                results = net.benchmark_sources()
            except Exception as error:  # noqa: BLE001 - 测速失败不该炸界面
                results = {"error": str(error)}
            self.sig_speed.emit(results)

        threading.Thread(target=task, name="speed-test", daemon=True).start()

    def _show_speed(self, results) -> None:
        self._testing = False
        self.speed_btn.setEnabled(True)
        if "error" in (results or {}):
            self.speed_label.setText("测速失败：%s" % results["error"])
            return
        parts = []
        for name, label in (("official", "官方"), ("mirror", "镜像")):
            item = (results or {}).get(name) or {}
            if item.get("ok"):
                parts.append("%s %.2f MB/s" % (label, float(item.get("speed") or 0)))
            else:
                parts.append("%s 连不上" % label)
        text = " · ".join(parts)
        self.speed_label.setText(text)
        self.win.log("下载源测速：%s" % text, "muted")

    def _on_source(self, index: int) -> None:
        if self._loading or index < 0:
            return
        self._save("source", self.SOURCES[index][0])
        self.win.log("下载源已切换：%s" % self.SOURCES[index][1], "muted")

    # ---------------------------------------------------------------- 更新
    def _build_update(self, host) -> None:
        card, grid = self._section(host, "更新")
        data = self.win.update_cfg()
        self.chk_update = self._check("启动时自动检查更新",
                                      bool(data.get("enabled", True)))
        self.chk_update.toggled.connect(self._on_update_enabled)
        grid.addWidget(self.chk_update, 0, 0, 1, 2)

        self.upd_url = self._field(str(data.get("url") or ""),
                                   "https://…/latest.json（留空 = 不检查）")
        self.upd_url.editingFinished.connect(self._on_update_url)
        grid.addWidget(self._label("更新源（latest.json 地址）"), 1, 0, 1, 2)
        grid.addWidget(self.upd_url, 2, 0, 1, 2)

        self.upd_now = self._btn("立即检查")
        self.upd_now.setFixedWidth(96)
        self.upd_now.clicked.connect(self._check_now)
        self.upd_hint = self._label("只检查版本，不自动下载、不动文件")
        self.upd_hint.setWordWrap(True)
        grid.addWidget(self.upd_now, 3, 0)
        grid.addWidget(self.upd_hint, 3, 1)
        grid.setColumnStretch(1, 1)
        self.win.sig_update.connect(self._on_upd_result)

    def _check_now(self) -> None:
        """设置页的「立即检查」：给个正在跑的反馈，结果也写在这行提示里。"""
        if not self.win.update_url():
            self.upd_hint.setText("还没设更新源：先在上面填 latest.json 的地址")
            return
        if getattr(self.win, "_upd_busy", False):
            self.upd_hint.setText("正在检查更新，稍等…")
            return
        self.upd_now.setEnabled(False)
        self.upd_hint.setText("正在检查更新…")
        self.win.check_update(manual=True)

    def _on_upd_result(self, payload: dict) -> None:
        self.upd_now.setEnabled(True)
        if not payload.get("ok"):
            detail = "；".join(payload.get("errors") or []) or "未知错误"
            self.upd_hint.setText("检查失败：%s" % detail)
            return
        info = payload.get("info")
        if newer_than(APP_VERSION, info["version"]):
            self.upd_hint.setText("有新版本 %s（当前 %s），关掉再开就会提示下载"
                                  % (info["version"], APP_VERSION))
        else:
            self.upd_hint.setText("已是最新版本（%s）" % APP_VERSION)

    def _on_update_enabled(self, value: bool) -> None:
        cfg = self.win.update_cfg()
        cfg["enabled"] = bool(value)
        self.win.save_config()
        self.win.log("启动时自动检查更新：%s" % ("开" if value else "关"), "muted")

    def _on_update_url(self) -> None:
        text = self.upd_url.text().strip()
        if text and not text.lower().startswith(("http://", "https://")):
            self.upd_hint.setText("地址要以 http:// 或 https:// 开头")
            return
        cfg = self.win.update_cfg()
        cfg["url"] = text
        cfg["last_check"] = 0     # 换了源，下次启动立刻查，别等 24 小时
        cfg["skip"] = ""
        self.win.save_config()
        self.upd_hint.setText("已保存" if text else "留空 = 不检查更新")
        self.win.log("更新源已保存：%s" % (text or "（空）"), "muted")

    # ---------------------------------------------------------------- 外观
    def _build_look(self, host) -> None:
        card, grid = self._section(host, "外观")

        theme_now = "深色（夜间）" if str(CFG.get("theme") or "").lower() == "dark" \
            else "浅色（PCL 默认）"
        self.theme_combo = self._combo(["浅色（PCL 默认）", "深色（夜间）"], theme_now)
        self.theme_combo.setFixedWidth(180)
        self.theme_combo.currentIndexChanged.connect(self._on_theme)
        grid.addWidget(self._label("主题"), 0, 0)
        grid.addWidget(self.theme_combo, 1, 0)

        scale_label = next((label for val, label in self.SCALES
                            if abs(val - float(CFG.get("ui_scale") or 1.0)) < 0.001),
                           self.SCALES[1][1])
        self.scale_combo = self._combo([label for _val, label in self.SCALES],
                                       scale_label)
        self.scale_combo.setFixedWidth(110)
        self.scale_combo.currentIndexChanged.connect(self._on_scale)
        scale_row = QHBoxLayout()
        scale_row.setSpacing(8)
        scale_row.addWidget(self.scale_combo)
        scale_row.addWidget(self._label("重开生效"))
        scale_row.addStretch(1)
        grid.addWidget(self._label("界面缩放"), 0, 1)
        grid.addLayout(scale_row, 1, 1)
        grid.setColumnStretch(1, 1)

        # 自定义背景图
        wall = _wall_conf()
        self.wall_state = QLabel(self._wall_text())
        self.wall_state.setStyleSheet("color: %s;" % TH["sub"])
        self.wall_state.setFont(QFont(FONT_FAMILY, 9))
        pick = self._btn("选择图片")
        pick.clicked.connect(self._pick_wallpaper)
        clear = self._btn("清除")
        clear.clicked.connect(self._clear_wallpaper)
        wall_row = QHBoxLayout()
        wall_row.setSpacing(8)
        wall_row.addWidget(self.wall_state, 1)
        wall_row.addWidget(pick)
        wall_row.addWidget(clear)
        grid.addWidget(self._label("自定义背景图"), 2, 0, 1, 2)
        grid.addLayout(wall_row, 3, 0, 1, 2)

        self.dim_slider = self._slider(int(wall.get("dim") or 0), 0, 85)
        self.dim_value = self._label("")
        self.dim_slider.valueChanged.connect(self._on_wall_tuning)
        dim_row = QHBoxLayout()
        dim_row.setSpacing(8)
        dim_row.addWidget(self._label("压暗"))
        dim_row.addWidget(self.dim_slider)
        dim_row.addWidget(self.dim_value)
        dim_row.addStretch(1)

        self.blur_slider = self._slider(int(wall.get("blur") or 0), 0, 24)
        self.blur_value = self._label("")
        self.blur_slider.valueChanged.connect(self._on_wall_tuning)
        blur_row = QHBoxLayout()
        blur_row.setSpacing(8)
        blur_row.addWidget(self._label("虚化"))
        blur_row.addWidget(self.blur_slider)
        blur_row.addWidget(self.blur_value)
        blur_row.addStretch(1)
        grid.addLayout(dim_row, 4, 0, 1, 2)
        grid.addLayout(blur_row, 5, 0, 1, 2)
        tip = self._label("虚化越大越糊、字越好认；玻璃的模糊量是这里的 3 倍")
        tip.setWordWrap(True)
        grid.addWidget(tip, 6, 0, 1, 2)
        self._refresh_tuning_labels()

        # 防抖：拖滑块时别每像素都重算整窗壁纸
        self._wall_timer = QTimer(self)
        self._wall_timer.setSingleShot(True)
        self._wall_timer.setInterval(180)
        self._wall_timer.timeout.connect(self.win.reload_wallpaper)

    def _wall_text(self) -> str:
        path = str((_wall_conf()).get("path") or "")
        if path and os.path.exists(path):
            return os.path.basename(path)
        return "未设置（纯色渐变）" if not path else "文件不存在：%s" % path

    def _refresh_tuning_labels(self) -> None:
        self.dim_value.setText("%d%%" % self.dim_slider.value())
        self.blur_value.setText("%d" % self.blur_slider.value())

    def _on_theme(self, index: int) -> None:
        if self._loading:
            return
        self._save("theme", "dark" if index == 1 else "light")
        self.win.rebuild_ui()
        self.win.log("主题已切换：%s" % ("深色" if index == 1 else "浅色"), "ok")

    def _on_scale(self, index: int) -> None:
        if self._loading or index < 0:
            return
        self._save("ui_scale", self.SCALES[index][0])
        self.win.log("界面缩放改成 %s，重开启动器生效" % self.SCALES[index][1], "warn")

    def _pick_wallpaper(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self.win, "选择背景图", "",
            "图片 (*.png *.jpg *.jpeg *.webp *.bmp);;所有文件 (*.*)")
        if not path:
            return
        _wall_conf()["path"] = path
        self.win.save_config()
        self.wall_state.setText(self._wall_text())
        self.win.reload_wallpaper()
        self.win.log("背景图已换：%s" % os.path.basename(path), "ok")

    def _clear_wallpaper(self) -> None:
        _wall_conf()["path"] = ""
        self.win.save_config()
        self.wall_state.setText(self._wall_text())
        self.win.reload_wallpaper()
        self.win.log("背景图已清除", "muted")

    def _on_wall_tuning(self, _value=None) -> None:
        if self._loading:
            return
        wall = _wall_conf()
        wall["dim"] = self.dim_slider.value()
        wall["blur"] = self.blur_slider.value()
        self._refresh_tuning_labels()
        self.win.save_config()      # 拖完就落盘，不然重开启动器又回到旧值
        self._wall_timer.start()

    # ---------------------------------------------------------------- 行为
    def _build_behavior(self, host) -> None:
        card, grid = self._section(host, "启动器行为")
        opts = CFG.get("launcher") or {}
        self.chk_sound = self._check("界面音效", bool(opts.get("sound", True)))
        self.chk_sound.toggled.connect(
            lambda value: self._save_launcher("sound", bool(value)))
        self.chk_confirm = self._check("关闭启动器要确认", bool(opts.get("confirm_close", False)))
        self.chk_confirm.toggled.connect(
            lambda value: self._save_launcher("confirm_close", bool(value)))
        self.chk_collapse = self._check("启动游戏后收起日志", bool(CFG.get("close_log_on_launch", True)))
        self.chk_collapse.toggled.connect(
            lambda value: self._save("close_log_on_launch", bool(value)))
        self.chk_anim = self._check("启动动画（缩小淡出后收进任务栏）",
                                    bool(CFG.get("launch_anim", True)))
        self.chk_anim.toggled.connect(
            lambda value: self._save("launch_anim", bool(value)))
        grid.addWidget(self.chk_sound, 0, 0)
        grid.addWidget(self.chk_confirm, 1, 0)
        grid.addWidget(self.chk_collapse, 2, 0)
        grid.addWidget(self.chk_anim, 3, 0)

        self.title_edit = self._field(str(CFG.get("window_title") or ""),
                                      "留空 = MineLight 启动器")
        self.title_edit.editingFinished.connect(self._save_title)
        grid.addWidget(self._label("窗口标题"), 0, 1)
        grid.addWidget(self.title_edit, 1, 1)
        hint = self._label("公告之后跟着这页一起补齐")
        grid.addWidget(hint, 2, 1)
        grid.setColumnStretch(1, 1)

    def _save_launcher(self, key: str, value) -> None:
        CFG.setdefault("launcher", {})
        CFG["launcher"][key] = value
        self.win.save_config()

    def _save_title(self) -> None:
        text = self.title_edit.text().strip()[:60]
        self._save("window_title", text)
        self.win.setWindowTitle(text or "MineLight 启动器")

    # ---------------------------------------------------------------- 公告
    def _build_announce(self, host) -> None:
        card, grid = self._section(host, "主页公告")
        data = CFG.get("announce") if isinstance(CFG.get("announce"), dict) else {}
        self.ann_title = self._field(str(data.get("title") or ""))
        self.ann_title.editingFinished.connect(self._save_announce)
        grid.addWidget(self._label("标题"), 0, 0, 1, 2)
        grid.addWidget(self.ann_title, 1, 0, 1, 2)

        self.ann_text = QTextEdit()
        self.ann_text.setPlainText(str(data.get("text") or ""))
        self.ann_text.setFixedHeight(110)
        f = TH["field"]
        self.ann_text.setStyleSheet(
            "QTextEdit{background: rgba(%d,%d,%d,%.2f); border:1px solid rgba(255,255,255,0.25);"
            " border-radius:9px; padding:6px 8px; color:%s;}"
            % (f[0], f[1], f[2], f[3], TH["text"]))
        grid.addWidget(self._label("正文"), 2, 0, 1, 2)
        grid.addWidget(self.ann_text, 3, 0, 1, 2)

        self.chk_ann = self._check("启动时弹公告", bool(data.get("show", True)))
        self.chk_ann.toggled.connect(lambda _v: self._save_announce())
        grid.addWidget(self.chk_ann, 4, 0)

    def _save_announce(self) -> None:
        if self._loading:
            return
        data = CFG.get("announce") if isinstance(CFG.get("announce"), dict) else {}
        data["title"] = self.ann_title.text().strip()
        data["text"] = self.ann_text.toPlainText()
        data["show"] = self.chk_ann.isChecked() if hasattr(self, "chk_ann") else \
            bool(data.get("show", True))
        CFG["announce"] = data
        self.win.save_config()


def _escape(text: str) -> str:
    return (str(text).replace("&", "&amp;").replace("<", "&lt;")
            .replace(">", "&gt;").replace("\n", "<br>"))


def _launch_options(version_id: str = "") -> dict:
    """启动参数：全局设置打底，版本设置页里填过的覆盖它（PCL 的「版本独立设置」）。"""
    try:
        from minelight import launch
        return launch.options_from(CFG, version_id)
    except Exception:  # noqa: BLE001 - 后端算不出来就退回纯全局设置
        return {
            "memory_mb": int(CFG.get("memory_mb") or 4096),
            "min_memory_mb": int(CFG.get("min_memory_mb") or 1024),
            "extra_jvm": str(CFG.get("extra_jvm") or ""),
            "extra_game": str(CFG.get("extra_game") or ""),
            "width": int(CFG.get("width") or 0),
            "height": int(CFG.get("height") or 0),
            "java_path": str(CFG.get("java_path") or ""),
            "language": str(CFG.get("game_language") or GAME_LANG_DEFAULT),
        }


def _active_game_dir(row: dict) -> str:
    """这个版本真正该用的「游戏目录」：整合包实例目录，或开了版本隔离的版本目录。

    版本 / 库 / 资源仍然共用根目录，只有 mods / 存档 / 配置跟着这里走。
    """
    game_dir = str(CFG.get("game_dir") or "")
    key = str(row.get("key") or "")
    if key.startswith("@"):
        try:
            from minelight import instances
            path = instances.instance_dir(game_dir, key[1:])
            if path and os.path.isdir(path):
                return path
        except Exception:  # noqa: BLE001 - 实例算不出来就往下走
            pass
    vid = str(row.get("launch") or "")
    if not vid or not game_dir:
        return game_dir
    entry = (CFG.get("version_settings") or {}).get(vid)
    entry = entry if isinstance(entry, dict) else {}
    try:
        from minelight import instances
        return instances.active_dir(game_dir, vid, entry.get("isolated"))
    except Exception:  # noqa: BLE001 - 算不出来就退回根目录
        return game_dir


# ----------------------------------------------------------------- 远程更新
# 只检查、不自动下载、不动文件：拉一份 latest.json，比版本号，有新版本就弹一次
# 提示 + 一个下载链接，下载和替换都由用户自己来。
#
# 为什么不自动下载安装：正在运行的 exe 锁着自己，Windows 上没法原地替换；
# 要做得先有签名、再写一套「下载到临时目录 → 退出前换名 → 下次启动完成替换」，
# 中途断电就是个半截安装。这套东西的出错面比它省下的三次点击大得多。
#
# latest.json 最小可用：
#     {"version": "3.1.0", "url": "https://example.com/MineLight-Setup-3.1.0.exe"}
# 可选：date / notes / size / sha256。也认 GitHub releases API 的原始 JSON
# （tag_name + html_url），所以直接指 https://api.github.com/repos/x/y/releases/latest 也行。

UPDATE_DEFAULT_URLS = [
    # jsDelivr 镜像：国内直连稳定（实测 1.5 s），但它对分支文件有缓存，可能比真最新晚一点
    "https://cdn.jsdelivr.net/gh/hxj201021/MineLight@main/latest.json",
    # GitHub Release 附件：永远是最新的，但国内握手成功率一般（实测一半左右）
    "https://github.com/hxj201021/MineLight/releases/latest/download/latest.json",
]
UPDATE_DEFAULT_URL = UPDATE_DEFAULT_URLS[0]   # 设置页里展示的那个默认地址
# ↑ 两个源都试一遍、取到的最新版本号更大的那个，所以既不怕 CDN 缓存旧，也不怕 GitHub 抽风。
#   用户也可以在「设置 → 更新」里填自己的地址，那个会排在最前面先试。
UPDATE_INTERVAL = 24 * 3600  # 自动检查的最短间隔，免得每次开都弹


def _ver_tuple(text: str) -> tuple:
    """'3.1.0' / 'v3.1' / '3.1.0-beta2' → (3, 1, 0) 这样的定长元组，方便比大小。"""
    parts: list[int] = []
    for chunk in str(text or "").strip().lstrip("vV").split(".")[:4]:
        digits = ""
        for ch in chunk:
            if not ch.isdigit():
                break
            digits += ch
        parts.append(int(digits) if digits else 0)
    while len(parts) < 3:
        parts.append(0)
    return tuple(parts[:4])


def newer_than(current: str, latest: str) -> bool:
    """latest 比 current 新才返回 True。同版本、降级、乱码都算 False。"""
    return _ver_tuple(latest) > _ver_tuple(current)


def parse_manifest(data) -> dict | None:
    """把更新源返回的 JSON 收成固定字段；认不出就返回 None，绝不抛异常。

    缺 version 或缺 url 直接判废：宁可不提示，也不弹一个点不动的窗。
    """
    if not isinstance(data, dict):
        return None
    version = str(data.get("version") or data.get("tag_name") or "").strip().lstrip("vV")
    url = str(data.get("url") or data.get("html_url") or data.get("download") or "").strip()
    if not version or not url:
        return None
    notes = data.get("notes") or data.get("body") or ""
    size_raw = data.get("size")
    try:
        size = int(size_raw or 0)
    except (TypeError, ValueError):
        size = 0
    return {
        "version": version,
        "url": url,
        "notes": str(notes)[:1200],
        "date": str(data.get("date") or data.get("published_at") or "")[:19].replace("T", " "),
        "size": max(0, size),
        "sha256": str(data.get("sha256") or ""),
    }


def _version() -> str:
    """界面显示用的版本号，跟打包版本、安装包版本是同一个数。"""
    return APP_VERSION


def _account_text() -> str:
    acc = CFG.get("account") or {}
    name = str(acc.get("name") or "Steve")
    kind = "微软" if acc.get("type") == "msa" else "离线"
    return "%s · %s" % (name, kind)


def _quick_argument(argv) -> str | None:
    """从命令行里认 `--quick [版本名]` / `--quick=版本名` / `-q`，没有就返回 None。

    桌面上的快捷启动快捷方式就是带这个参数：双击 → 选好版本 → 直接起游戏，
    窗口缩到任务栏，不再等一个「点启动」的动作。
    """
    for index, token in enumerate(argv):
        text = str(token or "")
        if text in ("--quick", "-q", "/quick"):
            nxt = str(argv[index + 1] or "") if index + 1 < len(argv) else ""
            return nxt if nxt and not nxt.startswith(("-", "/")) else ""
        if text.startswith("--quick="):
            return text.split("=", 1)[1].strip()
    return None


def main() -> int:
    QApplication.setAttribute(Qt.AA_UseHighDpiPixmaps, True)
    app = QApplication(sys.argv)
    app.setFont(QFont(FONT_FAMILY, 10))
    # 标准对话框的按钮也走中文（Yes/No → 是/否、OK → 确定），跟界面一致
    try:
        from PySide6.QtCore import QLibraryInfo, QTranslator
        tr = QTranslator()
        if tr.load("qtbase_zh_CN", QLibraryInfo.path(QLibraryInfo.TranslationsPath)):
            app.installTranslator(tr)
    except Exception:  # noqa: BLE001 - 翻译装不上就用英文按钮，不影响功能
        pass
    try:
        from minelight import net
        net.set_proxy(str(CFG.get("proxy") or ""))
    except Exception:  # noqa: BLE001 - 代理没设上也照常启动
        pass
    window = MainWindow()
    quick = _quick_argument(sys.argv[1:])
    if quick is not None and window.quick_launch(quick):
        # 快捷启动：窗口直接收进任务栏，游戏起来了再看要不要点回来；
        # 起不来（缺 Java / 版本被删）时 _on_launch_result 会把窗口叫回来
        window.showMinimized()
    else:
        window.show()
    page = os.environ.get("MINELIGHT_PAGE") or ""
    if page:
        head, _, tail = page.partition("/")
        window.switch_page(head)
        if tail:
            current = window.stack.currentWidget()
            if hasattr(current, "show_tab"):
                current.show_tab(tail)
    if os.environ.get("MINELIGHT_SELFTEST"):
        QTimer.singleShot(1400, window._selftest)
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
























