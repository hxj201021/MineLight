"""MineLight — 自研免费 Minecraft 启动器（原版 / Fabric / Forge）。"""

from __future__ import annotations

import os
import sys
import time

# 进程内最早的时间点（打包版里这是解包/引导之后第一行 Python 代码），
# 用来量「导入全部模块」到底花了多少。
_BOOT_T0 = time.monotonic()

import json
import hashlib
import queue
import shutil
import subprocess
import sys
import threading
import time
import traceback
import zipfile
import tkinter as tk
from tkinter import filedialog, messagebox, simpledialog, ttk
from tkinter import font as tkfont

APP_DIR = os.path.dirname(sys.executable) if getattr(sys, "frozen", False) \
    else os.path.dirname(os.path.abspath(__file__))


def _bootstrap_tcl() -> None:
    """指向随包附带的 Tcl/Tk 脚本库，避免机器上 Python 缺少 init.tcl 时界面起不来。"""
    base = getattr(sys, "_MEIPASS", APP_DIR)
    root = os.path.join(base, "runtime", "tcltk")
    tcl_dir = os.path.join(root, "tcl8.6")
    tk_dir = os.path.join(root, "tk8.6")
    if not os.path.exists(os.path.join(tcl_dir, "init.tcl")):
        return
    current = os.environ.get("TCL_LIBRARY", "")
    if not current or not os.path.exists(os.path.join(current, "init.tcl")):
        os.environ["TCL_LIBRARY"] = tcl_dir
        os.environ["TK_LIBRARY"] = tk_dir


_bootstrap_tcl()

# 只有脚本版（python launcher.py）才需要把本目录塞进 sys.path。
# 打包版绝对不能塞：exe 旁边的 minelight\ 是旧源码，塞到最前面会把它顶在
# PyInstaller 内置模块之前，导致 exe 跑的还是旧代码（曾经踩过：
# 新版 launcher 调 net.set_proxy，结果导入的是 exe 目录里的旧 net.py，直接崩）。
if not getattr(sys, "frozen", False):
    if APP_DIR not in sys.path:
        sys.path.insert(0, APP_DIR)

from minelight import crash, i18n, instances, translate
from minelight import __version__ as ML_VERSION
from minelight.config import Config

# 主窗口一画出来就要用的模块在上面直接导入；下载 / 安装 / 模组 / 服务端这些
# 「点进去才碰」的模块走这里，第一次读属性时才真 import。启动时能省掉一截导入时间，
# 打包版尤其明显（每个模块都要从 _internal 里读文件，还要过一遍安全软件扫描）。
import importlib  # noqa: E402


class _LazyModule:
    """按需导入的 minelight 子模块代理（用法和真模块完全一样）。"""

    __slots__ = ("_name", "_module")

    def __init__(self, name: str):
        object.__setattr__(self, "_name", name)
        object.__setattr__(self, "_module", None)

    def _load(self):
        module = object.__getattribute__(self, "_module")
        if module is None:
            module = importlib.import_module(
                "minelight." + object.__getattribute__(self, "_name"))
            object.__setattr__(self, "_module", module)
        return module

    def __getattr__(self, item):
        return getattr(self._load(), item)

    def __repr__(self):
        return "<lazy minelight.%s>" % object.__getattribute__(self, "_name")


auth = _LazyModule("auth")
curseforge = _LazyModule("curseforge")
dropfiles = _LazyModule("dropfiles")
fabric = _LazyModule("fabric")
forge = _LazyModule("forge")
launch = _LazyModule("launch")
mojang = _LazyModule("mojang")
net = _LazyModule("net")
quilt = _LazyModule("quilt")
modpack = _LazyModule("modpack")
modupdate = _LazyModule("modupdate")
modsearch = _LazyModule("modsearch")
mods = _LazyModule("mods")
servers = _LazyModule("servers")
shaders = _LazyModule("shaders")
worlds = _LazyModule("worlds")
thumbs = _LazyModule("thumbs")
packs = _LazyModule("packs")
sound = _LazyModule("sound")
curseforge = _LazyModule("curseforge")
wallpaper = _LazyModule("wallpaper")

# 上面的模块是运行期 import 的，PyInstaller 静态分析看不到；这一段只为了让打包器
# 把它们收进 exe，永远不会执行（build_exe.ps1 里另外也列了 --hidden-import 兜底）。
if False:  # pragma: no cover
    from minelight import (auth, curseforge, dropfiles, fabric, forge, launch, mojang,  # noqa: F401
                           modpack, mods, modsearch, modupdate, net, packs, quilt,
                           servers, shaders, sound, thumbs, wallpaper, worlds)

# 启动分段计时：设 MINELIGHT_BOOTTRACE=1 时，把主窗口从导入到就绪的各段时间
# 写进 exe 旁边的 boottrace.txt，用来定位「双击后要等几秒」到底等在哪一段。
_BOOT_TRACE: list = []
_BOOT_ENABLED = bool(os.environ.get("MINELIGHT_BOOTTRACE"))


def _boot_mark(label: str) -> None:
    if _BOOT_ENABLED:
        _BOOT_TRACE.append((label, time.monotonic()))


def _boot_dump() -> None:
    if not _BOOT_ENABLED or not _BOOT_TRACE:
        return
    try:
        prev = None
        lines = []
        for label, stamp in _BOOT_TRACE:
            span = (stamp - prev) * 1000 if prev is not None else (stamp - _BOOT_T0) * 1000
            lines.append("%-22s %8.1f ms   (累计 %8.1f ms)"
                         % (label, span, (stamp - _BOOT_T0) * 1000))
            prev = stamp
        with open(os.path.join(APP_DIR, "boottrace.txt"), "w", encoding="utf-8") as handle:
            handle.write("\n".join(lines))
    except OSError:
        pass


_boot_mark("imports")

# --------------------------------------------------------------------- 配色
# PCL 风格的两套主题：浅色（默认，和 PCL 一样）和深色。切主题时 use_theme()
# 改写下面这些全局常量，然后主窗口整个重建一次；后弹出的对话框读到的也是新颜色。
THEME_LABELS = {"light": "浅色（PCL 默认）", "dark": "深色（夜间）"}


def theme_labels() -> dict:
    return {"light": i18n.t("theme.light"), "dark": i18n.t("theme.dark")}


def source_labels() -> dict:
    return {"auto": i18n.t("src.auto"), "official": i18n.t("src.official"),
            "mirror": i18n.t("src.mirror")}

THEME_LIGHT = {
    "bg": "#f6f7f9",
    "sidebar": "#eceef2",
    "panel": "#ffffff",
    "panel_soft": "#f2f3f5",
    "line": "#e2e5ea",
    "text": "#1f2329",
    "muted": "#8b9099",
    "accent": "#0f82ff",
    "accent_dark": "#0a6bd6",
    "accent_fg": "#ffffff",
    "error": "#e5484d",
    "warn": "#d48806",
    "log_bg": "#ffffff",
    "nav_active": "#ffffff",
    "nav_hover": "#f3f5f8",
    "card_hover": "#f7f9fc",
}

THEME_DARK = {
    "bg": "#1b1d21",
    "sidebar": "#15171a",
    "panel": "#24272c",
    "panel_soft": "#2c3037",
    "line": "#3a3f47",
    "text": "#e6e9ee",
    "muted": "#8f97a3",
    "accent": "#3ddc84",
    "accent_dark": "#1fa85f",
    "accent_fg": "#07140d",
    "error": "#ff6b6b",
    "warn": "#f0b24a",
    "log_bg": "#191b1f",
    "nav_active": "#24272c",
    "nav_hover": "#1f2226",
    "card_hover": "#2a2e34",
}

THEMES = {"light": THEME_LIGHT, "dark": THEME_DARK}
CURRENT_THEME = "light"

BG = SIDEBAR = PANEL = PANEL_SOFT = LINE = TEXT = MUTED = ""
ACCENT = ACCENT_DARK = ACCENT_FG = ERROR = WARN = ""
LOG_BG = NAV_ACTIVE = NAV_HOVER = CARD_HOVER = ""

FONT = ("Microsoft YaHei UI", 10)
FONT_SM = ("Microsoft YaHei UI", 9)
FONT_BOLD = ("Microsoft YaHei UI", 11, "bold")
FONT_TITLE = ("Microsoft YaHei UI", 18, "bold")


def use_theme(name: str) -> None:
    """把一套配色写进全局常量；对话框都是运行时读常量，所以会自动跟着变。"""
    global CURRENT_THEME, BG, SIDEBAR, PANEL, PANEL_SOFT, LINE, TEXT, MUTED
    global ACCENT, ACCENT_DARK, ACCENT_FG, ERROR, WARN
    global LOG_BG, NAV_ACTIVE, NAV_HOVER, CARD_HOVER
    key = name if name in THEMES else "light"
    CURRENT_THEME = key
    pal = THEMES[key]
    BG = pal["bg"]
    SIDEBAR = pal["sidebar"]
    PANEL = pal["panel"]
    PANEL_SOFT = pal["panel_soft"]
    LINE = pal["line"]
    TEXT = pal["text"]
    MUTED = pal["muted"]
    ACCENT = pal["accent"]
    ACCENT_DARK = pal["accent_dark"]
    ACCENT_FG = pal["accent_fg"]
    ERROR = pal["error"]
    WARN = pal["warn"]
    LOG_BG = pal["log_bg"]
    NAV_ACTIVE = pal["nav_active"]
    NAV_HOVER = pal["nav_hover"]
    CARD_HOVER = pal["card_hover"]


use_theme("light")

ANNOUNCE_DEFAULT = {
    "title": "欢迎使用 MineLight",
    "text": (
        "MineLight 和 PCL 共用同一份 .minecraft，两边装的版本、模组、存档都能互相看见。\n"
        "\n"
        "· 标着「PCL」的实例是 PCL 建的，这边只读，别在这儿删。\n"
        "· 想在启动页快速找版本，直接在上面的搜索框里打名字（Esc 清空）。\n"
        "· 版本卡片上会记「上次什么时候玩、一共玩了多久」，玩过的版本会排在最前面。\n"
        "\n"
        "这段公告可以在「设置 → 主页公告」里改成你自己的话。"
    ),
    "show": True,
    "seen": "",
}

SOURCE_LABELS = {"auto": "自动（官方优先）",
                 "official": "仅官方源",
                 "mirror": "镜像加速（BMCLAPI）"}

# 搜索页的下拉选项：显示中文，发给 Modrinth 的是英文值
SORT_LABELS = {"最相关": "relevance", "下载最多": "downloads", "最近更新": "updated",
               "最新发布": "newest", "收藏最多": "follows"}
# 搜索页的「类型」：显示中文，内部用 Modrinth 的 project_type
SEARCH_TYPES = {"模组": "mod", "整合包": "modpack", "资源包": "resourcepack", "光影": "shader"}
TYPE_TITLES = {"mod": "模组", "modpack": "整合包", "resourcepack": "资源包", "shader": "光影"}
RESOURCE_CATEGORIES = {"全部": "", "16x": "16x", "32x": "32x", "64x": "64x",
                       "128x": "128x", "256x": "256x", "写实": "realistic",
                       "卡通": "cartoon", "原版风格": "vanilla-like"}
SHADER_CATEGORIES = {"全部": "", "写实": "realistic", "半写实": "semi-realistic",
                     "奇幻": "fantasy", "卡通": "cartoon", "原版风格": "vanilla-like"}

CATEGORY_LABELS = {"全部": "", "优化": "optimization", "科技": "technology",
                   "魔法": "magic", "冒险": "adventure", "装饰": "decoration",
                   "世界生成": "worldgen", "生物": "mobs", "装备": "equipment",
                   "存储": "storage", "工具": "utility", "库": "library",
                   "管理": "management", "运输": "transportation", "食物": "food"}

# 英文界面用的一套，右边发给 Modrinth 的值和中文那套一模一样
SORT_LABELS_EN = {"Relevance": "relevance", "Most downloads": "downloads",
                  "Recently updated": "updated", "Newest": "newest",
                  "Most followed": "follows"}
SEARCH_TYPES_EN = {"Mods": "mod", "Modpacks": "modpack",
                   "Resource packs": "resourcepack", "Shaders": "shader"}
TYPE_TITLES_EN = {"mod": "Mods", "modpack": "Modpacks",
                  "resourcepack": "Resource packs", "shader": "Shaders"}
RESOURCE_CATEGORIES_EN = {"All": "", "16x": "16x", "32x": "32x", "64x": "64x",
                          "128x": "128x", "256x": "256x", "Realistic": "realistic",
                          "Cartoon": "cartoon", "Vanilla-like": "vanilla-like"}
SHADER_CATEGORIES_EN = {"All": "", "Realistic": "realistic",
                        "Semi-realistic": "semi-realistic", "Fantasy": "fantasy",
                        "Cartoon": "cartoon", "Vanilla-like": "vanilla-like"}
CATEGORY_LABELS_EN = {"All": "", "Optimization": "optimization", "Technology": "technology",
                      "Magic": "magic", "Adventure": "adventure", "Decoration": "decoration",
                      "Worldgen": "worldgen", "Mobs": "mobs", "Equipment": "equipment",
                      "Storage": "storage", "Utility": "utility", "Library": "library",
                      "Management": "management", "Transportation": "transportation",
                      "Food": "food"}


def localized_search_labels() -> dict:
    """搜索面板要用的一套下拉/标题字典，按当前语言取。"""
    if i18n.get_language() == "en":
        return {"sort": SORT_LABELS_EN, "types": SEARCH_TYPES_EN, "titles": TYPE_TITLES_EN,
                "resource": RESOURCE_CATEGORIES_EN, "shader": SHADER_CATEGORIES_EN,
                "category": CATEGORY_LABELS_EN}
    return {"sort": SORT_LABELS, "types": SEARCH_TYPES, "titles": TYPE_TITLES,
            "resource": RESOURCE_CATEGORIES, "shader": SHADER_CATEGORIES,
            "category": CATEGORY_LABELS}


def enable_dpi_awareness() -> None:
    """Windows 下按真实 DPI 渲染，避免系统把窗口位图拉伸导致文字发虚。

    优先 Per-Monitor V2（Win10 1703+），逐级回退到每显示器 / 系统级 / 旧 API。
    """
    try:
        import ctypes
        from ctypes import windll
        try:
            # DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2 = -4
            windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
            return
        except Exception:  # noqa: BLE001 - 旧系统没这个 API
            pass
        try:
            windll.shcore.SetProcessDpiAwareness(2)  # PER_MONITOR_AWARE
            return
        except Exception:  # noqa: BLE001
            pass
        try:
            windll.shcore.SetProcessDpiAwareness(1)  # SYSTEM_DPI_AWARE
            return
        except Exception:  # noqa: BLE001
            pass
        windll.user32.SetProcessDPIAware()
    except Exception:  # noqa: BLE001 - 非 Windows 或都失败时忽略
        pass


def _system_dpi() -> float:
    """系统真实 DPI（与当前 tk scaling 无关），失败回退 96。"""
    try:
        import ctypes
        try:
            return float(ctypes.windll.user32.GetDpiForSystem())
        except Exception:  # noqa: BLE001 - 旧系统无此 API
            pass
        hdc = ctypes.windll.user32.GetDC(0)
        try:
            return float(ctypes.windll.gdi32.GetDeviceCaps(hdc, 88))  # LOGPIXELSX
        finally:
            ctypes.windll.user32.ReleaseDC(0, hdc)
    except Exception:  # noqa: BLE001
        return 96.0


UI_SCALE_CHOICES = (1.0, 1.1, 1.25, 1.5)


def ui_scale_label(value: float) -> str:
    return f"{int(round(float(value) * 100))}%"


def _safe_int(value, default: int = 0) -> int:
    """账号/配置里的时间戳可能是用户手改出来的脏字符串，别让 int() 抛异常。"""
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


# ------------------------------------------------------------ 输入框复制粘贴
# 按 Tk 控件类名统一绑定，主窗口和所有后弹出的对话框都会自动生效。
_CLIPBOARD_INPUT_CLASSES = ("Entry", "TEntry", "Text", "Spinbox", "TSpinbox", "TCombobox")


def _clipboard_class(widget) -> str:
    try:
        return widget.winfo_class()
    except tk.TclError:
        return ""


def _clipboard_is_input(widget) -> bool:
    return _clipboard_class(widget) in _CLIPBOARD_INPUT_CLASSES


def _clipboard_state(widget) -> str:
    try:
        return str(widget.cget("state"))
    except tk.TclError:
        return "normal"


def _clipboard_editable(widget) -> bool:
    return _clipboard_state(widget) not in ("disabled", "readonly")


def _clipboard_has_selection(widget) -> bool:
    if _clipboard_class(widget) == "Text":
        try:
            return bool(widget.tag_ranges("sel"))
        except tk.TclError:
            return False
    try:
        return bool(widget.selection_present())
    except (tk.TclError, AttributeError):
        return False


def _clipboard_selected_text(widget) -> str:
    if _clipboard_class(widget) == "Text":
        try:
            return widget.get("sel.first", "sel.last")
        except tk.TclError:
            return ""
    try:
        return widget.selection_get()
    except tk.TclError:
        return ""


def _clipboard_delete_selection(widget) -> None:
    try:
        widget.delete("sel.first", "sel.last")
    except tk.TclError:
        pass


def _clipboard_copy(widget) -> None:
    text = _clipboard_selected_text(widget)
    if not text:
        return
    try:
        widget.clipboard_clear()
        widget.clipboard_append(text)
    except tk.TclError:
        pass


def _clipboard_cut(widget) -> None:
    if not _clipboard_editable(widget):
        return
    _clipboard_copy(widget)
    _clipboard_delete_selection(widget)


def _clipboard_paste(widget) -> None:
    if not _clipboard_editable(widget):
        return
    try:
        text = widget.clipboard_get()
    except tk.TclError:
        return
    if not text:
        return
    _clipboard_delete_selection(widget)
    try:
        widget.insert("insert", text)
    except tk.TclError:
        # ttk.Combobox 的部分实现只暴露 Tcl 层的 insert
        try:
            widget.tk.call(widget._w, "insert", "insert", text)
        except tk.TclError:
            pass


def _clipboard_select_all(widget) -> None:
    if _clipboard_class(widget) == "Text":
        try:
            widget.tag_add("sel", "1.0", "end-1c")
            widget.mark_set("insert", "1.0")
            widget.see("insert")
        except tk.TclError:
            pass
        return
    try:
        widget.selection_range(0, "end")
        widget.icursor("end")
    except (tk.TclError, AttributeError):
        try:
            widget.tk.call(widget._w, "selection", "range", 0, "end")
            widget.tk.call(widget._w, "icursor", "end")
        except tk.TclError:
            pass


def _clipboard_move_caret(widget, event) -> None:
    """右键时把光标移到鼠标位置，符合常见输入框的操作习惯。"""
    try:
        if _clipboard_class(widget) == "Text":
            widget.mark_set("insert", widget.index(f"@{event.x},{event.y}"))
        else:
            widget.icursor(widget.index(f"@{event.x}"))
    except tk.TclError:
        pass


def _clipboard_on_key(event, action: str):
    widget = event.widget
    if not _clipboard_is_input(widget):
        return None
    if action == "copy":
        _clipboard_copy(widget)
    elif action == "cut":
        _clipboard_cut(widget)
    elif action == "paste":
        _clipboard_paste(widget)
    else:
        _clipboard_select_all(widget)
    return "break"


def _clipboard_on_right_click(event):
    widget = event.widget
    if not _clipboard_is_input(widget):
        return None
    try:
        widget.focus_set()
    except tk.TclError:
        pass
    _clipboard_move_caret(widget, event)
    editable = _clipboard_editable(widget)
    has_selection = _clipboard_has_selection(widget)
    root = widget.winfo_toplevel()
    # 上一次的菜单只在下一次右键时才销毁：tk_popup 返回时菜单命令可能还没执行完，
    # 立刻 destroy 会把「粘贴 / 复制」吞掉。
    previous = getattr(root, "_ml_clipboard_menu", None)
    if previous is not None:
        try:
            previous.destroy()
        except tk.TclError:
            pass
    menu = tk.Menu(root, tearoff=0, bg=PANEL_SOFT, fg=TEXT,
                   activebackground=ACCENT, activeforeground="#08130c",
                   bd=0, font=FONT_SM)
    root._ml_clipboard_menu = menu
    menu.add_command(label="剪切", command=lambda: _clipboard_cut(widget),
                     state="normal" if editable and has_selection else "disabled")
    menu.add_command(label="复制", command=lambda: _clipboard_copy(widget),
                     state="normal" if has_selection else "disabled")
    menu.add_command(label="粘贴", command=lambda: _clipboard_paste(widget),
                     state="normal" if editable else "disabled")
    menu.add_separator()
    menu.add_command(label="全选", command=lambda: _clipboard_select_all(widget))
    try:
        menu.tk_popup(event.x_root, event.y_root)
    finally:
        try:
            menu.grab_release()
        except tk.TclError:
            pass
    return "break"


def install_clipboard_bindings(root) -> None:
    """给所有输入控件加右键菜单和 Ctrl+C / V / X / A。

    绑定在 Tk 的控件类上，而不是逐个实例绑定，所以之后动态弹出的
    安装版本、账号、模组搜索等对话框里的输入框也会自动生效。
    """
    for cls in _CLIPBOARD_INPUT_CLASSES:
        root.bind_class(cls, "<Button-3>", _clipboard_on_right_click)
        for sequence, action in (("<Control-c>", "copy"),
                                 ("<Control-v>", "paste"),
                                 ("<Control-x>", "cut"),
                                 ("<Control-a>", "select_all")):
            root.bind_class(
                cls, sequence,
                lambda event, _action=action: _clipboard_on_key(event, _action))


_LOADER_HINTS = (
    ("NeoForge", ("neoforged",)),
    ("Quilt", ("quiltmc",)),
    ("Fabric", ("fabricmc",)),
    ("Forge", ("minecraftforge",)),
)


def _detect_loader(name: str, data: dict) -> str:
    """判断一个版本用的加载器，先看 mainClass，再看 libraries，最后才看目录名。

    PCL 装的实例常直接叫「咒术回战」「神秘复苏整合包」，只看名字会一律判成原版，
    模组管理会误报「原版不加载模组」，模组搜索也会按原版去过滤。
    """
    main = str(data.get("mainClass") or "").lower()
    for kind, needles in _LOADER_HINTS:
        if any(needle in main for needle in needles):
            return kind
    libs = data.get("libraries")
    if isinstance(libs, list):
        joined = " ".join(str(item.get("name") or "")
                          for item in libs if isinstance(item, dict)).lower()
        # NeoForge 的依赖里也带 net.fabricmc:sponge-mixin，所以 NeoForge 必须先判
        for kind, needles in _LOADER_HINTS:
            if any(needle in joined for needle in needles):
                return kind
    lower = name.lower()
    if "neoforge" in lower:
        return "NeoForge"
    if "quilt" in lower:
        return "Quilt"
    if "fabric" in lower:
        return "Fabric"
    if "forge" in lower:
        return "Forge"
    return "原版"


def _pcl_owned(game_dir: str, version_id: str) -> bool:
    """这个版本目录是不是 PCL 建的：PCL 会在每个实例目录里放一个 PCL\\ 子目录。"""
    path = os.path.join(game_dir, "versions", version_id, "PCL")
    return os.path.isdir(path)


class PackProgress(tk.Toplevel):
    """PCL 式的下载小窗：阶段、百分比、当前文件、速度/剩余时间，可取消。"""

    def __init__(self, owner, title: str = "安装整合包", total_bytes: int = 0,
                 on_cancel=None):
        super().__init__(owner)
        self.configure(bg=PANEL)
        self.title(title)
        self.resizable(False, False)
        self.transient(owner)
        self.attributes("-topmost", True)
        width, height = 470, 196
        self.update_idletasks()
        x = owner.winfo_rootx() + (owner.winfo_width() - width) // 2
        y = owner.winfo_rooty() + (owner.winfo_height() - height) // 2
        self.geometry(f"{width}x{height}+{max(0, x)}+{max(0, y)}")

        self._on_cancel = on_cancel
        self._total = max(0, int(total_bytes or 0))
        self._started = time.time()
        self._last_time = self._started
        self._last_bytes = 0.0
        self._speed = 0.0
        self._closed = False

        body = tk.Frame(self, bg=PANEL)
        body.pack(fill="both", expand=True, padx=18, pady=14)

        head = tk.Frame(body, bg=PANEL)
        head.pack(fill="x")
        self.head_label = tk.Label(head, text=title, font=FONT_BOLD, fg=TEXT, bg=PANEL,
                                   anchor="w")
        self.head_label.pack(side="left")
        self.percent_label = tk.Label(head, text="0%", font=FONT_BOLD, fg=ACCENT, bg=PANEL,
                                      anchor="e")
        self.percent_label.pack(side="right")

        self.stage_label = tk.Label(body, text="准备中…", font=FONT_SM, fg=MUTED, bg=PANEL,
                                    anchor="w")
        self.stage_label.pack(fill="x", pady=(8, 6))

        self.bar = ttk.Progressbar(body, style="ML.Horizontal.TProgressbar",
                                   mode="determinate", maximum=1000)
        self.bar.pack(fill="x")

        self.detail_label = tk.Label(body, text="", font=FONT_SM, fg=MUTED, bg=PANEL,
                                    anchor="w", justify="left")
        self.detail_label.pack(fill="x", pady=(8, 0))

        bottom = tk.Frame(body, bg=PANEL)
        bottom.pack(side="bottom", fill="x", pady=(10, 0))
        self.stats_label = tk.Label(bottom, text="", font=FONT_SM, fg=MUTED, bg=PANEL,
                                    anchor="w")
        self.stats_label.pack(side="left")
        self.cancel_button = tk.Button(bottom, text="取消", command=self._cancel,
                                       font=FONT_SM, fg=TEXT, bg=PANEL_SOFT,
                                       activebackground=LINE, activeforeground=TEXT,
                                       relief="flat", bd=0, padx=14, pady=3,
                                       cursor="hand2")
        self.cancel_button.pack(side="right")

        self.protocol("WM_DELETE_WINDOW", self._cancel)

    # -------------------------------------------------------------- 更新显示
    def set_total(self, total_bytes: int) -> None:
        self._total = max(0, int(total_bytes or 0))

    def update_stage(self, stage: str, fraction: float, detail: str = "") -> None:
        if self._closed:
            return
        try:
            fraction = max(0.0, min(1.0, float(fraction)))
        except (TypeError, ValueError):
            fraction = 0.0
        self.stage_label.configure(text=stage or "处理中…")
        self.percent_label.configure(text=f"{int(fraction * 100)}%")
        self.bar.configure(value=int(fraction * 1000))
        if detail:
            self.detail_label.configure(text=(detail[:78] + "…") if len(detail) > 78
                                        else detail)
        now = time.time()
        if self._total:
            current = fraction * self._total
            span = now - self._last_time
            if span >= 0.4:
                delta = max(0.0, current - self._last_bytes)
                rate = delta / span
                self._speed = rate if not self._speed else self._speed * 0.6 + rate * 0.4
                self._last_time, self._last_bytes = now, current
            stats = (f"{modpack.human_size(int(current))} / "
                     f"{modpack.human_size(self._total)}")
            if self._speed > 1024:
                stats += f"   ·   {modpack.human_size(int(self._speed))}/s"
        else:
            stats = "正在传输"
        elapsed = int(now - self._started)
        stats += f"   ·   已用 {elapsed // 60:02d}:{elapsed % 60:02d}"
        if 0.02 < fraction < 0.99:
            remain = int((now - self._started) * (1 - fraction) / fraction)
            stats += f"   ·   预计剩余 {remain // 60:02d}:{remain % 60:02d}"
        self.stats_label.configure(text=stats)

    def finish(self, text: str = "完成", keep: int = 900) -> None:
        if self._closed:
            return
        self.stage_label.configure(text=text)
        self.percent_label.configure(text="100%")
        self.bar.configure(value=1000)
        self.detail_label.configure(text="")
        self.cancel_button.configure(text="关闭", command=self.close)
        self.after(max(0, keep), self.close)

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        try:
            self.destroy()
        except tk.TclError:
            pass

    def _cancel(self) -> None:
        if self._closed:
            return
        if self._on_cancel is not None:
            self.cancel_button.configure(text="正在取消…", state="disabled")
            self._on_cancel()


class LaunchProgressWindow(tk.Toplevel):
    """PCL 风格的游戏启动窗口：旋转加载、分步状态、实时日志，可最小化到后台。

    非模态（不 grab_set），游戏运行时仍能操作主窗口；准备阶段失败会留在屏幕上，
    游戏进程异常退出时，若窗口被最小化会自动重新弹出。
    """

    STAGES = (
        ("env", "检查运行环境"),
        ("deps", "校验游戏依赖"),
        ("args", "组装启动参数"),
        ("spawn", "启动游戏进程"),
        ("load", "等待游戏加载"),
    )
    STAGE_KEYS = tuple(key for key, _name in STAGES)
    # 每个阶段在总进度条上占据的区间（准备阶段为确定进度，拉起进程后改为滚动条）
    RANGES = {
        "env": (0.02, 0.22),
        "deps": (0.22, 0.58),
        "args": (0.58, 0.74),
        "spawn": (0.74, 0.88),
        "load": (0.88, 0.98),
    }

    def __init__(self, owner, title: str = "正在启动游戏", subtitle: str = "",
                 on_stop=None, on_closed=None):
        super().__init__(owner)
        self.configure(bg=PANEL)
        self.title("启动游戏")
        self.resizable(True, True)
        self.transient(owner)
        self.minsize(500, 400)
        width, height = 600, 520
        self.update_idletasks()
        x = owner.winfo_rootx() + (owner.winfo_width() - width) // 2
        y = owner.winfo_rooty() + max(0, (owner.winfo_height() - height) // 2)
        self.geometry(f"{width}x{height}+{max(0, x)}+{max(0, y)}")

        self._on_stop = on_stop
        self._on_closed = on_closed
        self._closed = False
        self._spinning = False
        self._indeterminate = False
        self._angle = 0
        self._state = "run"  # run / done / error
        self._current = None
        self._running = False
        self._finished = False
        self._log_visible = True
        self._started = time.time()
        self._tick_id = None
        self._step_state = {key: "wait" for key in self.STAGE_KEYS}

        outer = tk.Frame(self, bg=PANEL)
        outer.pack(fill="both", expand=True, padx=18, pady=(16, 14))

        head = tk.Frame(outer, bg=PANEL)
        head.pack(fill="x")
        self.spinner = tk.Canvas(head, width=30, height=30, bg=PANEL,
                                 highlightthickness=0)
        self.spinner.pack(side="left", padx=(0, 10))
        titles = tk.Frame(head, bg=PANEL)
        titles.pack(side="left", fill="x", expand=True)
        self.title_label = tk.Label(titles, text=title, font=FONT_BOLD,
                                    fg=TEXT, bg=PANEL, anchor="w")
        self.title_label.pack(anchor="w")
        self.sub_label = tk.Label(titles, text=subtitle or "正在准备启动环境…",
                                  font=FONT_SM, fg=MUTED, bg=PANEL, anchor="w",
                                  wraplength=470, justify="left")
        self.sub_label.pack(anchor="w", pady=(4, 0))

        steps = tk.Frame(outer, bg=PANEL)
        steps.pack(fill="x", pady=(14, 2))
        self._step_rows = {}
        for key, name in self.STAGES:
            row = tk.Frame(steps, bg=PANEL)
            row.pack(fill="x", pady=3)
            icon = tk.Label(row, text="○", font=("Microsoft YaHei UI", 11),
                            fg=MUTED, bg=PANEL, width=2, anchor="w")
            icon.pack(side="left")
            label = tk.Label(row, text=name, font=FONT_SM, fg=MUTED, bg=PANEL,
                             anchor="w")
            label.pack(side="left")
            detail = tk.Label(row, text="", font=("Microsoft YaHei UI", 8),
                              fg=MUTED, bg=PANEL, anchor="e")
            detail.pack(side="right")
            self._step_rows[key] = (icon, label, detail)

        prog = tk.Frame(outer, bg=PANEL)
        prog.pack(fill="x", pady=(12, 4))
        self.bar = ttk.Progressbar(prog, style="ML.Horizontal.TProgressbar",
                                   mode="determinate", maximum=1000)
        self.bar.pack(side="left", fill="x", expand=True)
        self.percent = tk.Label(prog, text="0%", font=FONT_SM, fg=ACCENT,
                                bg=PANEL, width=5, anchor="e")
        self.percent.pack(side="right", padx=(8, 0))
        self.elapsed = tk.Label(outer, text="已用 00:00",
                                font=("Microsoft YaHei UI", 8), fg=MUTED,
                                bg=PANEL, anchor="w")
        self.elapsed.pack(fill="x")

        self.log_frame = tk.Frame(outer, bg=PANEL)
        self.log_frame.pack(fill="both", expand=True, pady=(10, 0))
        log_head = tk.Frame(self.log_frame, bg=PANEL)
        log_head.pack(fill="x", pady=(0, 4))
        tk.Label(log_head, text="启动日志", font=FONT_SM, fg=MUTED,
                 bg=PANEL, anchor="w").pack(side="left")
        self.log_box = tk.Text(self.log_frame, height=9, bg=LOG_BG, fg=TEXT,
                               font=("Consolas", 9), relief="flat", bd=0,
                               highlightthickness=0, wrap="word",
                               state="disabled")
        self.log_box.pack(fill="both", expand=True)
        for tag, color in (("info", TEXT), ("muted", MUTED), ("ok", ACCENT),
                           ("warn", WARN), ("error", ERROR)):
            self.log_box.tag_configure(tag, foreground=color)

        bottom = tk.Frame(outer, bg=PANEL)
        bottom.pack(fill="x", pady=(12, 0))
        left_box = tk.Frame(bottom, bg=PANEL)
        left_box.pack(side="left")
        right_box = tk.Frame(bottom, bg=PANEL)
        right_box.pack(side="right")

        self.toggle_btn = self._small_button(left_box, "收起日志",
                                             self.toggle_log)
        self.toggle_btn.pack(side="left")
        self.copy_btn = self._small_button(left_box, "复制日志", self.copy_log)
        self.stop_btn = self._small_button(right_box, "结束游戏", self._on_stop_click,
                                           fg=ERROR)
        self.minimize_btn = self._small_button(right_box, "最小化到后台",
                                               self.minimize)
        self.close_btn = self._small_button(right_box, "关闭", self.close)
        self._show_buttons("preparing")

        self.protocol("WM_DELETE_WINDOW", self._on_x)
        self._draw_spinner()
        self._tick()

    # -------------------------------------------------------------- 基础控件
    @staticmethod
    def _small_button(parent, text, command, fg=None):
        return tk.Button(parent, text=text, command=command,
                         font=FONT_SM, fg=fg or TEXT, bg=PANEL_SOFT,
                         activebackground=LINE, activeforeground=TEXT,
                         relief="flat", bd=0, padx=14, pady=5, cursor="hand2")

    def _show_buttons(self, mode: str) -> None:
        for btn in (self.copy_btn, self.stop_btn, self.minimize_btn,
                    self.close_btn):
            try:
                btn.pack_forget()
            except tk.TclError:
                pass
        if mode == "preparing":
            self.minimize_btn.pack(side="right")
        elif mode == "running":
            self.stop_btn.pack(side="right")
            self.minimize_btn.pack(side="right", padx=(8, 0))
        elif mode == "error":
            self.copy_btn.pack(side="left")
            self.close_btn.pack(side="right")
        elif mode == "done":
            self.close_btn.pack(side="right")

    # -------------------------------------------------------------- 步骤/进度
    def _set_detail(self, key: str, detail: str) -> None:
        if key not in self._step_rows:
            return
        _icon, _label, detail_lbl = self._step_rows[key]
        try:
            detail_lbl.configure(text=(detail or "")[:60])
        except tk.TclError:
            pass

    def _render_rows(self) -> None:
        for key, (icon, label, _detail) in self._step_rows.items():
            state = self._step_state.get(key, "wait")
            if state == "done":
                icon.configure(text="✓", fg=ACCENT)
                label.configure(fg=TEXT, font=FONT_SM)
            elif state == "active":
                icon.configure(text="●", fg=ACCENT)
                label.configure(fg=TEXT, font=FONT_BOLD)
            elif state == "error":
                icon.configure(text="✕", fg=ERROR)
                label.configure(fg=ERROR, font=FONT_BOLD)
            else:
                icon.configure(text="○", fg=MUTED)
                label.configure(fg=MUTED, font=FONT_SM)

    def _set_bar_fraction(self, fraction: float) -> None:
        if self._indeterminate:
            return
        try:
            fraction = max(0.0, min(1.0, float(fraction)))
            self.bar.configure(value=int(fraction * 1000))
            self.percent.configure(text=f"{int(fraction * 100)}%")
        except (tk.TclError, TypeError, ValueError):
            pass

    def set_indeterminate(self, on: bool) -> None:
        if self._closed or on == self._indeterminate:
            return
        self._indeterminate = on
        try:
            if on:
                self.bar.configure(mode="indeterminate")
                self.bar.start(12)
                self.percent.configure(text="…")
            else:
                self.bar.stop()
                self.bar.configure(mode="determinate", value=0)
        except tk.TclError:
            pass

    def set_step(self, key: str, status: str = "active",
                 detail: str = "", fraction: float | None = None) -> None:
        if self._closed or key not in self._step_rows:
            return
        self._step_state[key] = status
        if status == "active":
            self._current = key
            if not self._finished:
                self._spinning = True
        elif status == "done":
            if self._current == key:
                self._current = None
        elif status == "error":
            self._spinning = False
            self._state = "error"
        self._render_rows()
        if detail:
            self._set_detail(key, detail)
        if status == "done":
            self._set_bar_fraction(self.RANGES[key][1])
        elif status == "active":
            if fraction is not None:
                lo, hi = self.RANGES[key]
                self._set_bar_fraction(lo + (hi - lo) *
                                       max(0.0, min(1.0, float(fraction))))
            else:
                self._set_bar_fraction(self.RANGES[key][0])
        self._draw_spinner()

    def report(self, key: str, detail: str = "",
               fraction: float | None = None) -> None:
        """进入/刷新某个阶段；自动把上一个进行中的阶段标记完成。"""
        if self._closed:
            return
        if self._current and self._current != key:
            self.set_step(self._current, "done")
        self.set_step(key, "active", detail, fraction)

    def mark_output(self) -> None:
        """收到游戏进程的第一行输出：把「等待加载」的说明刷新一下。"""
        if self._closed or self._finished:
            return
        if self._step_state.get("load") == "active":
            self._set_detail("load", "游戏正在输出日志，继续加载资源…")

    def set_running(self) -> None:
        """Java 进程已成功拉起，进入不确定进度的加载等待。"""
        if self._closed:
            return
        self._running = True
        self.set_step("spawn", "done")
        self.set_step("load", "active", "等待游戏窗口与资源加载…")
        self.set_indeterminate(True)
        try:
            self.sub_label.configure(
                text="Java 进程已启动，首次加载资源可能需要几十秒…")
        except tk.TclError:
            pass
        self._show_buttons("running")

    def succeed(self, text: str = "游戏已退出") -> None:
        if self._closed:
            return
        self._finished = True
        self._spinning = False
        self._state = "done"
        for key in self.STAGE_KEYS:
            if self._step_state.get(key) != "error":
                self._step_state[key] = "done"
        self._render_rows()
        self.set_indeterminate(False)
        self._set_bar_fraction(1.0)
        try:
            self.sub_label.configure(text=text)
        except tk.TclError:
            pass
        self._draw_spinner()
        self._show_buttons("done")

    def fail(self, message: str) -> None:
        if self._closed:
            return
        self._finished = True
        self._spinning = False
        self._state = "error"
        target = self._current
        if not target:
            for key in reversed(self.STAGE_KEYS):
                if self._step_state.get(key) != "done":
                    target = key
                    break
        if target:
            self._step_state[target] = "error"
        self._render_rows()
        self.set_indeterminate(False)
        try:
            self.title_label.configure(text="启动失败", fg=ERROR)
            self.sub_label.configure(text="可复制下面的日志排查原因")
        except tk.TclError:
            pass
        self.append_log(message, "error")
        self._draw_spinner()
        self._show_buttons("error")

    # -------------------------------------------------------------- 日志/按钮
    def append_log(self, text: str, tag: str = "info") -> None:
        if self._closed:
            return
        timestamp = time.strftime("%H:%M:%S")
        try:
            self.log_box.configure(state="normal")
            self.log_box.insert("end", f"[{timestamp}] {text}\n", tag)
            line_count = int(self.log_box.index("end-1c").split(".")[0])
            if line_count > 1500:
                self.log_box.delete("1.0", "500.0")
            self.log_box.configure(state="disabled")
            self.log_box.see("end")
        except tk.TclError:
            pass

    def toggle_log(self) -> None:
        if self._closed:
            return
        self._log_visible = not self._log_visible
        try:
            if self._log_visible:
                self.log_frame.pack(fill="both", expand=True, pady=(10, 0))
                self.toggle_btn.configure(text="收起日志")
            else:
                self.log_frame.pack_forget()
                self.toggle_btn.configure(text="展开日志")
        except tk.TclError:
            pass

    def copy_log(self) -> None:
        if self._closed:
            return
        try:
            content = self.log_box.get("1.0", "end").strip()
            self.clipboard_clear()
            self.clipboard_append(content)
            self.copy_btn.configure(text="已复制")
            self.after(1200, lambda: self.copy_btn.configure(text="复制日志"))
        except tk.TclError:
            pass

    def minimize(self) -> None:
        if self._closed:
            return
        try:
            self.iconify()
        except tk.TclError:
            pass

    def restore(self) -> None:
        if self._closed:
            return
        try:
            self.deiconify()
            self.lift()
            self.focus_force()
        except tk.TclError:
            pass

    def _on_stop_click(self) -> None:
        try:
            self.stop_btn.configure(state="disabled", text="正在结束…")
        except tk.TclError:
            pass
        if self._on_stop:
            try:
                self._on_stop()
            except Exception:  # noqa: BLE001
                pass

    def _on_x(self) -> None:
        # 游戏还在跑时，右上角关闭只最小化，避免误关后看不到日志
        if self._running and not self._finished:
            self.minimize()
        else:
            self.close()

    # -------------------------------------------------------------- 动画循环
    def _draw_spinner(self) -> None:
        if self._closed:
            return
        try:
            canvas = self.spinner
            canvas.delete("all")
            canvas.create_oval(3, 3, 27, 27, outline=LINE, width=3)
            if self._spinning:
                canvas.create_arc(3, 3, 27, 27, start=self._angle, extent=90,
                                  style="arc", outline=ACCENT, width=3)
            elif self._state == "done":
                canvas.create_oval(3, 3, 27, 27, outline=ACCENT, width=2)
                canvas.create_text(15, 15, text="✓", fill=ACCENT,
                                   font=("Microsoft YaHei UI", 12, "bold"))
            elif self._state == "error":
                canvas.create_oval(3, 3, 27, 27, outline=ERROR, width=2)
                canvas.create_text(15, 14, text="✕", fill=ERROR,
                                   font=("Microsoft YaHei UI", 11, "bold"))
        except tk.TclError:
            pass

    def _tick(self) -> None:
        if self._closed:
            return
        if self._spinning:
            self._angle = (self._angle + 24) % 360
            self._draw_spinner()
        elapsed = time.time() - self._started
        try:
            self.elapsed.configure(
                text=f"已用 {int(elapsed) // 60:02d}:{int(elapsed) % 60:02d}")
        except tk.TclError:
            pass
        self._tick_id = self.after(80, self._tick)

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        self._spinning = False
        if self._tick_id is not None:
            try:
                self.after_cancel(self._tick_id)
            except tk.TclError:
                pass
        try:
            self.destroy()
        except tk.TclError:
            pass
        if self._on_closed:
            try:
                self._on_closed()
            except Exception:  # noqa: BLE001
                pass


def _ago_text(stamp: float) -> str:
    """把时间戳转成「刚刚 / 23 分钟前 / 3 小时前 / 2 天前 / 2026-11-30」。"""
    if not stamp:
        return ""
    delta = time.time() - stamp
    if delta < 90:
        return i18n.t("ago.just")
    if delta < 3600:
        return i18n.t("ago.min", n=int(delta // 60))
    if delta < 86400:
        return i18n.t("ago.hour", n=int(delta // 3600))
    if delta < 86400 * 30:
        return i18n.t("ago.day", n=int(delta // 86400))
    return time.strftime("%Y-%m-%d", time.localtime(stamp))


def _duration_text(seconds: float) -> str:
    """把秒数转成「12 分钟 / 3.4 小时 / 1 天 2 小时」。"""
    seconds = max(0.0, float(seconds or 0))
    if seconds < 60:
        return i18n.t("dur.sec", n=int(seconds))
    if seconds < 3600:
        return i18n.t("dur.min", n=int(seconds // 60))
    hours = seconds / 3600
    if hours < 24:
        return i18n.t("dur.hour", h=f"{hours:.1f}")
    days = int(hours // 24)
    left = int(round(hours - days * 24))
    if not left:
        return i18n.t("dur.day", d=days)
    return i18n.t("dur.dayhour", d=days, l=left)


class _FakeEvent:
    """卡片列表只用来通知「选中变了」，调用方拿到的最简事件对象。"""

    def __init__(self, widget):
        self.widget = widget
        self.type = "<<ListboxSelect>>"


class VersionCardList(tk.Frame):
    """仿 PCL 的版本卡片列表：每条版本一张卡（主标题 + 灰色副标题 + PCL 小标签）。

    外面套一层 Canvas 做滚动。对外接口尽量对齐 Listbox
    （insert / delete / curselection / selection_set / activate / see / configure(state)），
    这样 refresh_versions() 那些老代码一行都不用改。
    """

    def __init__(self, master, on_select=None, on_menu=None):
        super().__init__(master, bg=PANEL, bd=0, highlightthickness=0)
        self.items: list[tuple[str, str, bool]] = []
        self.index = -1
        self._enabled = True
        self._on_select = on_select
        self._on_menu = on_menu

        self.canvas = tk.Canvas(self, bg=PANEL, bd=0, highlightthickness=0, takefocus=0)
        self.canvas.pack(side="left", fill="both", expand=True)
        self.scroll = ttk.Scrollbar(self, orient="vertical", style="ML.Vertical.TScrollbar",
                                    command=self.canvas.yview)
        self.scroll.pack(side="right", fill="y", pady=2)
        self.canvas.configure(yscrollcommand=self.scroll.set)

        self.inner = tk.Frame(self.canvas, bg=PANEL)
        self._window = self.canvas.create_window((0, 0), window=self.inner, anchor="nw")
        self.inner.bind("<Configure>", self._on_inner_configure)
        self.canvas.bind("<Configure>", self._on_canvas_configure)
        self.canvas.bind("<MouseWheel>", self._on_wheel)

    # ---------------------------------------------------------------- 内部
    def _on_inner_configure(self, _event=None) -> None:
        self.canvas.configure(scrollregion=self.canvas.bbox("all"))

    def _on_canvas_configure(self, event) -> None:
        self.canvas.itemconfigure(self._window, width=event.width)

    def _on_wheel(self, event) -> str:
        try:
            self.canvas.yview_scroll(int(-1 * (event.delta / 120)), "units")
        except tk.TclError:
            pass
        return "break"

    @staticmethod
    def _split(text: str) -> tuple[str, str]:
        text = str(text)
        if "    [" not in text:
            return text.strip(), ""
        title, rest = text.split("    [", 1)
        sub = rest.replace("]", "").replace("    · PCL", "  ·  PCL").strip()
        return title.strip(), sub

    def _fire(self) -> None:
        if self._on_select is None:
            return
        try:
            self._on_select(_FakeEvent(self))
        except tk.TclError:
            pass

    def _click(self, index: int) -> None:
        if not self._enabled or index == self.index:
            return
        self.index = index
        self._render()
        self._fire()

    def _bind_children(self, widget, index: int) -> None:
        widget.bind("<Button-1>", lambda _event, i=index: self._click(i))
        widget.bind("<Button-3>", lambda event, i=index: self._right_click(i, event))
        widget.bind("<MouseWheel>", self._on_wheel)
        widget.bind("<Enter>", lambda _event, i=index: self._hover(i, True))
        widget.bind("<Leave>", lambda _event, i=index: self._hover(i, False))
        for child in widget.winfo_children():
            self._bind_children(child, index)

    def _right_click(self, index: int, event) -> None:
        if not self._enabled:
            return
        if index != self.index:
            self._click(index)
        if self._on_menu is not None:
            self._on_menu(index, event)

    def _hover(self, index: int, inside: bool) -> None:
        if not self._enabled or index == self.index:
            return
        if not (0 <= index < len(self._cards)):
            return
        bg = CARD_HOVER if inside else PANEL
        stack = [self._cards[index]]
        while stack:
            widget = stack.pop()
            try:
                if str(widget.cget("bg")) in (PANEL, CARD_HOVER):
                    widget.configure(bg=bg)
            except tk.TclError:
                pass
            stack.extend(widget.winfo_children())

    def _render(self) -> None:
        for child in self.inner.winfo_children():
            child.destroy()
        self._cards: list[tk.Frame] = []
        if not self.items:
            tk.Label(self.inner, text="（还没有安装任何版本）", bg=PANEL, fg=MUTED,
                     font=FONT_SM, anchor="w", padx=12, pady=18).pack(fill="x")
            return
        for index, (title, sub, pcl) in enumerate(self.items):
            self._cards.append(self._make_card(index, title, sub, pcl))

    def _make_card(self, index: int, title: str, sub: str, pcl: bool) -> tk.Frame:
        selected = (index == self.index)
        bg = PANEL_SOFT if selected else PANEL
        card = tk.Frame(self.inner, bg=bg, cursor="hand2" if self._enabled else "arrow")
        card.pack(fill="x", padx=6, pady=3)
        bar = tk.Frame(card, bg=ACCENT if selected else bg, width=3)
        bar.pack(side="left", fill="y")
        box = tk.Frame(card, bg=bg)
        box.pack(side="left", fill="x", expand=True, padx=(10, 6), pady=7)
        color = ACCENT if selected else (TEXT if self._enabled else MUTED)
        tk.Label(box, text=title, bg=bg, fg=color,
                 font=("Microsoft YaHei UI", 10, "bold"), anchor="w",
                 justify="left").pack(fill="x")
        if sub:
            tk.Label(box, text=sub, bg=bg, fg=MUTED, font=("Microsoft YaHei UI", 8),
                     anchor="w", justify="left").pack(fill="x", pady=(2, 0))
        if pcl:
            tk.Label(card, text="PCL", bg=PANEL_SOFT, fg=MUTED,
                     font=("Microsoft YaHei UI", 8, "bold"), padx=6, pady=1).pack(
                side="right", padx=(0, 8))
        self._bind_children(card, index)
        return card

    # ------------------------------------------------------- Listbox 兼容接口
    def configure(self, cnf=None, **kwargs):
        if "state" in kwargs:
            state = kwargs.pop("state")
            self._enabled = (state != "disabled")
            self._render()
        if cnf is not None or kwargs:
            return super().configure(cnf, **kwargs)
        return None

    def insert(self, index, text) -> None:
        title, sub = self._split(text)
        item = (title, sub, "PCL" in sub)
        if index in ("end", tk.END):
            self.items.append(item)
        else:
            self.items.insert(int(index), item)
        self._render()

    def delete(self, first, last=None) -> None:
        self.items.clear()
        self.index = -1
        self._render()

    def get(self, first, last=None):
        """Listbox 兼容：取条目文本（卡片标题）；只给 first 时返回单条字符串。"""
        def _idx(value) -> int:
            if value in ("end", tk.END):
                return len(self.items) - 1
            return int(value)

        if last is None:
            return self.items[_idx(first)][0]
        start, end = _idx(first), _idx(last)
        if end < start:
            return ()
        return tuple(self.items[i][0] for i in range(start, end + 1))

    def set_sub(self, index: int, sub: str) -> None:
        """只换某张卡的副标题，不重建整列（游玩时间要一直刷）。"""
        if not (0 <= int(index) < len(self.items)):
            return
        title, old_sub, pcl = self.items[int(index)]
        if old_sub == sub:
            return
        self.items[int(index)] = (title, sub, pcl)
        if 0 <= int(index) < len(getattr(self, "_cards", [])):
            card = self._cards[int(index)]
            labels = [child for child in card.winfo_children()
                      if isinstance(child, tk.Label) and child.cget("text") == old_sub]
            if labels:
                if sub:
                    labels[0].configure(text=sub)
                else:
                    labels[0].destroy()
                return
        self._render()

    def curselection(self) -> tuple:
        return (self.index,) if 0 <= self.index < len(self.items) else ()

    def selection_set(self, index) -> None:
        self.index = int(index)
        self._render()

    def selection_clear(self, first=None, last=None) -> None:
        self.index = -1
        self._render()

    def activate(self, index) -> None:
        self.index = int(index)

    def see(self, index) -> None:
        count = max(1, len(self.items))
        try:
            self.canvas.yview_moveto(max(0.0, min(1.0, int(index) / count)))
        except tk.TclError:
            pass

    def bind(self, sequence=None, func=None, add=None):
        # 兼容老的 self.version_list.bind("<<ListboxSelect>>", ...) 写法
        if sequence == "<<ListboxSelect>>":
            self._on_select = (lambda _event: func(_FakeEvent(self))) if func else None
            return None
        return super().bind(sequence, func, add)


class Launcher(tk.Tk):
    def __init__(self):
        super().__init__()
        _boot_mark("tk-root")
        self.config_data = Config(APP_DIR)
        _boot_mark("config")
        self._apply_ui_scale()
        _boot_mark("ui-scale")
        i18n.set_language(str(self.config_data.data.get("language") or "zh"))
        use_theme(self.config_data.data.get("theme") or "light")
        self.title(self.window_title_text())
        self.configure(bg=BG)
        self.geometry("1200x800")
        self.minsize(1060, 680)

        # 代理探活 + 下载源信息要连网/读文件，放到首帧之后再做（见 _init_network），
        # 双击后先把窗口摆出来，别让用户盯着空白等网络。
        self._net_ready = False
        self.version_ids: list[str] = []
        self.version_meta: dict[str, dict] = {}
        # 安装页的 redraw 回调：版本列表刷新后通知已打开的安装面板重算「已装 N 个」
        self._install_redraws: list = []
        self.play_version = ""
        self.version_filter = ""
        self.events: queue.Queue = queue.Queue()
        self.cancel_event = threading.Event()
        self.busy = False
        self.game: launch.GameProcess | None = None
        self._game_log_filter: launch.GameLogFilter | None = None
        self.launch_dialog: "LaunchProgressWindow | None" = None
        self._launch_active = False
        self._launch_failed = False
        self._stopping_game = False
        self.last_status = ""
        self._log_history: list[tuple[str, str]] = []
        self.current_page = "launch"
        # 自定义背景图（壁纸）的设置；真正的图片在 _build_launch_page 里的 wallpaper_label 上
        self._load_wallpaper_settings()

        self._build_style()
        _boot_mark("style")
        self._build_ui()
        _boot_mark("ui")
        install_clipboard_bindings(self)
        translate.load_cache(os.path.join(APP_DIR, "cache", "translate.json"))
        _boot_mark("cache")
        # 先让空主窗口绘制出来；版本列表在首帧之后立刻扫（见 _first_refresh），
        # 双击后先看见能点的窗口，再让列表填上。
        self.update_idletasks()
        _boot_mark("painted")
        self._apply_account_label()
        _boot_mark("account")
        self.after(600, self._maybe_show_announce)
        self.log(i18n.t("log.ready"), "muted")
        self.after(60, self._drain)
        _boot_mark("log")
        self.after(0, self._first_refresh)
        self.protocol("WM_DELETE_WINDOW", self.on_close)
        # 代理探活 + 拖放挂载都要几百毫秒，全挪到首帧之后，双击后先看见窗口
        self.after(1, self._init_network)
        self.drop_ready = None
        self.after(120, self._init_dropfiles)
        _boot_mark("drop")
        if getattr(self, "_page_builders", None):
            self.after(120, self._build_pending_pages)
        _boot_mark("startup")
        _boot_mark("ready")
        _boot_dump()

    def _first_refresh(self) -> None:
        """首帧之后第一次扫版本目录，把列表和「发现 N 个版本」一起补上。"""
        try:
            self.refresh_versions()
            _boot_mark("versions")
            if self.version_ids:
                pcl_count = sum(1 for meta in self.version_meta.values() if meta.get("pcl"))
                extra = i18n.t("log.found_pcl", n=pcl_count) if pcl_count else ""
                self.log(i18n.t("log.found", n=len(self.version_ids), extra=extra), "ok")
            else:
                self.log(i18n.t("log.none"), "warn")
        except Exception:  # noqa: BLE001
            self.log("读取已装版本失败：%s" % traceback.format_exc(), "error")
        self._apply_startup_request()

    def _init_network(self) -> None:
        """首帧之后再初始化网络：代理探活（0.2~0.6 秒）和下载源信息都放这儿。"""
        try:
            net.set_proxy(self.config_data.data.get("proxy") or "")
            net.set_bench_cache(self.config_data.data.get("source_bench"))
            self._net_ready = True
            if not net.proxy_active() and net.proxy_fallback_reason():
                self.log(i18n.t("log.proxy_fallback",
                                p=self.config_data.data.get("proxy") or ""), "warn")
        except Exception:  # noqa: BLE001
            self._net_ready = True

    def _ensure_network(self) -> None:
        """万一有代码在首帧之前就要联网，这里兜底把网络初始化补上。"""
        if not self._net_ready:
            self._init_network()

    def _init_dropfiles(self) -> None:
        """首帧之后再挂「把文件拖进窗口」的支持。"""
        try:
            self.drop_ready = dropfiles.accept(self, self.on_drop_mods)
        except Exception:  # noqa: BLE001
            self.drop_ready = None

    def _apply_startup_request(self) -> None:
        """命令行 --version <id> [--launch|--crash]：
        快捷方式双击直接选中（并启动 / 并打开崩溃分析）这个版本。
        """
        argv = sys.argv[1:]
        wanted = ""
        auto_launch = False
        auto_crash = False
        index = 0
        while index < len(argv):
            token = argv[index]
            if token == "--version" and index + 1 < len(argv):
                wanted = argv[index + 1]
                index += 2
                continue
            if token.startswith("--version="):
                wanted = token.split("=", 1)[1]
            elif token == "--launch":
                auto_launch = True
            elif token == "--crash":
                auto_crash = True
            index += 1
        if not wanted or wanted not in self.version_ids:
            return
        position = self.version_ids.index(wanted)
        self.version_list.selection_clear(0, "end")
        self.version_list.selection_set(position)
        self.version_list.activate(position)
        self.version_list.see(position)
        self._show_selected_version()
        self.config_data.save()
        if auto_launch:
            self.after(1500, self.start_game)
        elif auto_crash:
            self.after(800, self.open_crash_dialog)

    def on_drop_mods(self, paths) -> None:
        """主窗口接住拖进来的 jar（进 mods）和 .mrpack（装成独立整合包）。"""
        files = [path for path in (paths or []) if os.path.isfile(path)]
        if not files:
            return
        packs = [path for path in files
                 if modpack.looks_like_pack(path) or modpack.is_zip_pack(path)]
        for path in packs:
            self.install_pack_from_file(path)
        files = [path for path in files if path not in packs]
        if not files:
            return
        try:
            added, replaced, skipped = self.install_mod_files(files, parent=self)
        except Exception as error:  # noqa: BLE001
            self.log(f"拖放添加失败：{error}", "error")
            messagebox.showerror("添加失败", str(error))
            return
        words = []
        if added:
            words.append(f"新装 {len(added)} 个")
        if replaced:
            words.append(f"覆盖 {len(replaced)} 个")
        if skipped:
            words.append(f"跳过 {skipped} 个非 jar")
        text = "、".join(words) if words else "没有 .jar，已跳过"
        self.log("模组添加（拖放）：" + text + " · 在「模组管理」里查看", "ok")
        if packs:
            # 同一次拖放里已经装了整合包，剩下的非 jar 只记日志，别再弹框打断安装
            return
        if not added and not replaced:
            messagebox.showinfo("添加模组", "拖进来的文件里没有可用的 .jar（或者同名选了不覆盖）。")
            return
        messagebox.showinfo(
            "已添加模组",
            "已把模组放进 mods 文件夹：\n\n"
            + "\n".join("· " + name for name in (added + replaced)[:10])
            + ("\n……" if len(added) + len(replaced) > 10 else "")
            + "\n\n重启游戏生效；要单独启停某个模组，点「模组管理」。")

    # ------------------------------------------------------------------ 样式
    def _build_style(self) -> None:
        style = ttk.Style(self)
        try:
            style.theme_use("clam")
        except tk.TclError:
            pass
        style.configure("ML.TCombobox", fieldbackground=PANEL_SOFT, background=PANEL_SOFT,
                        foreground=TEXT, arrowcolor=ACCENT, bordercolor=LINE,
                        lightcolor=LINE, darkcolor=LINE, padding=4)
        style.map("ML.TCombobox", fieldbackground=[("readonly", PANEL_SOFT)],
                  foreground=[("readonly", TEXT)])
        style.configure("ML.Horizontal.TProgressbar", troughcolor=PANEL_SOFT,
                        background=ACCENT, bordercolor=PANEL_SOFT,
                        lightcolor=ACCENT, darkcolor=ACCENT)
        style.configure("ML.Vertical.TScrollbar", background=LINE, troughcolor=PANEL,
                        bordercolor=PANEL, arrowcolor=MUTED, relief="flat", arrowsize=12)
        style.map("ML.Vertical.TScrollbar", background=[("active", ACCENT)])
        # 背景图的「压暗 / 虚化」滑块：tk.Scale 的滑块颜色改不了，看起来是一条淡灰带，
        # 换成 ttk.Scale（clam 主题下滑块用 background 色，槽用 troughcolor 色）。
        style.configure("ML.Horizontal.TScale", background=ACCENT, troughcolor=LINE,
                        bordercolor=LINE, lightcolor=ACCENT, darkcolor=ACCENT,
                        sliderlength=18, sliderrelief="flat", borderwidth=0)
        style.map("ML.Horizontal.TScale", background=[("active", ACCENT_DARK)])
        style.configure("ML.Treeview", background=PANEL_SOFT, fieldbackground=PANEL_SOFT,
                        foreground=TEXT, borderwidth=0, relief="flat", rowheight=38,
                        font=FONT_SM, bordercolor=LINE, lightcolor=LINE, darkcolor=LINE)
        style.configure("ML.Treeview.Heading", background=PANEL, foreground=MUTED,
                        relief="flat", font=FONT_SM, bordercolor=LINE,
                        lightcolor=LINE, darkcolor=LINE)
        style.map("ML.Treeview", background=[("selected", ACCENT)],
                  foreground=[("selected", ACCENT_FG)])
        style.map("ML.Treeview.Heading", background=[("active", PANEL)])
        # 下拉框弹出的列表默认是系统灰白，这里跟着主题走
        self.option_add("*TCombobox*Listbox.background", PANEL_SOFT)
        self.option_add("*TCombobox*Listbox.foreground", TEXT)
        self.option_add("*TCombobox*Listbox.selectBackground", ACCENT)
        self.option_add("*TCombobox*Listbox.selectForeground", ACCENT_FG)
        self.option_add("*TCombobox*Listbox.borderWidth", 0)

    # ------------------------------------------------------------------ 基础控件
    def _label(self, parent, text, font=FONT, fg=None, bg=None, **kwargs):
        return tk.Label(parent, text=text, font=font,
                        fg=TEXT if fg is None else fg,
                        bg=BG if bg is None else bg, **kwargs)

    def _button(self, parent, text, command, kind="normal", width=None, **kwargs):
        if kind == "primary":
            bg, fg, active = ACCENT, ACCENT_FG, ACCENT_DARK
        elif kind == "ghost":
            bg, fg, active = PANEL_SOFT, TEXT, LINE
        elif kind == "danger":
            bg, fg, active = PANEL_SOFT, ERROR, LINE
        else:
            bg, fg, active = PANEL_SOFT, TEXT, LINE
        options = dict(font=FONT, bg=bg, fg=fg, activebackground=active,
                       activeforeground=fg, disabledforeground=MUTED,
                       relief="flat", bd=0, highlightthickness=0, cursor="hand2",
                       padx=14, pady=7)
        if width:
            options["width"] = width
        options.update(kwargs)
        btn = tk.Button(parent, text=text, command=command, **options)
        if kind == "primary":
            # 经典 tk.Button 没有 -disabledbackground：禁用时手动把亮绿底换成灰底，
            # 否则灰字配绿底看起来还像能点。拦截 configure/config 的 state 变化。
            normal_bg = options.get("bg", bg)
            disabled_bg = PANEL_SOFT
            original_configure = btn.configure

            def sync_disabled_bg(state: str) -> None:
                try:
                    # 注意：必须走原始 configure；tk.call(path, "-background", ..) 会把
                    # "-background" 当成子命令报错（bad option），且异常会被静默吞掉
                    original_configure(
                        background=disabled_bg if state == "disabled" else normal_bg)
                except tk.TclError:
                    pass

            def configure_wrapper(cnf=None, **kw):
                if cnf is not None and isinstance(cnf, dict):
                    new_state = cnf.get("state")
                else:
                    new_state = kw.get("state")
                if cnf is not None:
                    result = original_configure(cnf, **kw)
                else:
                    result = original_configure(**kw)
                if new_state is not None:
                    sync_disabled_bg(str(new_state))
                return result

            btn.configure = configure_wrapper
            btn.config = configure_wrapper
            if options.get("state") == "disabled":
                sync_disabled_bg("disabled")
        return btn

    def _entry(self, parent, textvariable, width=None, **kwargs):
        options = dict(textvariable=textvariable, font=FONT_SM, bg=PANEL_SOFT, fg=TEXT,
                       insertbackground=TEXT, relief="flat", bd=0, highlightthickness=1,
                       highlightbackground=LINE, highlightcolor=ACCENT, width=width or 18)
        options.update(kwargs)
        return tk.Entry(parent, **options)

    def _card(self, parent, **kwargs):
        options = dict(bg=PANEL, bd=0, highlightthickness=0)
        options.update(kwargs)
        return tk.Frame(parent, **options)

    def _make_scroll_host(self, page, padx=22, pady=(6, 18)):
        """页面内容区的滚动容器：返回 (外框, 内容框)，窗口矮的时候能滚。"""
        body = tk.Frame(page, bg=BG)
        body.grid(row=1, column=0, sticky="nsew", padx=padx, pady=pady)
        body.grid_columnconfigure(0, weight=1)
        body.grid_rowconfigure(0, weight=1)
        canvas = tk.Canvas(body, bg=BG, bd=0, highlightthickness=0)
        canvas.grid(row=0, column=0, sticky="nsew")
        scroll = ttk.Scrollbar(body, orient="vertical", style="ML.Vertical.TScrollbar",
                               command=canvas.yview)
        scroll.grid(row=0, column=1, sticky="ns")
        canvas.configure(yscrollcommand=scroll.set)
        holder = tk.Frame(canvas, bg=BG)
        window = canvas.create_window((0, 0), window=holder, anchor="nw")
        holder.bind("<Configure>", lambda _event: canvas.configure(
            scrollregion=canvas.bbox("all")))
        canvas.bind("<Configure>", lambda event: canvas.itemconfigure(window, width=event.width))
        if not hasattr(self, "_scroll_canvases"):
            self._scroll_canvases = []
        self._scroll_canvases.append(canvas)
        return body, holder

    def _bind_wheel_tree(self, widget) -> None:
        canvases = getattr(self, "_scroll_canvases", [])
        if not canvases:
            return
        canvas = canvases[-1]

        def wheel(event):
            try:
                canvas.yview_scroll(int(-1 * (event.delta / 120)), "units")
            except tk.TclError:
                pass
            return "break"

        def walk(node):
            node.bind("<MouseWheel>", wheel)
            for child in node.winfo_children():
                walk(child)

        walk(widget)

    def _section_title(self, parent, text, pady=(16, 10)):
        self._label(parent, text, font=("Microsoft YaHei UI", 12, "bold"),
                    bg=PANEL).pack(anchor="w", padx=18, pady=pady)

    def _page_head(self, parent, title, subtitle=""):
        head = tk.Frame(parent, bg=BG)
        head.grid(row=0, column=0, columnspan=2, sticky="ew", padx=22, pady=(18, 4))
        self._label(head, title, font=("Microsoft YaHei UI", 16, "bold"), bg=BG).pack(side="left")
        if subtitle:
            self._label(head, subtitle, font=FONT_SM, fg=MUTED, bg=BG).pack(
                side="left", padx=(10, 0))
        return head

    def _nav_item(self, parent, key, icon, text):
        item = tk.Frame(parent, bg=SIDEBAR, cursor="hand2")
        item.pack(fill="x", padx=10, pady=2)
        bar = tk.Frame(item, bg=SIDEBAR, width=3)
        bar.pack(side="left", fill="y")
        label = tk.Label(item, text=f" {icon}   {text}", bg=SIDEBAR, fg=TEXT,
                         font=("Microsoft YaHei UI", 10, "bold"), anchor="w",
                         padx=12, pady=9, cursor="hand2")
        label.pack(side="left", fill="x", expand=True)
        item.accent_bar = bar
        item.text_label = label
        for widget in (item, bar, label):
            widget.bind("<Button-1>", lambda _event, name=key: self._show_page(name))
            widget.bind("<Enter>", lambda _event, frame=item: self._hover_nav(frame, True))
            widget.bind("<Leave>", lambda _event, frame=item: self._hover_nav(frame, False))
        return item

    def _hover_nav(self, item, inside: bool) -> None:
        if item is self.nav_buttons.get(self.current_page):
            return
        for widget in (item, item.text_label):
            color = self._pt_color(widget, 14 if inside else 0) or (NAV_HOVER if inside else SIDEBAR)
            try:
                widget.configure(bg=color)
            except tk.TclError:
                pass

    def _ensure_page(self, key: str) -> bool:
        """需要某个页面时才真正把它建出来（首帧只建启动页）。"""
        if key in self.pages:
            return True
        builders = getattr(self, "_page_builders", None) or {}
        builder = builders.pop(key, None)
        if builder is None:
            return False
        page = builder(self.page_host)
        page.grid(row=0, column=0, sticky="nsew")
        page.grid_remove()
        self.pages[key] = page
        return True

    def _build_pending_pages(self) -> None:
        """首帧之后再逐页补建，每建一页让出一次事件循环，避免界面卡一下。"""
        builders = getattr(self, "_page_builders", None) or {}
        if not builders:
            return
        key = next(iter(builders))
        try:
            self._ensure_page(key)
        except Exception:
            builders.pop(key, None)
            try:
                self.log("页面 %s 构建失败：%s" % (key, traceback.format_exc()), "error")
            except Exception:
                pass
        if getattr(self, "_page_builders", None):
            self.after(30, self._build_pending_pages)

    def _show_page(self, key: str) -> None:
        if key not in self.pages and not self._ensure_page(key):
            return
        if key == "version":
            self._refresh_version_page()
        elif key == "online":
            self._refresh_servers()
        self.current_page = key
        for name, page in self.pages.items():
            if name == key:
                page.grid(row=0, column=0, sticky="nsew")
            else:
                page.grid_remove()
        for name, item in self.nav_buttons.items():
            active = name == key
            bg = NAV_ACTIVE if active else SIDEBAR
            item.configure(bg=bg)
            item.text_label.configure(bg=bg, fg=ACCENT if active else TEXT)
            item.accent_bar.configure(bg=ACCENT if active else bg)
        # 切页之后页面尺寸/mapped 状态都变了，壁纸要按新位置重裁一次
        if getattr(self, "wallpaper_path", ""):
            self.after(60, self._refresh_wallpaper)

    def _action_card(self, parent, title, desc, command, wraplength=380):
        """下载页那种大卡片：标题 + 说明 + 箭头，鼠标划过变色。"""
        card = tk.Frame(parent, bg=PANEL, cursor="hand2")
        pad = tk.Frame(card, bg=PANEL)
        pad.pack(fill="both", expand=True, padx=16, pady=14)
        title_label = self._label(pad, title, font=("Microsoft YaHei UI", 11, "bold"), bg=PANEL)
        title_label.pack(anchor="w")
        desc_label = self._label(pad, desc, font=FONT_SM, fg=MUTED, bg=PANEL,
                                 wraplength=wraplength, justify="left")
        desc_label.pack(anchor="w", pady=(6, 0))
        arrow = self._label(pad, "→", font=("Microsoft YaHei UI", 13), fg=MUTED, bg=PANEL)
        arrow.pack(anchor="e")

        def enter(_event=None):
            for widget in (card, pad):
                widget.configure(bg=self._pt_color(widget, 14) or CARD_HOVER)

        def leave(_event=None):
            for widget in (card, pad):
                widget.configure(bg=self._pt_color(widget) or PANEL)

        def click(_event=None):
            command()

        for widget in (card, pad, title_label, desc_label, arrow):
            widget.bind("<Button-1>", click)
            widget.bind("<Enter>", enter)
            widget.bind("<Leave>", leave)
        return card

    # ------------------------------------------------------------------ 布局
    def _build_ui(self) -> None:
        # 重建界面时把壁纸相关的登记表清空（旧控件已销毁，留着会越攒越多）
        self._wallpaper_views = []
        self._wallpaper_photos = {}
        self._pt_orig = {}
        self._pt_orig_fg = {}
        # 弹窗（公告 / 模组 / 存档 / 整合包）一冒出来也透底：Toplevel 一 Map 就处理一次
        if not getattr(self, "_map_hook", False):
            self._map_hook = True
            try:
                self.bind_all("<Map>", self._on_window_map, add="+")
            except tk.TclError:
                pass
            try:
                self.after(1200, self._poll_dialogs)
            except tk.TclError:
                pass
        self.grid_columnconfigure(0, weight=0, minsize=214)
        self.grid_columnconfigure(1, weight=1)
        self.grid_rowconfigure(0, weight=1)
        self.grid_rowconfigure(1, weight=0)
        self.grid_rowconfigure(2, weight=0)
        self.log_open = True
        self._scroll_canvases: list[tk.Canvas] = []
        # 自定义背景图：每个「要透出壁纸」的容器都登记进来（侧栏、各页面、启动页右列），
        # 壁纸变化或窗口尺寸变化时统一按「容器在窗口里的位置」从整窗大图里裁一块贴上去，
        # 这样各块拼起来是同一张连续的图，而不是每块各显示一个中心裁切。
        self._wallpaper_views: list = []
        self._wallpaper_photos: dict = {}
        self._wallpaper_full = None
        self._wallpaper_full_key = None
        if not hasattr(self, "current_page"):
            self.current_page = "launch"

        # ---------------------------------------------------------- 左侧导航
        side = tk.Frame(self, bg=SIDEBAR, width=214)
        side.grid(row=0, column=0, rowspan=3, sticky="nsw")
        side.grid_propagate(False)
        side.grid_columnconfigure(0, weight=1)
        side.grid_rowconfigure(1, weight=1)
        # 侧栏最底层铺壁纸（导航项下方那一大片空白就能看见图）
        side_wall = self._wallpaper_view(side, SIDEBAR)
        side_wall.grid(row=0, column=0, rowspan=3, sticky="nsew")
        side_wall.lower()

        brand = tk.Frame(side, bg=SIDEBAR)
        brand.grid(row=0, column=0, sticky="ew", padx=18, pady=(20, 14))
        logo = tk.Canvas(brand, width=38, height=38, bg=SIDEBAR, highlightthickness=0)
        logo.pack(side="left")
        logo.create_rectangle(0, 0, 38, 38, fill=ACCENT, outline="")
        for x1, y1 in ((7, 7), (23, 7), (7, 23), (23, 23)):
            logo.create_rectangle(x1, y1, x1 + 8, y1 + 8, fill=ACCENT_FG, outline="")
        titles = tk.Frame(brand, bg=SIDEBAR)
        titles.pack(side="left", padx=10)
        self._label(titles, "MineLight", font=("Microsoft YaHei UI", 14, "bold"),
                    bg=SIDEBAR).pack(anchor="w")
        self._label(titles, f"v{ML_VERSION}", font=("Microsoft YaHei UI", 8), fg=MUTED,
                    bg=SIDEBAR).pack(anchor="w")

        self.nav_buttons: dict[str, tk.Frame] = {}
        nav_box = tk.Frame(side, bg=SIDEBAR)
        nav_box.grid(row=1, column=0, sticky="new")
        for key, icon, text in (("launch", "▶", i18n.t("nav.launch")),
                                ("version", "▤", i18n.t("nav.version")),
                                ("download", "↓", i18n.t("nav.download")),
                                ("online", "⇄", i18n.t("nav.online")),
                                ("settings", "⚙", i18n.t("nav.settings")),
                                ("about", "ⓘ", i18n.t("nav.about"))):
            self.nav_buttons[key] = self._nav_item(nav_box, key, icon, text)

        account_box = tk.Frame(side, bg=SIDEBAR)
        account_box.grid(row=2, column=0, sticky="ew", padx=16, pady=14)
        self.account_label = self._label(account_box, "", font=FONT_SM, fg=MUTED, bg=SIDEBAR,
                                         wraplength=172, justify="left")
        self.account_label.pack(anchor="w")
        self.account_button = self._button(account_box, i18n.t("account.switch"),
                                           self.open_account_dialog,
                                           kind="ghost", pady=4)
        self.account_button.pack(anchor="w", pady=(6, 0))
        _boot_mark("ui-nav")

        # ---------------------------------------------------------- 页面容器
        host = tk.Frame(self, bg=BG)
        host.grid(row=0, column=1, sticky="nsew")
        host.grid_rowconfigure(0, weight=1)
        host.grid_columnconfigure(0, weight=1)
        self.page_host = host

        self.pages = {"launch": self._build_launch_page(host)}
        _boot_mark("ui-launch-page")
        # 其余页面首帧显示后再慢慢建：版本页一份就 900 多行控件，六页一次性建完
        # 会让双击后多等一秒多才看见窗口。切到哪页就把哪页补上，剩下的一次建一页。
        self._page_builders = {
            "version": self._build_version_page,
            "download": self._build_download_page,
            "online": self._build_online_page,
            "settings": self._build_settings_page,
            "about": self._build_about_page,
        }
        for page in self.pages.values():
            page.grid(row=0, column=0, sticky="nsew")
            page.grid_remove()

        # ---------------------------------------------------------- 日志抽屉
        self.log_panel = tk.Frame(self, bg=PANEL, height=128)
        self.log_panel.grid(row=1, column=1, sticky="ew")
        self.log_panel.pack_propagate(False)
        log_head = tk.Frame(self.log_panel, bg=PANEL)
        log_head.pack(fill="x", padx=14, pady=(8, 4))
        self._label(log_head, i18n.t("log.title"), font=FONT_BOLD, bg=PANEL).pack(side="left")
        self._button(log_head, i18n.t("launch.clear_log"), self.clear_log,
                     kind="ghost", padx=10, pady=2).pack(side="right")
        log_wrap = tk.Frame(self.log_panel, bg=PANEL)
        log_wrap.pack(fill="both", expand=True, padx=14, pady=(0, 10))
        self.log_text = tk.Text(log_wrap, bg=LOG_BG, fg=TEXT, font=("Consolas", 9),
                                relief="flat", bd=0, highlightthickness=0, wrap="word",
                                insertbackground=TEXT, state="disabled")
        self.log_text.pack(side="left", fill="both", expand=True)
        log_scroll = ttk.Scrollbar(log_wrap, orient="vertical", style="ML.Vertical.TScrollbar",
                                   command=self.log_text.yview)
        log_scroll.pack(side="right", fill="y")
        self.log_text.configure(yscrollcommand=log_scroll.set)
        self.log_text.tag_configure("info", foreground=TEXT)
        self.log_text.tag_configure("muted", foreground=MUTED)
        self.log_text.tag_configure("ok", foreground=ACCENT)
        self.log_text.tag_configure("warn", foreground=WARN)
        self.log_text.tag_configure("error", foreground=ERROR)
        for line, tag in getattr(self, "_log_history", []):
            self.log_text.configure(state="normal")
            self.log_text.insert("end", line + "\n", tag)
        self.log_text.configure(state="disabled")
        self.log_text.see("end")
        _boot_mark("ui-log-panel")

        # ---------------------------------------------------------- 状态栏
        status = tk.Frame(self, bg=PANEL, height=36)
        status.grid(row=2, column=1, sticky="ew")
        status.pack_propagate(False)
        self.status_label = self._label(status, i18n.t("launch.ready"), font=FONT_SM,
                                        fg=MUTED, bg=PANEL)
        self.status_label.pack(side="left", padx=14)
        self.progress = ttk.Progressbar(status, style="ML.Horizontal.TProgressbar",
                                        mode="determinate", maximum=1000)
        self.progress.pack(side="left", fill="x", expand=True, padx=10)
        self.log_toggle = self._button(status, i18n.t("launch.hide_log"), self.toggle_log,
                                       kind="ghost",
                                       padx=10, pady=2)
        self.log_toggle.pack(side="right", padx=10)

        # 窗口尺寸一变（拖动 / 最大化 / 改缩放），壁纸要按新尺寸重裁；攒 220ms 一起做
        self.bind("<Configure>", self._on_wallpaper_resize)

        self._show_page(self.current_page)

    # ------------------------------------------------------------ 启动游戏页
    def _build_launch_page(self, parent) -> tk.Frame:
        page = tk.Frame(parent, bg=BG)
        page.grid_columnconfigure(0, weight=0)
        page.grid_columnconfigure(1, weight=1)
        page.grid_rowconfigure(1, weight=1)
        self._page_head(page, i18n.t("launch.title"), i18n.t("launch.sub"))

        left = tk.Frame(page, bg=PANEL, width=352)
        left.grid(row=1, column=0, sticky="nsw", padx=(22, 0), pady=(6, 18))
        left.grid_propagate(False)
        left.grid_rowconfigure(2, weight=1)
        left.grid_columnconfigure(0, weight=1)
        lhead = tk.Frame(left, bg=PANEL)
        lhead.grid(row=0, column=0, sticky="ew", padx=14, pady=(12, 4))
        self._label(lhead, i18n.t("launch.versions"), font=FONT_BOLD,
                    bg=PANEL).pack(side="left")
        self.vfilter_label = self._label(lhead, i18n.t("launch.isolation"),
                                         font=("Microsoft YaHei UI", 8),
                                         fg=MUTED, bg=PANEL)
        self.vfilter_label.pack(side="right")

        vsearch = tk.Frame(left, bg=PANEL_SOFT)
        vsearch.grid(row=1, column=0, sticky="ew", padx=12, pady=(0, 6))
        self._label(vsearch, "🔍", font=("Microsoft YaHei UI", 8), fg=MUTED,
                    bg=PANEL_SOFT).pack(side="left", padx=(8, 2))
        self.vfilter_entry = tk.Entry(vsearch, bd=0, relief="flat", bg=PANEL_SOFT,
                                      fg=TEXT, insertbackground=TEXT,
                                      font=("Microsoft YaHei UI", 9))
        self.vfilter_entry.pack(side="left", fill="x", expand=True, ipady=4, pady=3)
        self.vfilter_entry.bind("<KeyRelease>", self._on_version_filter)
        self.vfilter_entry.bind("<Escape>", lambda _e: self._clear_version_filter())
        self.vfilter_clear = self._label(vsearch, "✕", font=("Microsoft YaHei UI", 8),
                                         fg=MUTED, bg=PANEL_SOFT)
        self.vfilter_clear.pack(side="right", padx=(2, 8))
        self.vfilter_clear.bind("<Button-1>", lambda _e: self._clear_version_filter())

        self.version_list = VersionCardList(
            left, on_select=lambda _event: self._show_selected_version(),
            on_menu=self._version_menu)
        self.version_list.grid(row=2, column=0, sticky="nsew", padx=8, pady=(2, 6))
        left_actions = tk.Frame(left, bg=PANEL)
        left_actions.grid(row=3, column=0, sticky="ew", padx=10, pady=(0, 10))
        self.install_button = self._button(left_actions, i18n.t("launch.install"),
                                           self.open_install_dialog, kind="primary")
        self.install_button.pack(side="left", fill="x", expand=True)
        self._button(left_actions, i18n.t("launch.refresh"),
                     self.refresh_versions, kind="ghost").pack(
            side="left", padx=(8, 0))

        right = tk.Frame(page, bg=BG)
        right.grid(row=1, column=1, sticky="nsew", padx=(16, 22), pady=(6, 18))
        right.grid_columnconfigure(0, weight=1)
        right.grid_rowconfigure(2, weight=1)

        # 自定义背景图：先建一个跨满右列所有行的 Label 当「壁纸」，后面的卡片都建在它上面
        # （Tk 里同一格里后建的控件盖在上面）。用 grid 而不是 place：同一 master 上
        # 混用 place 和 grid 会被 Tk 拒绝，壁纸标签会一直停在 1x1 不显示。
        # 没设壁纸时它就是一块 BG 色，界面和以前一模一样。
        self.wallpaper_label = self._wallpaper_view(right, BG)
        self.wallpaper_label.grid(row=0, column=0, rowspan=4, sticky="nsew")
        self.wallpaper_label.lower()

        card = tk.Frame(right, bg=PANEL)
        card.grid(row=0, column=0, sticky="ew")
        inner = tk.Frame(card, bg=PANEL)
        inner.pack(fill="x", padx=18, pady=(16, 16))
        self.version_name = self._label(inner, "未选择版本", font=FONT_TITLE, bg=PANEL)
        self.version_name.pack(anchor="w")
        self.version_detail = self._label(inner, "在左边选一个版本，或点「安装新版本」。",
                                          font=FONT_SM, fg=MUTED, bg=PANEL,
                                          wraplength=560, justify="left")
        self.version_detail.pack(anchor="w", pady=(6, 0))
        self.update_hint = tk.Label(card, text="", font=("Microsoft YaHei UI", 9, "bold"),
                                    fg=ACCENT_FG, bg=ACCENT, anchor="w", padx=10, pady=7,
                                    cursor="hand2")

        quick = tk.Frame(right, bg=PANEL)
        quick.grid(row=1, column=0, sticky="ew", pady=(12, 0))
        self._label(quick, i18n.t("launch.quick"), font=FONT_BOLD,
                    bg=PANEL).pack(anchor="w", padx=18,
                                                                   pady=(12, 8))
        quick_row = tk.Frame(quick, bg=PANEL)
        quick_row.pack(fill="x", padx=14, pady=(0, 14))
        delete_text = i18n.t("quick.delete")
        actions = ((i18n.t("quick.version"), lambda: self._show_page("version")),
                   (i18n.t("quick.mods"), self.open_mods_dialog),
                   (i18n.t("quick.pack"), self.open_pack_search_dialog),
                   (i18n.t("quick.folder"), self.open_game_folder),
                   (i18n.t("quick.stop"), self.stop_game),
                   (delete_text, self.delete_version))
        for row_index, chunk in enumerate((actions[:3], actions[3:])):
            line = tk.Frame(quick_row, bg=PANEL)
            line.pack(fill="x", pady=(0, 4))
            for text, command in chunk:
                kind = "danger" if text == delete_text else "ghost"
                button = self._button(line, text, command, kind=kind, padx=12)
                button.pack(side="left", padx=3)
                if text == delete_text:
                    self.delete_button = button
                elif text == i18n.t("quick.folder"):
                    self.open_folder_button = button
                elif text == i18n.t("quick.stop"):
                    self.stop_button = button

        # 提示条也做成卡片：有壁纸时能浮在图上，不会露出 BG 色方块
        tip_card = tk.Frame(right, bg=PANEL)
        tip_card.grid(row=2, column=0, sticky="nw", pady=(16, 0))
        self._label(tip_card, i18n.t("tip.drag"),
                    font=FONT_SM, fg=MUTED, bg=PANEL, wraplength=470,
                    justify="left").pack(padx=14, pady=10)

        launch_bar = tk.Frame(right, bg=PANEL)
        launch_bar.grid(row=3, column=0, sticky="sew", pady=(12, 0))
        self.launch_button = self._button(launch_bar, i18n.t("launch.run"), self.start_game,
                                          kind="primary")
        self.launch_button.configure(font=("Microsoft YaHei UI", 15, "bold"), pady=14)
        self.launch_button.pack(fill="x", padx=10, pady=10)
        # 页面自己也铺一层壁纸（卡片之间的空隙、页面边距能看到图）
        self._page_wallpaper(page)
        # 首帧后再画壁纸：刚建出来时右列还没尺寸，等布局算完再裁图
        self.after(150, self._refresh_wallpaper)
        return page

    # ---------------------------------------------------------- 自定义背景图
    def _load_wallpaper_settings(self) -> None:
        """从 config 取壁纸设置。文件已经不在了就当没设，免得每次启动都弹错误。"""
        cfg = self.config_data.data.get("wallpaper") or {}
        path = str(cfg.get("path") or "")
        self.wallpaper_path = path if path and os.path.isfile(path) else ""
        try:
            self.wallpaper_dim = max(0, min(85, int(cfg.get("dim", 38))))
        except (TypeError, ValueError):
            self.wallpaper_dim = 38
        try:
            self.wallpaper_blur = max(0, min(24, int(cfg.get("blur", 6))))
        except (TypeError, ValueError):
            self.wallpaper_blur = 6
        self._wallpaper_photo = None
        self._wallpaper_key = None
        self._wallpaper_err = ""

    def _save_wallpaper_config(self) -> None:
        cfg = dict(self.config_data.data.get("wallpaper") or {})
        cfg.update({"path": self.wallpaper_path, "dim": self.wallpaper_dim,
                    "blur": self.wallpaper_blur})
        self.config_data.data["wallpaper"] = cfg
        self.config_data.save()

    def _on_wallpaper_resize(self, _event=None) -> None:
        """窗口拖动/缩放：右列尺寸变了，等手停下来再重裁图（别边拖边算，会卡）。"""
        job = getattr(self, "_wallpaper_job", None)
        if job:
            try:
                self.after_cancel(job)
            except (tk.TclError, ValueError):
                pass
        self._wallpaper_job = self.after(220, self._refresh_wallpaper)

    def _wallpaper_view(self, parent, bg=None) -> tk.Label:
        """建一个「铺满容器、底下贴壁纸」的 Label，并登记进壁纸视图表。

        每个容器只显示整窗壁纸里属于自己那一块，所以侧栏 + 各页面拼起来是同一张连续的图。
        """
        fill = bg if bg else BG
        label = tk.Label(parent, bd=0, highlightthickness=0, bg=fill)
        if not hasattr(self, "_wallpaper_views") or not isinstance(self._wallpaper_views, list):
            self._wallpaper_views = []
        self._wallpaper_views.append((label, fill))
        return label

    # ---------------------------------------------------------------- 面板透底
    # Tk 的控件背景只有「纯色」和「图片」两种，Frame 连图片都不支持，所以没法真的做半透明。
    # 这里的做法：把所有原本是面板底色（白 / 浅灰 / 侧栏色）的控件，逐个换成「它背后那块
    # 壁纸的平均颜色」。等于给每个面板刷了一层从壁纸上取的色，看上去就像面板是磨砂玻璃。

    def _passthrough_colors(self) -> set:
        """当前主题里算「面板底色」的 RGB，只有这些底色会被透底（强调色按钮保持原样）。"""
        colors = set()
        for color in (BG, PANEL, PANEL_SOFT, SIDEBAR, LINE):
            try:
                colors.add(tuple(int(c) // 257 for c in self.winfo_rgb(color)))
            except (tk.TclError, ValueError):
                continue
        return colors

    def _passthrough_walk(self, widget, handler) -> None:
        """递归所有非 ttk 子控件；ttk 的颜色归样式管，改 -bg 没意义。"""
        try:
            children = widget.winfo_children()
        except tk.TclError:
            return
        for child in children:
            try:
                cls = child.winfo_class()
            except tk.TclError:
                continue
            # Text 是普通 tk 控件（类名也以 T 开头），ttk 才需要跳过
            if cls == "Text" or not cls.startswith("T"):
                try:
                    handler(child)
                except tk.TclError:
                    pass
            self._passthrough_walk(child, handler)

    def _panel_rgb(self):
        try:
            return tuple(int(c) // 257 for c in self.winfo_rgb(PANEL))
        except (tk.TclError, ValueError):
            return (255, 255, 255)

    def _tone_wallpaper(self, image):
        """给整窗壁纸盖一层半透明的面板色。

        这就是「壁纸在玻璃后面」的效果：图还在、还是原来那张，只是被主题色压淡了一层。
        好处是面板块刷的色和它旁边的图来自同一张处理过的图，不会一块深一块浅。
        """
        try:
            from PIL import Image
            veil = Image.new("RGB", image.size, self._panel_rgb())
            return Image.blend(image.convert("RGB"), veil, 0.06)
        except Exception:  # noqa: BLE001
            return image

    def _pt_is_dark(self) -> bool:
        """当前是不是深色主题（看 PANEL 的亮度，比记状态可靠）。"""
        try:
            r, g, b = (int(c) // 257 for c in self.winfo_rgb(PANEL))
        except (tk.TclError, ValueError):
            return True
        return (0.299 * r + 0.587 * g + 0.114 * b) < 128

    def _pt_fit(self, rgb):
        """把面板色限制在「能和文字拉开对比」的亮度区间里。

        浅色主题用深色字，面板不能太暗；深色主题用白字，面板不能太亮。
        不这么做的话，一张夜景/雪景就能把整个界面的字吃掉。
        """
        lum = 0.299 * rgb[0] + 0.587 * rgb[1] + 0.114 * rgb[2]
        low, high = (10, 100) if self._pt_is_dark() else (104, 250)
        if lum <= 0.5:
            return (low, low, low)
        if lum < low:
            k = low / lum
        elif lum > high:
            k = high / lum
        else:
            return tuple(int(c) for c in rgb)
        return tuple(max(0, min(255, int(c * k))) for c in rgb)

    def _pt_sample(self, widget):
        """控件背后那块壁纸的平均色。在缩略图上取，块与块之间过渡平滑，也比逐块裁剪快。"""
        thumb = getattr(self, "_wallpaper_thumb", None)
        if thumb is None:
            return None
        try:
            x = widget.winfo_rootx() - self.winfo_rootx()
            y = widget.winfo_rooty() - self.winfo_rooty()
            w, h = widget.winfo_width(), widget.winfo_height()
            win_w, win_h = self.winfo_width(), self.winfo_height()
        except tk.TclError:
            return None
        if w <= 1 or h <= 1 or win_w <= 1 or win_h <= 1:
            return None
        tw, th = thumb.size
        tx1 = max(0, min(tw - 1, int(x / win_w * tw)))
        ty1 = max(0, min(th - 1, int(y / win_h * th)))
        tx2 = max(tx1 + 1, min(tw, int((x + w) / win_w * tw)))
        ty2 = max(ty1 + 1, min(th, int((y + h) / win_h * th)))
        try:
            return thumb.crop((tx1, ty1, tx2, ty2)).resize((1, 1)).getpixel((0, 0))[:3]
        except Exception:  # noqa: BLE001
            return None

    def _pt_color(self, widget, delta: int = 0) -> str:
        """面板色和壁纸色混成「半透明」的颜色；delta 用来做 hover 的提亮。"""
        cache = getattr(self, "_pt_orig", None)
        if not cache:
            return ""
        base = cache.get(widget)
        if not base:
            return ""
        sample = self._pt_sample(widget)
        if sample is None:
            return ""
        try:
            base_rgb = tuple(int(c) // 257 for c in self.winfo_rgb(base))
        except (tk.TclError, ValueError):
            return ""
        mixed = [sample[i] * 0.93 + base_rgb[i] * 0.07 for i in range(3)]
        mixed = self._pt_fit(mixed)
        if delta:
            mixed = [c + delta for c in mixed]
        return "#%02x%02x%02x" % tuple(max(0, min(255, int(c))) for c in mixed)

    @staticmethod
    def _pt_tint_text(rgb, target_lum: float) -> str:
        """把文字色按比例缩放到指定亮度，色相不变（灰字压深 / 提亮用）。"""
        lum = 0.299 * rgb[0] + 0.587 * rgb[1] + 0.114 * rgb[2]
        k = 1.0 if lum <= 1 else target_lum / lum
        out = [max(0, min(255, int(c * k))) for c in rgb]
        return "#%02x%02x%02x" % tuple(out)

    def _passthrough_apply(self, full, origin_x, origin_y, win_w, win_h, root=None) -> None:
        try:
            thumb_w = max(1, int(round(180 * win_w / max(1, win_h))))
            self._wallpaper_thumb = full.resize((thumb_w, 180))
        except Exception:  # noqa: BLE001
            self._wallpaper_thumb = None
        panel = self._passthrough_colors()
        cache = dict(getattr(self, "_pt_orig", None) or {})
        cache_fg = dict(getattr(self, "_pt_orig_fg", None) or {})
        photos = getattr(self, "_wallpaper_photos", None) or {}
        dark = self._pt_is_dark()

        def handler(widget) -> None:
            if widget in photos:
                return                      # 壁纸视图本身已经贴了整块图
            try:
                if not widget.winfo_ismapped():
                    return
                bg = widget.cget("bg")
            except tk.TclError:
                return
            if not bg:
                return
            base = cache.get(widget) or str(bg)
            try:
                rgb = tuple(int(c) // 257 for c in self.winfo_rgb(base))
            except (tk.TclError, ValueError):
                return
            if rgb not in panel:
                return                      # 强调色 / 文字色 / 图标底色不动
            try:
                cls = widget.winfo_class()
            except tk.TclError:
                cls = ""
            if not dark:
                # 浅色主题里偶发的白字块（品牌名、图标底），底子得留着，不然字就糊没了
                try:
                    fg = widget.cget("fg")
                except tk.TclError:
                    fg = ""
                if fg:
                    try:
                        fr, fgc, fb = (int(c) // 257 for c in self.winfo_rgb(fg))
                        if 0.299 * fr + 0.587 * fgc + 0.114 * fb > 170:
                            return
                    except (tk.TclError, ValueError):
                        pass
            sample = self._pt_sample(widget)
            if sample is None:
                return
            mixed = tuple(sample[i] * 0.93 + rgb[i] * 0.07 for i in range(3))
            if cls == "Text":
                # 日志正文例外：里面的文字是带颜色的 tag（绿/橙/灰），底太乱就读不清了，
                # 这里只掺一点图色，底色仍然保持浅（深色主题保持深）
                mixed = tuple(sample[i] * 0.18 + rgb[i] * 0.82 for i in range(3))
                if self._pt_is_dark():
                    mixed = tuple(max(18, min(70, int(c))) for c in mixed)
                else:
                    mixed = tuple(max(206, min(250, int(c))) for c in mixed)
            else:
                if cls in ("Entry", "Spinbox", "Listbox"):
                    # 输入框稍微提亮一点，不然和卡片糊成一片，找不着能打字的地方
                    mixed = tuple(c + 12 for c in mixed)
                mixed = self._pt_fit(mixed)
            cache[widget] = base
            try:
                widget.configure(bg="#%02x%02x%02x" % mixed)
            except tk.TclError:
                pass
            # 面板颜色跟着壁纸走了以后，原来那种中灰的辅助文字会糊在底色上：
            # 按「底色亮度 - 文字亮度」的差，中灰字压深或提亮（彩色字不动，免得蓝标题变灰）
            try:
                fg = widget.cget("fg")
            except tk.TclError:
                fg = ""
            if fg and cls != "Text":
                base_fg = cache_fg.get(widget) or str(fg)
                try:
                    fr, fg_g, fb = (int(c) // 257 for c in self.winfo_rgb(base_fg))
                except (tk.TclError, ValueError):
                    fr = None
                if fr is not None:
                    f_lum = 0.299 * fr + 0.587 * fg_g + 0.114 * fb
                    b_lum = 0.299 * mixed[0] + 0.587 * mixed[1] + 0.114 * mixed[2]
                    if max(fr, fg_g, fb) - min(fr, fg_g, fb) <= 30:
                        new_fg = None
                        if b_lum >= 128 and f_lum >= 95 and (b_lum - f_lum) < 100:
                            new_fg = self._pt_tint_text((fr, fg_g, fb), 58)
                        elif b_lum < 128 and f_lum < 205:
                            new_fg = self._pt_tint_text((fr, fg_g, fb), 232)
                        if new_fg:
                            cache_fg[widget] = base_fg
                            try:
                                widget.configure(fg=new_fg)
                            except tk.TclError:
                                pass

        self._passthrough_walk(root if root is not None else self, handler)
        self._pt_orig = cache             # 留着原色，取消壁纸时原样刷回去
        self._pt_orig_fg = cache_fg

    def _passthrough_restore(self) -> None:
        cache = getattr(self, "_pt_orig", None)
        fg_cache = getattr(self, "_pt_orig_fg", None) or {}
        if not cache:
            return
        for widget, bg in list(cache.items()):
            try:
                widget.configure(bg=bg)
            except tk.TclError:
                continue
        for widget, fg in list(fg_cache.items()):
            try:
                widget.configure(fg=fg)
            except tk.TclError:
                continue
        self._pt_orig = {}
        self._pt_orig_fg = {}

    def _style_glass(self, rgb) -> None:
        """ttk 控件的底色（滚动条槽、下拉框、版本列表、进度条）也换成图色。

        ttk 的颜色归样式管，改 -bg 不起作用；这里按整张壁纸的平均色统一刷一遍，
        滚动条、下拉框、列表才不会在透底的界面里留下一块块白。
        """
        try:
            style = ttk.Style(self)
        except tk.TclError:
            return
        soft = tuple(max(0, min(255, int(c * 0.94))) for c in rgb)
        edge = tuple(max(0, min(255, int(c * 0.80))) for c in rgb)
        soft_hex = "#%02x%02x%02x" % tuple(int(c) for c in soft)
        edge_hex = "#%02x%02x%02x" % tuple(int(c) for c in edge)
        for name in ("ML.Vertical.TScrollbar", "ML.Horizontal.TScrollbar",
                     "Vertical.TScrollbar", "Horizontal.TScrollbar", "TScrollbar"):
            try:
                style.configure(name, troughcolor=soft_hex, background=edge_hex,
                                bordercolor=soft_hex, arrowcolor=MUTED)
            except tk.TclError:
                pass
        for name in ("ML.Treeview",):
            try:
                style.configure(name, background=soft_hex, fieldbackground=soft_hex)
            except tk.TclError:
                pass
        for name in ("ML.TCombobox",):
            try:
                style.configure(name, fieldbackground=soft_hex, background=soft_hex)
            except tk.TclError:
                pass
        for name in ("ML.Horizontal.TProgressbar",):
            try:
                style.configure(name, troughcolor=soft_hex)
            except tk.TclError:
                pass
        for name in ("ML.Horizontal.TScale",):
            try:
                style.configure(name, troughcolor=edge_hex)
            except tk.TclError:
                pass

    def _on_window_map(self, event=None) -> None:
        """任何 Toplevel 显示出来时，排一次弹窗透底（主窗自己不算）。"""
        widget = getattr(event, "widget", None)
        if widget is None:
            return
        try:
            if widget is self or widget.winfo_class() != "Toplevel":
                return
        except tk.TclError:
            return
        if getattr(widget, "_ml_glass_done", False):
            return

        def _run(w=widget) -> None:
            if not getattr(w, "_ml_glass_done", False) and self._glass_dialog(w):
                w._ml_glass_done = True

        self.after(90, _run)

    def _tint_flat(self, root_widget, rgb) -> None:
        """把一棵子树里的面板底色统一刷成指定颜色（弹窗用；只换底色、不动文字）。"""
        cache = dict(getattr(self, "_pt_orig", None) or {})
        fg_cache = dict(getattr(self, "_pt_orig_fg", None) or {})
        panel_names = {str(c).strip().lower() for c in (BG, PANEL, PANEL_SOFT, SIDEBAR, LINE)}
        photos = getattr(self, "_wallpaper_photos", None) or {}
        target = "#%02x%02x%02x" % tuple(max(0, min(255, int(c))) for c in rgb)

        def handler(widget) -> None:
            if widget in photos:
                return
            try:
                if not widget.winfo_ismapped():
                    return
                bg = widget.cget("bg")
            except tk.TclError:
                return
            if not bg:
                return
            base = cache.get(widget) or str(bg)
            if str(base).strip().lower() not in panel_names:
                return
            cache[widget] = base
            try:
                widget.configure(bg=target)
            except tk.TclError:
                pass
            # 底色变了，文字跟着调到能看清的亮度（彩色字不动）
            try:
                fg = widget.cget("fg")
            except tk.TclError:
                fg = ""
            if fg:
                base_fg = fg_cache.get(widget) or str(fg)
                try:
                    fr, fg_g, fb = (int(c) // 257 for c in self.winfo_rgb(base_fg))
                except (tk.TclError, ValueError):
                    fr = None
                if fr is not None:
                    f_lum = 0.299 * fr + 0.587 * fg_g + 0.114 * fb
                    b_lum = 0.299 * rgb[0] + 0.587 * rgb[1] + 0.114 * rgb[2]
                    if max(fr, fg_g, fb) - min(fr, fg_g, fb) <= 30:
                        new_fg = None
                        if b_lum >= 128 and f_lum >= 95 and (b_lum - f_lum) < 100:
                            new_fg = self._pt_tint_text((fr, fg_g, fb), 58)
                        elif b_lum < 128 and f_lum < 205:
                            new_fg = self._pt_tint_text((fr, fg_g, fb), 232)
                        if new_fg:
                            fg_cache[widget] = base_fg
                            try:
                                widget.configure(fg=new_fg)
                            except tk.TclError:
                                pass

        self._passthrough_walk(root_widget, handler)
        self._pt_orig = cache
        self._pt_orig_fg = fg_cache

    def _poll_dialogs(self) -> None:
        """兜底轮询：只要有弹窗显示出来且还没处理过，就给它透底一次。"""
        try:
            children = self.winfo_children()
        except tk.TclError:
            return
        for child in children:
            try:
                if child.winfo_class() != "Toplevel" or not child.winfo_ismapped():
                    continue
            except tk.TclError:
                continue
            if getattr(child, "_ml_glass_done", False):
                continue
            if self._glass_dialog(child):
                child._ml_glass_done = True
        try:
            self.after(800, self._poll_dialogs)
        except tk.TclError:
            pass

    def _glass_dialog(self, dialog) -> bool:
        """把弹窗里的白块也换成图色，并给弹窗自己铺一块同一位置的壁纸。

        返回 True 表示已经处理过（可以标记完成）；壁纸还没生成、或者弹窗刚建好尺寸
        还没定下来时返回 False，下一轮轮询会再来一次。
        """
        if not self.wallpaper_path:
            return False
        full = getattr(self, "_wallpaper_full", None)
        if full is None:
            return False
        try:
            if not dialog.winfo_exists() or not dialog.winfo_ismapped():
                return False
            if dialog.winfo_width() <= 60 or dialog.winfo_height() <= 40:
                return False
        except tk.TclError:
            return False
        try:
            from PIL import ImageTk
            win_w, win_h = self.winfo_width(), self.winfo_height()
            ox, oy = self.winfo_rootx(), self.winfo_rooty()
            x = dialog.winfo_rootx() - ox
            y = dialog.winfo_rooty() - oy
            w, h = dialog.winfo_width(), dialog.winfo_height()
        except tk.TclError:
            return False
        if w <= 1 or h <= 1 or win_w <= 1 or win_h <= 1:
            return False
        box = (max(0, x), max(0, y), min(win_w, x + w), min(win_h, y + h))
        if box[2] - box[0] <= 1 or box[3] - box[1] <= 1:
            return False
        try:
            avg = full.crop(box).resize((1, 1)).getpixel((0, 0))[:3]
        except Exception:  # noqa: BLE001
            return False
        # 弹窗里字多，底色保持浅（深色主题保持暗），只把这一块图色掺进来 35%
        panel_rgb = self._panel_rgb()
        mixed = [avg[k] * 0.72 + panel_rgb[k] * 0.28 for k in range(3)]
        lum = 0.299 * mixed[0] + 0.587 * mixed[1] + 0.114 * mixed[2]
        low, high = (12, 100) if self._pt_is_dark() else (104, 246)
        if lum < low:
            k = low / max(lum, 1.0)
        elif lum > high:
            k = high / lum
        else:
            k = 1.0
        rgb_final = tuple(max(0, min(255, int(c * k))) for c in mixed)
        try:
            dialog.configure(bg="#%02x%02x%02x" % rgb_final)
        except tk.TclError:
            return False
        try:
            self._tint_flat(dialog, rgb_final)
        except Exception:  # noqa: BLE001
            return False
        return True

    def _page_wallpaper(self, page) -> None:
        """给整页铺一层壁纸（页面里的卡片、滚动区浮在图上，卡片之间/页面边距能看到图）。

        用 place 而不是 grid：grid 受行列和 padx 影响，页面边缘常常差一二十像素，
        露出一条白边；place 直接按整页 100% 尺寸铺，跟页面一样大。
        """
        wall = self._wallpaper_view(page, BG)
        try:
            wall.place(x=0, y=0, relwidth=1.0, relheight=1.0)
        except tk.TclError:
            return None
        wall.lower()
        return wall

    def _refresh_wallpaper(self, force: bool = False) -> None:
        """整窗壁纸：按窗口尺寸生成一整张图，再给每个登记过的容器裁出它自己那一块。"""
        views = getattr(self, "_wallpaper_views", None)
        if not views:
            return
        win_w, win_h = self.winfo_width(), self.winfo_height()
        if win_w <= 8 or win_h <= 8:
            # 窗口还没摆出来：过一会儿再试（首帧时 after 常常跑在布局前面）
            tries = getattr(self, "_wallpaper_retry", 0)
            if tries < 20:
                self._wallpaper_retry = tries + 1
                self.after(150, self._refresh_wallpaper)
            return
        self._wallpaper_retry = 0

        live = []
        for item in views:
            widget, bg = item
            try:
                if widget.winfo_exists():
                    live.append((widget, bg))
            except tk.TclError:
                continue

        if not self.wallpaper_path:
            self._wallpaper_full = None
            self._wallpaper_thumb = None
            self._wallpaper_full_key = None
            self._wallpaper_photos = {}
            self._wallpaper_photo = None
            self._wallpaper_key = None
            for widget, bg in live:
                try:
                    widget.configure(image="", bg=bg)
                except tk.TclError:
                    pass
            self._passthrough_restore()
            self._build_style()
            return

        try:
            mtime = os.path.getmtime(self.wallpaper_path)
        except OSError:
            mtime = 0
        key = (self.wallpaper_path, win_w, win_h, self.wallpaper_dim,
               self.wallpaper_blur, mtime, self._panel_rgb())
        if force or key != getattr(self, "_wallpaper_full_key", None) \
                or getattr(self, "_wallpaper_full", None) is None:
            image, error = wallpaper.render(self.wallpaper_path, win_w, win_h,
                                            self.wallpaper_dim, self.wallpaper_blur)
            if image is None:
                if error != getattr(self, "_wallpaper_err", ""):
                    self._wallpaper_err = error
                    self.log(i18n.t("log.wallpaper_fail").format(error=error), "warn")
                for widget, bg in live:
                    try:
                        widget.configure(image="", bg=bg)
                    except tk.TclError:
                        pass
                self._passthrough_restore()
                return
            self._wallpaper_err = ""
            self._wallpaper_full = self._tone_wallpaper(image)
            self._wallpaper_full_key = key
        full = self._wallpaper_full
        self._wallpaper_key = key

        try:
            from PIL import ImageTk
        except Exception as error:  # noqa: BLE001
            self.log(i18n.t("log.wallpaper_fail").format(error=error), "warn")
            return

        origin_x, origin_y = self.winfo_rootx(), self.winfo_rooty()
        photos: dict = {}
        for widget, bg in live:
            try:
                if not widget.winfo_ismapped():
                    continue
                x = widget.winfo_rootx() - origin_x
                y = widget.winfo_rooty() - origin_y
                w, h = widget.winfo_width(), widget.winfo_height()
            except tk.TclError:
                continue
            if w <= 1 or h <= 1:
                continue
            box = (max(0, x), max(0, y), min(win_w, x + w), min(win_h, y + h))
            if box[2] - box[0] < 1 or box[3] - box[1] < 1:
                continue
            try:
                photo = ImageTk.PhotoImage(full.crop(box), master=self)
                widget.configure(image=photo, bg=bg)
            except Exception as error:  # noqa: BLE001
                if str(error) != getattr(self, "_wallpaper_err", ""):
                    self._wallpaper_err = str(error)
                    self.log(i18n.t("log.wallpaper_fail").format(error=error), "warn")
                continue
            photos[widget] = photo   # 必须留引用，不然图被回收，标签会变空白
        self._wallpaper_photos = photos
        # 卡片、列表、日志外框、状态栏这些面板底色也刷成背后壁纸的色（磨砂透底）
        self._passthrough_apply(full, origin_x, origin_y, win_w, win_h)
        # ttk 的滚动条槽、下拉框、版本列表归样式管，统一按整图平均色刷一遍
        try:
            avg = full.resize((1, 1)).getpixel((0, 0))[:3]
        except Exception:  # noqa: BLE001
            avg = self._panel_rgb()
        self._style_glass(self._pt_fit(avg))
        # 老的单视图检测口径（冒烟脚本里用它判断「图贴上了没有」）
        self._wallpaper_photo = next(iter(photos.values()), None)


    def pick_wallpaper(self) -> None:
        exts = " ".join("*" + ext for ext in wallpaper.IMAGE_EXTS)
        path = filedialog.askopenfilename(
            title=i18n.t("set.wallpaper"),
            filetypes=[(i18n.t("set.wallpaper_files"), exts),
                       (i18n.t("set.wallpaper_all"), "*.*")])
        if path:
            self.set_wallpaper(path)

    def set_wallpaper(self, path: str) -> None:
        path = os.path.abspath(path)
        if not os.path.isfile(path):
            messagebox.showerror(i18n.t("set.wallpaper"), i18n.t("set.wallpaper_missing"))
            return
        size, error = None, None
        try:
            size = wallpaper.probe(path)
        except Exception as exc:  # noqa: BLE001
            error = str(exc)
        if size is None:
            messagebox.showerror(i18n.t("set.wallpaper"),
                                 i18n.t("set.wallpaper_bad").format(error=error))
            return
        self.wallpaper_path = path
        self._save_wallpaper_config()
        self._wallpaper_key = None
        self._refresh_wallpaper(force=True)
        self._refresh_wallpaper_state()
        self.log(i18n.t("log.wallpaper_set").format(
            name=os.path.basename(path), size="%d×%d" % size), "ok")

    def clear_wallpaper(self) -> None:
        if not self.wallpaper_path:
            return
        self.wallpaper_path = ""
        self._save_wallpaper_config()
        self._wallpaper_key = None
        self._refresh_wallpaper(force=True)
        self._refresh_wallpaper_state()
        self.log(i18n.t("log.wallpaper_clear"), "ok")

    def _refresh_wallpaper_state(self) -> None:
        label = getattr(self, "wallpaper_state", None)
        if label is None:
            return
        if self.wallpaper_path:
            text = i18n.t("set.wallpaper_current").format(
                name=os.path.basename(self.wallpaper_path),
                dim=self.wallpaper_dim, blur=self.wallpaper_blur)
        else:
            text = i18n.t("set.wallpaper_none")
        try:
            label.configure(text=text)
        except tk.TclError:
            pass

    def _update_wallpaper_tuning_labels(self) -> None:
        """把滑块当前值写进旁边的文字（压暗 38 / 虚化 6），比 Scale 自带数字整齐。"""
        for name, key in (("dim_label", "set.wallpaper_dim"),
                          ("blur_label", "set.wallpaper_blur")):
            label = getattr(self, name, None)
            var = getattr(self, name.replace("_label", "_var"), None)
            if label is None or var is None:
                continue
            try:
                value = int(float(var.get()))
                label.configure(text="%s  %d" % (i18n.t(key), value))
            except (tk.TclError, TypeError, ValueError):
                pass

    def _save_wallpaper_tuning(self, _value=None) -> None:
        """拖滑块时每动一下都会回调，攒 280ms 只存一次、只重画一次。"""
        self._update_wallpaper_tuning_labels()
        job = getattr(self, "_wallpaper_tune_job", None)
        if job:
            try:
                self.after_cancel(job)
            except (tk.TclError, ValueError):
                pass
        self._wallpaper_tune_job = self.after(280, self._apply_wallpaper_tuning)

    def _apply_wallpaper_tuning(self) -> None:
        try:
            self.wallpaper_dim = max(0, min(85, int(float(self.dim_var.get()))))
            self.wallpaper_blur = max(0, min(24, int(float(self.blur_var.get()))))
        except (AttributeError, TypeError, ValueError, tk.TclError):
            return
        self._save_wallpaper_config()
        self._wallpaper_key = None
        self._refresh_wallpaper(force=True)
        self._refresh_wallpaper_state()

    # ------------------------------------------------------------ 版本设置页
    def _build_version_page(self, parent) -> tk.Frame:
        page = tk.Frame(parent, bg=BG)
        page.grid_columnconfigure(0, weight=1)
        page.grid_rowconfigure(1, weight=1)
        head = self._page_head(page, i18n.t("version.title"), i18n.t("version.sub"))
        self._button(head, i18n.t("version.back"),
                     lambda: self._show_page("launch"), kind="ghost",
                     pady=5).pack(side="right")

        body, holder = self._make_scroll_host(page)

        info = self._card(holder)
        info.pack(fill="x", pady=(0, 12))
        pad = tk.Frame(info, bg=PANEL)
        pad.pack(fill="x", padx=18, pady=16)
        self.vset_name = self._label(pad, "未选择版本", font=FONT_TITLE, bg=PANEL)
        self.vset_name.pack(anchor="w")
        self.vset_detail = self._label(pad, "", font=FONT_SM, fg=MUTED, bg=PANEL,
                                       wraplength=720, justify="left")
        self.vset_detail.pack(anchor="w", pady=(6, 0))
        self.vset_path = self._label(pad, "", font=("Consolas", 8), fg=MUTED, bg=PANEL,
                                     wraplength=760, justify="left")
        self.vset_path.pack(anchor="w", pady=(6, 0))
        self.vset_play = self._label(pad, "", font=("Microsoft YaHei UI", 8), fg=MUTED,
                                     bg=PANEL, wraplength=740, justify="left")
        self.vset_play.pack(anchor="w", pady=(6, 0))

        folders = self._card(holder)
        folders.pack(fill="x", pady=(0, 12))
        self._section_title(folders, i18n.t("vset.folders"))
        folder_box = tk.Frame(folders, bg=PANEL)
        folder_box.pack(fill="x", padx=14)
        for text, folder, action in ((i18n.t("vset.version_dir"), "", None),
                                     ("mods", "mods", self.open_mods_dialog),
                                     (i18n.t("vset.saves"), "saves", self.open_saves_dialog),
                                     (i18n.t("vset.packs"), "resourcepacks",
                                      self.open_packs_dialog),
                                     (i18n.t("vset.logs"), "logs", None)):
            command = action or (lambda name=folder: self.open_subfolder(name))
            self._button(folder_box, text, command, kind="ghost").pack(side="left", padx=4)
        self.vset_counts = self._label(folders, "", font=FONT_SM, fg=MUTED, bg=PANEL,
                                       justify="left", wraplength=740)
        self.vset_counts.pack(anchor="w", padx=18, pady=(10, 2))
        self.vset_isolation = self._label(folders, "", font=FONT_SM, fg=MUTED, bg=PANEL,
                                          justify="left", wraplength=740)
        self.vset_isolation.pack(anchor="w", padx=18, pady=(8, 4))
        iso_row = tk.Frame(folders, bg=PANEL)
        iso_row.pack(fill="x", padx=18, pady=(0, 16))
        self.vset_isolation_var = tk.BooleanVar(value=True)
        self.vset_isolation_check = tk.Checkbutton(
            iso_row, text=i18n.t("vset.isolation_toggle"),
            variable=self.vset_isolation_var, command=self.toggle_isolation,
            font=FONT_SM, bg=PANEL, fg=TEXT, selectcolor=PANEL_SOFT,
            activebackground=PANEL, activeforeground=TEXT, bd=0, highlightthickness=0,
            cursor="hand2")
        self.vset_isolation_check.pack(side="left")

        launch_card = self._card(holder)
        launch_card.pack(fill="x", pady=(0, 12))
        self._section_title(launch_card, i18n.t("vset.launch"))
        self.vset_launch = self._label(launch_card, "", font=FONT_SM, fg=MUTED, bg=PANEL,
                                       wraplength=740, justify="left")
        self.vset_launch.pack(anchor="w", padx=18, pady=(0, 10))

        form = tk.Frame(launch_card, bg=PANEL)
        form.pack(fill="x", padx=18)
        self.vset_mem = tk.StringVar()
        self.vset_java = tk.StringVar()
        self.vset_w = tk.StringVar()
        self.vset_h = tk.StringVar()

        line1 = tk.Frame(form, bg=PANEL)
        line1.pack(fill="x")
        self._label(line1, i18n.t("vset.mem"), font=FONT_SM, fg=MUTED,
                    bg=PANEL).pack(side="left")
        tk.Entry(line1, textvariable=self.vset_mem, font=FONT, bg=PANEL_SOFT, fg=TEXT,
                 insertbackground=TEXT, relief="flat", bd=0, highlightthickness=1,
                 highlightbackground=LINE, highlightcolor=ACCENT, width=8).pack(
            side="left", padx=(6, 4), ipady=5)
        self._label(line1, "MB", font=FONT_SM, fg=MUTED, bg=PANEL).pack(side="left")
        self._label(line1, i18n.t("vset.window"), font=FONT_SM, fg=MUTED, bg=PANEL).pack(
            side="left", padx=(18, 0))
        tk.Entry(line1, textvariable=self.vset_w, font=FONT, bg=PANEL_SOFT, fg=TEXT,
                 insertbackground=TEXT, relief="flat", bd=0, highlightthickness=1,
                 highlightbackground=LINE, highlightcolor=ACCENT, width=6).pack(
            side="left", padx=(6, 2), ipady=5)
        self._label(line1, "×", font=FONT_SM, fg=MUTED, bg=PANEL).pack(side="left")
        tk.Entry(line1, textvariable=self.vset_h, font=FONT, bg=PANEL_SOFT, fg=TEXT,
                 insertbackground=TEXT, relief="flat", bd=0, highlightthickness=1,
                 highlightbackground=LINE, highlightcolor=ACCENT, width=6).pack(
            side="left", padx=(2, 4), ipady=5)
        self._label(line1, i18n.t("vset.default_hint"), font=FONT_SM, fg=MUTED,
                    bg=PANEL).pack(
            side="left")

        line2 = tk.Frame(form, bg=PANEL)
        line2.pack(fill="x", pady=(10, 0))
        self._label(line2, "Java", font=FONT_SM, fg=MUTED, bg=PANEL).pack(side="left")
        java_entry = tk.Entry(line2, textvariable=self.vset_java, font=FONT, bg=PANEL_SOFT,
                              fg=TEXT, insertbackground=TEXT, relief="flat", bd=0,
                              highlightthickness=1, highlightbackground=LINE,
                              highlightcolor=ACCENT)
        java_entry.pack(side="left", fill="x", expand=True, padx=(6, 8), ipady=5)
        self._button(line2, i18n.t("vset.pick_java"), self._pick_version_java,
                     kind="ghost").pack(
            side="left")

        note_row = tk.Frame(form, bg=PANEL)
        note_row.pack(fill="x", pady=(12, 0))
        self._label(note_row, i18n.t("vset.note"), font=FONT_SM, fg=MUTED,
                    bg=PANEL).pack(side="left", anchor="n")
        self.vset_note = tk.Text(note_row, height=2, font=FONT, bg=PANEL_SOFT, fg=TEXT,
                                 insertbackground=TEXT, relief="flat", bd=0,
                                 highlightthickness=1, highlightbackground=LINE,
                                 highlightcolor=ACCENT, wrap="word", padx=6, pady=4)
        self.vset_note.pack(side="left", fill="x", expand=True, padx=(8, 0))

        jvm_row = tk.Frame(form, bg=PANEL)
        jvm_row.pack(fill="x", pady=(10, 0))
        self._label(jvm_row, i18n.t("vset.jvm_args"), font=FONT_SM, fg=MUTED,
                    bg=PANEL, width=13, anchor="w").pack(side="left")
        self.vset_jvm = tk.StringVar()
        tk.Entry(jvm_row, textvariable=self.vset_jvm, font=FONT, bg=PANEL_SOFT, fg=TEXT,
                 insertbackground=TEXT, relief="flat", bd=0, highlightthickness=1,
                 highlightbackground=LINE, highlightcolor=ACCENT).pack(
            side="left", fill="x", expand=True, padx=(8, 0), ipady=5)
        self._label(form, i18n.t("vset.jvm_hint"), font=FONT_SM, fg=MUTED,
                    bg=PANEL).pack(anchor="w", padx=(0, 0), pady=(3, 0))

        game_row = tk.Frame(form, bg=PANEL)
        game_row.pack(fill="x", pady=(8, 0))
        self._label(game_row, i18n.t("vset.game_args"), font=FONT_SM, fg=MUTED,
                    bg=PANEL, width=13, anchor="w").pack(side="left")
        self.vset_game = tk.StringVar()
        tk.Entry(game_row, textvariable=self.vset_game, font=FONT, bg=PANEL_SOFT, fg=TEXT,
                 insertbackground=TEXT, relief="flat", bd=0, highlightthickness=1,
                 highlightbackground=LINE, highlightcolor=ACCENT).pack(
            side="left", fill="x", expand=True, padx=(8, 0), ipady=5)
        self._label(form, i18n.t("vset.game_hint"), font=FONT_SM, fg=MUTED,
                    bg=PANEL).pack(anchor="w", pady=(3, 0))

        actions = tk.Frame(form, bg=PANEL)
        actions.pack(fill="x", pady=(12, 16))
        self._button(actions, i18n.t("vset.save"), self._save_version_settings,
                     kind="primary").pack(side="left")
        self._button(actions, i18n.t("vset.reset"), self._reset_version_settings,
                     kind="ghost").pack(side="left", padx=8)
        self.vset_override_hint = self._label(actions, "", font=FONT_SM, fg=MUTED, bg=PANEL)
        self.vset_override_hint.pack(side="left", padx=(6, 0))

        loader_card = self._card(holder)
        loader_card.pack(fill="x", pady=(0, 12))
        self._section_title(loader_card, i18n.t("vset.loader"))
        lrow = tk.Frame(loader_card, bg=PANEL)
        lrow.pack(fill="x", padx=18, pady=(0, 6))
        self.vset_loader = self._label(lrow, "", font=FONT_SM, fg=MUTED, bg=PANEL)
        self.vset_loader.pack(side="left")
        self._button(lrow, i18n.t("vset.loader_install"),
                     lambda: self.open_loader_dialog(), kind="ghost").pack(side="right")
        self._label(loader_card, i18n.t("vset.loader_hint"), font=FONT_SM, fg=MUTED,
                    bg=PANEL, wraplength=740, justify="left").pack(
            anchor="w", padx=18, pady=(0, 14))

        backup = self._card(holder)
        backup.pack(fill="x", pady=(0, 12))
        self._section_title(backup, i18n.t("vset.backup"))
        brow = tk.Frame(backup, bg=PANEL)
        brow.pack(fill="x", padx=18, pady=(0, 6))
        self._button(brow, i18n.t("vset.copy"), self.copy_version, kind="ghost").pack(side="left")
        self._button(brow, i18n.t("vset.export"), self.export_version_pack,
                     kind="ghost").pack(side="left", padx=8)
        self._button(brow, i18n.t("vset.shortcut"), self.create_shortcut,
                     kind="ghost").pack(side="left")
        self._label(brow, i18n.t("set.copy_hint"),
                    font=FONT_SM, fg=MUTED, bg=PANEL).pack(side="left", padx=(6, 0))
        self._label(backup, i18n.t("set.export_hint"),
                    font=FONT_SM, fg=MUTED, bg=PANEL,
                    wraplength=740, justify="left").pack(anchor="w", padx=18, pady=(0, 14))

        danger = self._card(holder)
        danger.pack(fill="x", pady=(0, 12))
        self._section_title(danger, i18n.t("vset.danger"))
        drow = tk.Frame(danger, bg=PANEL)
        drow.pack(fill="x", padx=18, pady=(0, 16))
        self.vset_delete = self._button(drow, i18n.t("vset.delete"), self.delete_version,
                                        kind="danger")
        self.vset_delete.pack(side="left")
        self.vset_danger_hint = self._label(drow, i18n.t("set.danger_hint"),
                                            font=FONT_SM, fg=MUTED, bg=PANEL)
        self.vset_danger_hint.pack(side="left", padx=(10, 0))
        # 启动设置放到「游戏目录」上面：一进这页就能改内存 / Java，不用先滚
        launch_card.pack(fill="x", pady=(0, 12), before=folders)
        self._bind_wheel_tree(holder)
        self._page_wallpaper(page)
        return page

    def _count_items(self, path: str, predicate) -> int:
        try:
            return len([name for name in os.listdir(path) if predicate(name)])
        except OSError:
            return 0

    def _refresh_version_page(self) -> None:
        if not hasattr(self, "vset_name"):
            return
        version_id = self.selected_version()
        if not version_id:
            self.vset_name.configure(text=i18n.t("vset.no_version"))
            self.vset_detail.configure(text=i18n.t("vset.no_version_hint"))
            self.vset_path.configure(text="")
            if hasattr(self, "vset_play"):
                self.vset_play.configure(text="")
            self.vset_counts.configure(text="")
            if hasattr(self, "vset_isolation"):
                self.vset_isolation.configure(text="")
            if hasattr(self, "vset_isolation_check"):
                self.vset_isolation_check.configure(state="disabled")
                self.vset_isolation_var.set(True)
            if hasattr(self, "vset_danger_hint"):
                self.vset_danger_hint.configure(text="")
            if hasattr(self, "vset_loader"):
                self.vset_loader.configure(text="")
            self.vset_launch.configure(text="")
            for name in ("vset_mem", "vset_java", "vset_w", "vset_h",
                         "vset_jvm", "vset_game"):
                getattr(self, name).set("")
            if hasattr(self, "vset_note"):
                self.vset_note.delete("1.0", "end")
            self.vset_override_hint.configure(text="", fg=MUTED)
            self.vset_delete.configure(state="disabled")
            return
        meta = self.version_meta.get(version_id, {})
        inst = meta.get("instance")
        game_dir = self.active_game_dir()
        self.vset_name.configure(text=(inst.get("name") if inst else version_id))
        pieces = []
        if inst:
            pieces.append(f"{i18n.t('word.modpack')} · Minecraft {inst.get('mc_version') or '?'} · "
                          f"{i18n.kind(inst.get('loader_label') or '原版')}")
        else:
            pieces.append((i18n.t("word.pcl") + " · " if meta.get("pcl") else "")
                          + i18n.kind(str(meta.get("kind") or "原版")))
            if meta.get("inherits"):
                pieces.append(i18n.t("detail.based_on", v=meta["inherits"]))
            elif meta.get("client_version"):
                pieces.append(f"Minecraft {meta['client_version']}")
        self.vset_detail.configure(text=" · ".join(pieces))
        self.vset_path.configure(text=game_dir)
        entry = self.play_stats().get(version_id)
        if isinstance(entry, dict) and (entry.get("last") or entry.get("total")):
            parts = []
            if entry.get("last"):
                parts.append(i18n.t("play.last_one", t=_ago_text(float(entry["last"]))))
            if float(entry.get("total") or 0) >= 1:
                parts.append(i18n.t("play.total", t=_duration_text(float(entry["total"]))))
            if entry.get("count"):
                parts.append(i18n.t("play.count", n=int(entry["count"])))
            self.vset_play.configure(text="　·　".join(parts))
        else:
            self.vset_play.configure(text=i18n.t("vset.no_play"))

        mods_path = os.path.join(game_dir, "mods")
        disabled = self._count_items(mods_path, lambda n: n.lower().endswith(".jar.disabled"))
        jars = self._count_items(mods_path, lambda n: n.lower().endswith((".jar", ".jar.disabled")))
        saves = self._count_items(os.path.join(game_dir, "saves"),
                                  lambda n: os.path.isdir(os.path.join(game_dir, "saves", n)))
        pack_count = self._count_items(os.path.join(game_dir, "resourcepacks"),
                                  lambda n: n.lower().endswith(".zip"))
        logs = self._count_items(os.path.join(game_dir, "logs"),
                                 lambda n: n.lower().endswith(".log") or n.endswith(".log.gz"))
        self.vset_counts.configure(
            text=i18n.t("vset.counts", m=jars, on=jars - disabled, off=disabled,
                        s=saves, r=pack_count, l=logs))
        forced = self._isolation_forced(version_id)
        if inst:
            isolation_text = i18n.t("vset.isolation_pack")
        elif meta.get("pcl"):
            isolation_text = i18n.t("vset.isolation_pcl")
        elif self.isolation_enabled(version_id):
            isolation_text = i18n.t("vset.isolation_on")
        else:
            isolation_text = i18n.t("vset.isolation_off")
        self.vset_isolation.configure(text=isolation_text)
        if hasattr(self, "vset_isolation_check"):
            self.vset_isolation_var.set(self.isolation_enabled(version_id))
            self.vset_isolation_check.configure(
                state="disabled" if forced else "normal")
        if hasattr(self, "vset_danger_hint"):
            self.vset_danger_hint.configure(
                text=i18n.t("set.danger_hint") if self.isolation_enabled(version_id)
                else i18n.t("set.danger_hint_off"))
        if hasattr(self, "vset_loader"):
            _, loader_name = self._loader_of(version_id)
            if loader_name:
                self.vset_loader.configure(
                    text=i18n.t("vset.loader_now", loader=loader_name.capitalize()))
            else:
                self.vset_loader.configure(text=i18n.t("vset.loader_none"))

        data = self.config_data.data
        java = (data.get("java_path") or "").strip() or i18n.t("word.auto")
        width = data.get("width") or 0
        height = data.get("height") or 0
        window = f"{width}×{height}" if width and height else i18n.t("word.game_default")
        src_map = source_labels()
        source_text = src_map.get(self.config_data.source) or src_map["auto"]
        self.vset_launch.configure(
            text=i18n.t("vset.global", mem=data.get("memory_mb") or 4096, java=java,
                        win=window, src=source_text))
        overrides = self.config_data.version_overrides(version_id)
        self.vset_mem.set(str(overrides.get("memory_mb", "")))
        self.vset_java.set(str(overrides.get("java_path", "")))
        self.vset_w.set(str(overrides.get("width", "")))
        self.vset_h.set(str(overrides.get("height", "")))
        self.vset_jvm.set(str(overrides.get("extra_jvm", "")))
        self.vset_game.set(str(overrides.get("extra_game", "")))
        if hasattr(self, "vset_note"):
            self.vset_note.delete("1.0", "end")
            note = str(overrides.get("note", "") or "")
            if note:
                self.vset_note.insert("1.0", note)
        if overrides:
            self.vset_override_hint.configure(
                text=i18n.t("vset.override_on"), fg=ACCENT)
        else:
            self.vset_override_hint.configure(text=i18n.t("vset.follow_global"), fg=MUTED)
        pcl = bool(meta.get("pcl"))
        self.vset_delete.configure(state="disabled" if pcl else "normal")

    @staticmethod
    def _desktop_dir() -> str:
        """找桌面目录（兼容 OneDrive 重定向和纯本地账号）。"""
        candidates = []
        profile = os.environ.get("USERPROFILE") or os.path.expanduser("~")
        one_drive = os.environ.get("OneDrive") or os.environ.get("OneDriveConsumer") or ""
        if one_drive:
            candidates.append(os.path.join(one_drive, "Desktop"))
            candidates.append(os.path.join(one_drive, "桌面"))
        candidates.append(os.path.join(profile, "Desktop"))
        candidates.append(os.path.join(profile, "桌面"))
        for path in candidates:
            if path and os.path.isdir(path):
                return path
        return ""

    def _shortcut_command(self, version_id: str) -> tuple[str, str]:
        """返回 (目标程序, 参数)，打包版指向 exe，源码运行指向 pythonw + launcher.py。"""
        if getattr(sys, "frozen", False):
            return sys.executable, f'--version "{version_id}"'
        script = os.path.abspath(__file__)
        python = sys.executable
        pythonw = os.path.join(os.path.dirname(python), "pythonw.exe")
        if os.path.isfile(pythonw):
            python = pythonw
        return python, f'"{script}" --version "{version_id}"'

    def create_shortcut(self) -> None:
        """在桌面给这个版本建快捷方式，双击直接选中并启动它（对齐 PCL）。"""
        version_id = self.selected_version()
        if not version_id:
            messagebox.showinfo("提示", "先在启动页选一个版本。", parent=self)
            return
        desktop = self._desktop_dir()
        if not desktop:
            messagebox.showwarning(i18n.t("vset.shortcut"),
                                   i18n.t("vset.shortcut_none"), parent=self)
            return
        meta = self.version_meta.get(version_id) or {}
        inst = meta.get("instance")
        label = (inst.get("name") if inst else version_id) or version_id
        safe = "".join(ch for ch in label if ch not in '\\/:*?"<>|').strip() or "MineLight"
        target = os.path.join(desktop, f"MineLight - {safe}.lnk")
        exe, args = self._shortcut_command(version_id)
        workdir = os.path.dirname(exe) if getattr(sys, "frozen", False) else APP_DIR
        script = (
            "$ErrorActionPreference='Stop';"
            "$w=New-Object -ComObject WScript.Shell;"
            "$s=$w.CreateShortcut($env:ML_LNK);"
            "$s.TargetPath=$env:ML_TARGET;"
            "$s.Arguments=$env:ML_ARGS;"
            "$s.WorkingDirectory=$env:ML_WORK;"
            "$s.IconLocation=($env:ML_ICON);"
            "$s.Description='MineLight';"
            "$s.Save()"
        )
        env = dict(os.environ)
        env["ML_LNK"] = target
        env["ML_TARGET"] = exe
        env["ML_ARGS"] = args
        env["ML_WORK"] = workdir
        env["ML_ICON"] = (exe if getattr(sys, "frozen", False)
                          else os.path.join(APP_DIR, "MineLight.exe")) + ",0"
        try:
            result = subprocess.run(
                ["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
                capture_output=True, text=True, timeout=25, env=env,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        except (OSError, subprocess.SubprocessError) as error:
            self.log(i18n.t("vset.shortcut_fail", error=error), "warn")
            messagebox.showerror(i18n.t("vset.shortcut"),
                                 i18n.t("vset.shortcut_fail", error=error), parent=self)
            return
        if result.returncode != 0 or not os.path.isfile(target):
            detail = (result.stderr or result.stdout or "").strip() or "returncode " \
                + str(result.returncode)
            self.log(i18n.t("vset.shortcut_fail", error=detail), "warn")
            messagebox.showerror(i18n.t("vset.shortcut"),
                                 i18n.t("vset.shortcut_fail", error=detail), parent=self)
            return
        self.log(i18n.t("vset.shortcut_ok", path=target), "ok")

    def _pick_version_java(self) -> None:
        version_id = self.selected_version()
        if not version_id:
            return
        picked = filedialog.askopenfilename(
            parent=self, title=i18n.t("vset.pick_java_title"),
            filetypes=[("Java 可执行文件", "javaw.exe java.exe"), ("所有文件", "*.*")])
        if picked:
            self.vset_java.set(picked)

    def _save_version_settings(self) -> None:
        version_id = self.selected_version()
        if not version_id:
            messagebox.showinfo(i18n.t("vset.tip_title"), i18n.t("vset.no_version_hint"),
                                parent=self)
            return
        values: dict = {}
        raw = self.vset_mem.get().strip()
        if raw:
            try:
                memory = int(raw)
            except ValueError:
                messagebox.showerror(i18n.t("vset.err_mem_title"),
                                     i18n.t("vset.err_mem_int"), parent=self)
                return
            if memory < 512 or memory > 131072:
                messagebox.showerror(i18n.t("vset.err_mem_title"),
                                     i18n.t("vset.err_mem_range"), parent=self)
                return
            values["memory_mb"] = memory
        java = self.vset_java.get().strip()
        if java:
            if not os.path.isfile(java):
                messagebox.showerror(i18n.t("vset.err_java_title"),
                                     i18n.t("vset.err_java", path=java), parent=self)
                return
            values["java_path"] = java
        for key, var, label in (("width", self.vset_w, i18n.t("vset.width")),
                                ("height", self.vset_h, i18n.t("vset.height"))):
            text = var.get().strip()
            if not text:
                continue
            try:
                number = int(text)
            except ValueError:
                messagebox.showerror(i18n.t("vset.err_size_title"),
                                     i18n.t("vset.err_size_int", label=label), parent=self)
                return
            if number < 0 or number > 16384:
                messagebox.showerror(i18n.t("vset.err_size_title"),
                                     i18n.t("vset.err_size_range", label=label), parent=self)
                return
            values[key] = number
        jvm = self.vset_jvm.get().strip()
        if jvm:
            values["extra_jvm"] = jvm
        game_args = self.vset_game.get().strip()
        if game_args:
            values["extra_game"] = game_args
        if hasattr(self, "vset_note"):
            note = self.vset_note.get("1.0", "end").strip()
            if note:
                values["note"] = note
        self.config_data.set_version_overrides(version_id, values)
        name = version_id
        inst = (self.version_meta.get(version_id) or {}).get("instance")
        if inst and inst.get("name"):
            name = inst["name"]
        if values:
            pieces = []
            if "memory_mb" in values:
                pieces.append(i18n.t("vset.log_mem", mb=values["memory_mb"]))
            if "java_path" in values:
                pieces.append(i18n.t("vset.log_java"))
            if "width" in values and "height" in values:
                pieces.append(i18n.t("vset.log_window", w=values["width"],
                                     h=values["height"]))
            if "extra_jvm" in values or "extra_game" in values:
                pieces.append(i18n.t(
                    "vset.log_extras",
                    jvm=len((values.get("extra_jvm") or "").split()),
                    game=len((values.get("extra_game") or "").split())))
            if "note" in values:
                pieces.append(i18n.t("vset.log_note"))
            joiner = "、" if i18n.get_language() == "zh" else ", "
            self.log(i18n.t("vset.saved", name=name, what=joiner.join(pieces)), "ok")
        else:
            self.log(i18n.t("vset.saved_empty", name=name), "muted")
        self._refresh_version_page()

    def _reset_version_settings(self) -> None:
        version_id = self.selected_version()
        if not version_id:
            return
        self.config_data.set_version_overrides(version_id, {})
        for var in (self.vset_mem, self.vset_java, self.vset_w, self.vset_h,
                    self.vset_jvm, self.vset_game):
            var.set("")
        if hasattr(self, "vset_note"):
            self.vset_note.delete("1.0", "end")
        self.log(i18n.t("vset.followed", name=version_id), "muted")
        self._refresh_version_page()

    def open_subfolder(self, name: str = "") -> None:
        path = self.active_game_dir()
        if name:
            path = os.path.join(path, name)
        try:
            os.makedirs(path, exist_ok=True)
            os.startfile(path)  # noqa: S606 - Windows 打开资源管理器
        except OSError as error:
            messagebox.showwarning("打不开目录", f"{path}\n\n{error}")

    def _copy_version_id(self, version_id: str) -> None:
        try:
            self.clipboard_clear()
            self.clipboard_append(version_id)
            self.log(f"已复制版本 ID：{version_id}", "muted")
        except tk.TclError:
            pass

    def favorites(self) -> list:
        raw = self.config_data.data.get("favorites")
        return [str(item) for item in raw] if isinstance(raw, list) else []

    def is_favorite(self, version_id: str) -> bool:
        return bool(version_id) and version_id in self.favorites()

    def toggle_favorite(self, version_id: str | None = None) -> None:
        version_id = version_id or self.selected_version()
        if not version_id:
            return
        favs = self.favorites()
        meta = self.version_meta.get(version_id) or {}
        name = (meta.get("instance") or {}).get("name") or version_id
        if version_id in favs:
            favs.remove(version_id)
            self.log(i18n.t("fav.removed", name=name), "muted")
        else:
            favs.insert(0, version_id)
            self.log(i18n.t("fav.added", name=name), "ok")
        self.config_data.data["favorites"] = favs
        self.config_data.save()
        self.refresh_versions()

    def _version_dir_for_key(self, key: str) -> str:
        if key.startswith("@pack:"):
            return instances.instance_dir(self.config_data.game_dir, key[len("@pack:"):])
        return mojang.version_dir(self.config_data.game_dir, key)

    def _copy_version_path(self, version_id: str) -> None:
        path = self._version_dir_for_key(version_id)
        try:
            self.clipboard_clear()
            self.clipboard_append(path)
            self.log(i18n.t("menu.copy_path_done", path=path), "muted")
        except tk.TclError:
            pass

    # ------------------------------------------------------- 复制版本 / 导出整合包
    def _unique_instance_name(self, game_dir: str, base: str) -> str:
        taken = {str(item.get("name") or "") for item in instances.list_all(game_dir)}
        name = base
        index = 2
        while name in taken:
            name = f"{base}{index}"
            index += 1
        return name

    def copy_version(self, version_id: str | None = None) -> None:
        """复制当前版本的整个目录（PCL「复制版本」同款）。"""
        version_id = version_id or self.selected_version()
        if not version_id:
            messagebox.showinfo("复制版本", "先在左边选一个版本。")
            return
        if self.busy:
            messagebox.showinfo("复制版本", "正在忙别的，稍等一下。")
            return
        game_dir = self.config_data.game_dir
        inst = self.selected_instance()
        self.busy = True
        self.set_status(f"正在复制「{version_id}」…")
        try:
            if inst:
                data = {key: value for key, value in inst.items()
                        if key not in ("slug", "mtime", "name")}
                base = f"{inst.get('name') or version_id} - 副本"
                new_name = self._unique_instance_name(game_dir, base)
                data["copied_from"] = inst.get("name") or version_id
                data["source"] = "copy"
                data.pop("pcl", None)
                created = instances.create(game_dir, new_name, **data)
                data["name"] = new_name
                src = instances.instance_dir(game_dir, inst.get("slug") or "")
                dst = instances.instance_dir(game_dir, created["slug"])
                if os.path.isdir(src) and os.path.abspath(src) != os.path.abspath(dst):
                    shutil.copytree(src, dst, dirs_exist_ok=True)
                instances.save(game_dir, created["slug"], data)
                new_version = new_name
                target_dir = dst
            else:
                versions = os.path.join(game_dir, "versions")
                src = os.path.join(versions, version_id)
                if not os.path.isdir(src):
                    raise FileNotFoundError(f"版本目录不存在：{src}")
                base = f"{version_id} - 副本"
                new_version = base
                index = 2
                while os.path.exists(os.path.join(versions, new_version)):
                    new_version = f"{base}{index}"
                    index += 1
                target_dir = os.path.join(versions, new_version)
                shutil.copytree(src, target_dir)
                json_old = os.path.join(target_dir, version_id + ".json")
                if os.path.isfile(json_old):
                    with open(json_old, "r", encoding="utf-8") as handle:
                        try:
                            payload = json.load(handle)
                        except ValueError:
                            payload = None
                    if isinstance(payload, dict):
                        payload["id"] = new_version
                        with open(os.path.join(target_dir, new_version + ".json"), "w",
                                  encoding="utf-8") as handle:
                            json.dump(payload, handle, ensure_ascii=False, indent=2)
                        os.remove(json_old)
                    else:
                        os.replace(json_old,
                                   os.path.join(target_dir, new_version + ".json"))
                jar_old = os.path.join(target_dir, version_id + ".jar")
                if os.path.isfile(jar_old):
                    os.replace(jar_old, os.path.join(target_dir, new_version + ".jar"))
        except Exception as error:  # noqa: BLE001 - 用户操作失败要弹窗而不是崩
            self.busy = False
            self.set_status("复制失败")
            self.log(f"复制版本失败：{error}", "error")
            messagebox.showerror("复制版本失败", str(error))
            return
        finally:
            self.busy = False
        self.log(f"已复制成「{new_version}」→ {target_dir}", "ok")
        self.set_status(f"复制完成：{new_version}")
        self.config_data.data["version_id"] = new_version
        self.config_data.save()
        self.refresh_versions()
        if hasattr(self, "vset_name"):
            self._refresh_version_page()

    _EXPORT_SKIP = ("logs", "crash-reports", "cache", "natives", "libraries", "assets",
                    "versions", "downloads", "backups", "debug", "screenshots")

    def _export_entries(self, root_dir: str, include_saves: bool) -> list[tuple[str, str]]:
        found: list[tuple[str, str]] = []
        for current, dirs, files in os.walk(root_dir):
            rel = os.path.relpath(current, root_dir)
            if rel == ".":
                dirs[:] = [item for item in dirs if item.lower() not in self._EXPORT_SKIP]
            elif not include_saves and rel.lower() == "saves":
                dirs[:] = []
                continue
            for name in files:
                full = os.path.join(current, name)
                arc = name if rel == "." else os.path.join(rel, name)
                found.append((full, arc.replace("\\", "/")))
        return found

    def export_version_pack(self, version_id: str | None = None) -> None:
        """把当前版本打成 zip 快照（含 mods / 配置 / 可选存档），可以解压回去或发给朋友。"""
        version_id = version_id or self.selected_version()
        if not version_id:
            messagebox.showinfo("导出整合包", "先在左边选一个版本。")
            return
        if self.busy:
            messagebox.showinfo("导出整合包", "正在忙别的，稍等一下。")
            return
        root_dir = self.active_game_dir()
        if not os.path.isdir(root_dir):
            messagebox.showinfo("导出整合包", f"这个版本还没有独立目录：\n{root_dir}")
            return
        inst = self.selected_instance()
        display = (inst or {}).get("name") or version_id
        stamp = time.strftime("%Y%m%d")
        default_name = f"{display}-整合包-{stamp}.zip"
        path = filedialog.asksaveasfilename(
            parent=self, title="导出整合包快照", defaultextension=".zip",
            initialfile=default_name, initialdir=self.config_data.game_dir,
            filetypes=[("zip 压缩包", "*.zip")])
        if not path:
            return
        include_saves = messagebox.askyesno(
            "导出整合包", "连存档一起打包吗？\n\n选「是」会把 saves 也塞进去（可能几十 MB）。")
        entries = self._export_entries(root_dir, include_saves)
        if not entries:
            messagebox.showinfo("导出整合包", "这个目录里没有可导出的文件。")
            return
        total = 0
        for full, _arc in entries:
            try:
                total += os.path.getsize(full)
            except OSError:
                pass
        cancel = threading.Event()
        window = PackProgress(self, title="导出整合包", total_bytes=total,
                              on_cancel=cancel.set)
        self.busy = True

        manifest = {
            "format": "minelight-snapshot",
            "format_version": 1,
            "name": display,
            "version_id": version_id,
            "mc_version": (inst or {}).get("mc_version") or self._current_loader()[0],
            "loader": (inst or {}).get("loader", ""),
            "loader_label": (inst or {}).get("loader_label", ""),
            "loader_version": (inst or {}).get("loader_version", ""),
            "launch_version": (inst or {}).get("launch_version", version_id),
            "include_saves": include_saves,
            "file_count": len(entries) + 2,
            "created": time.strftime("%Y-%m-%d %H:%M:%S"),
            "launcher": f"MineLight {ML_VERSION}",
        }
        readme = (
            f"{display} —— MineLight 整合包快照\r\n"
            f"打包时间：{manifest['created']}    启动器：{manifest['launcher']}\r\n"
            f"Minecraft：{manifest['mc_version']}    "
            f"{manifest['loader_label']} {manifest['loader_version']}\r\n"
            f"是否含存档：{'是' if include_saves else '否'}\r\n\r\n"
            "怎么用：把本压缩包里的文件全部解压到目标版本的隔离目录，例如\r\n"
            "  <游戏目录>/versions/<版本 id>/\r\n"
            "或整合包实例目录 <游戏目录>/minelight/instances/<实例>/ ，覆盖同名文件即可。\r\n"
            "mods、config、options.txt 会就地生效；saves 里是存档。\r\n"
        )

        def work() -> None:
            done = 0
            try:
                with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as pack:
                    pack.writestr("minelight-pack.json",
                                  json.dumps(manifest, ensure_ascii=False, indent=2))
                    pack.writestr("README.txt", readme)
                    for full, arc in entries:
                        if cancel.is_set():
                            raise RuntimeError("用户取消")
                        pack.write(full, arc)
                        try:
                            done += os.path.getsize(full)
                        except OSError:
                            pass
                        self.post(window.update_stage, f"打包 {os.path.basename(full)}",
                                  min(0.99, done / max(total, 1)), "")
            except Exception as error:  # noqa: BLE001
                self.post(window.close)
                try:
                    if os.path.exists(path):
                        os.remove(path)
                except OSError:
                    pass
                self.post(self._export_done, None, str(error))
                return
            self.post(window.close)
            self.post(self._export_done, path, "")

        threading.Thread(target=work, daemon=True).start()

    def _export_done(self, path: str | None, error: str) -> None:
        self.busy = False
        if error:
            self.set_status("导出失败")
            self.log(f"导出整合包失败：{error}", "error")
            if error != "用户取消":
                messagebox.showerror("导出失败", error)
            return
        size = os.path.getsize(path) if path and os.path.exists(path) else 0
        self.set_status(f"已导出：{os.path.basename(path or '')}")
        self.log(f"整合包快照导出完成：{path}（{self._human_size(size)}）", "ok")
        messagebox.showinfo("导出完成",
                            f"已导出到：\n{path}\n\n大小 {self._human_size(size)}")

    def _version_menu(self, index: int, event) -> None:
        """版本卡片右键菜单（对齐 PCL：启动 / 设置 / 打开各目录 / 管理 / 改名 / 复制导出 / 删除）。"""
        if not self.version_ids or index >= len(self.version_ids):
            return
        version_id = self.version_ids[index]
        meta = self.version_meta.get(version_id, {})
        is_pcl = bool(meta.get("pcl"))
        is_pack = bool(meta.get("instance"))
        menu = tk.Menu(self, tearoff=0, bg=PANEL, fg=TEXT, bd=0,
                       activebackground=ACCENT, activeforeground=ACCENT_FG,
                       activeborderwidth=0)
        menu.add_command(label=i18n.t("menu.launch"), command=self.start_game)
        menu.add_command(label=i18n.t("menu.settings"),
                         command=lambda: self._show_page("version"))
        menu.add_command(label=i18n.t("menu.loader"),
                         command=lambda: self.open_loader_dialog(version_id))
        if self.is_favorite(version_id):
            menu.add_command(label=i18n.t("menu.fav_remove"),
                             command=lambda: self.toggle_favorite(version_id))
        else:
            menu.add_command(label=i18n.t("menu.fav_add"),
                             command=lambda: self.toggle_favorite(version_id))
        menu.add_separator()
        menu.add_command(label=i18n.t("menu.open_folder"),
                         command=lambda: self.open_subfolder(""))
        menu.add_command(label=i18n.t("menu.open_mods"),
                         command=lambda: self.open_subfolder("mods"))
        menu.add_command(label=i18n.t("menu.open_saves"),
                         command=lambda: self.open_subfolder("saves"))
        menu.add_command(label=i18n.t("menu.open_packs"),
                         command=lambda: self.open_subfolder("resourcepacks"))
        menu.add_command(label=i18n.t("menu.open_shaders"),
                         command=lambda: self.open_subfolder("shaderpacks"))
        menu.add_command(label=i18n.t("menu.open_logs"),
                         command=lambda: self.open_subfolder("logs"))
        menu.add_command(label=i18n.t("menu.open_screenshots"),
                         command=lambda: self.open_subfolder("screenshots"))
        menu.add_separator()
        menu.add_command(label=i18n.t("menu.manage_mods"), command=self.open_mods_dialog)
        menu.add_command(label=i18n.t("menu.manage_saves"), command=self.open_saves_dialog)
        menu.add_command(label=i18n.t("menu.backups"), command=self.open_backup_dialog)
        menu.add_command(label=i18n.t("menu.manage_packs"), command=self.open_packs_dialog)
        menu.add_command(label=i18n.t("menu.manage_shaders"), command=self.open_shaders_dialog)
        menu.add_separator()
        menu.add_command(label=i18n.t("menu.crash"), command=self.open_crash_dialog)
        menu.add_command(label=i18n.t("menu.open_crashes"),
                         command=lambda: self.open_subfolder("crash-reports"))
        menu.add_separator()
        if is_pcl:
            menu.add_command(label=i18n.t("menu.rename_pack"), state="disabled")
        elif is_pack:
            menu.add_command(label=i18n.t("menu.rename_pack"), command=self.rename_version)
        else:
            menu.add_command(label=i18n.t("menu.rename"), command=self.rename_version)
        menu.add_command(label=i18n.t("menu.copy_id"),
                         command=lambda: self._copy_version_id(version_id))
        menu.add_command(label=i18n.t("menu.copy_path"),
                         command=lambda: self._copy_version_path(version_id))
        menu.add_command(label=i18n.t("menu.copy"),
                         command=lambda: self.copy_version(version_id))
        menu.add_command(label=i18n.t("menu.export"),
                         command=lambda: self.export_version_pack(version_id))
        menu.add_separator()
        if is_pcl:
            menu.add_command(label=i18n.t("menu.pcl_readonly"), state="disabled")
        else:
            menu.add_command(label=i18n.t("menu.delete"), command=self.delete_version)
        try:
            menu.tk_popup(event.x_root, event.y_root)
        finally:
            menu.grab_release()

    def _migrate_version_key(self, old_id: str, new_id: str) -> None:
        """重命名后把按版本 id 存的设置 / 游玩记录一起搬到新 id。"""
        for key in ("version_settings", "play_stats"):
            bucket = self.config_data.data.get(key)
            if isinstance(bucket, dict) and old_id in bucket:
                bucket[new_id] = bucket.pop(old_id)

    def rename_version(self) -> None:
        """右键菜单「重命名」：普通版本改文件夹 + json；整合包只改显示名。"""
        if self.busy:
            messagebox.showinfo("提示", "有任务正在运行，请等它结束。")
            return
        if self.game is not None and self.game.is_running():
            messagebox.showwarning("提示", "游戏正在运行，先点「结束游戏」再改名。")
            return
        version_id = self.selected_version()
        if not version_id:
            messagebox.showwarning("提示", "先在左侧选一个要改名的版本。")
            return
        meta = self.version_meta.get(version_id) or {}
        if meta.get("pcl"):
            messagebox.showinfo("这是 PCL 的实例", i18n.t("rename.pcl_info"), parent=self)
            return
        game_dir = self.config_data.game_dir
        inst = self.selected_instance()
        if inst:
            slug = inst["slug"]
            current = str(inst.get("name") or "")
            new_name = simpledialog.askstring(
                i18n.t("rename.pack_title"), i18n.t("rename.pack_prompt"),
                initialvalue=current, parent=self)
            if new_name is None:
                return
            new_name = new_name.strip()
            if not new_name or new_name == current:
                return
            try:
                data = instances.read(game_dir, slug) or {}
                data["name"] = new_name
                instances.save(game_dir, slug, data)
            except OSError as error:
                messagebox.showerror(i18n.t("rename.pack_title"),
                                     i18n.t("rename.fail", error=error), parent=self)
                return
            self.log(i18n.t("rename.pack_done", name=new_name), "ok")
            self.refresh_versions()
            return
        new_id = simpledialog.askstring(
            i18n.t("rename.title"), i18n.t("rename.prompt"),
            initialvalue=version_id, parent=self)
        if new_id is None:
            return
        new_id = new_id.strip()
        if not new_id or new_id == version_id:
            return
        if not mojang.valid_version_id(new_id):
            messagebox.showwarning(i18n.t("rename.title"),
                                   i18n.t("rename.bad", name=new_id), parent=self)
            return
        if os.path.exists(mojang.version_dir(game_dir, new_id)):
            messagebox.showwarning(i18n.t("rename.title"),
                                   i18n.t("rename.exists", name=new_id), parent=self)
            return
        kids = mojang.dependents(game_dir, version_id)
        if kids and not messagebox.askyesno(
                i18n.t("rename.title"),
                i18n.t("rename.kids", kids="\n  ".join(kids)),
                icon="warning", default="no", parent=self):
            return
        try:
            mojang.rename_version(game_dir, version_id, new_id)
        except (OSError, ValueError) as error:
            messagebox.showerror(i18n.t("rename.title"),
                                 i18n.t("rename.fail", error=error), parent=self)
            return
        self._migrate_version_key(version_id, new_id)
        if self.config_data.data.get("version_id") == version_id:
            self.config_data.data["version_id"] = new_id
        self.config_data.save()
        self.log(i18n.t("rename.done", old=version_id, new=new_id), "ok")
        self.refresh_versions()

    # ---------------------------------------------------------------- 联机页
    def _build_online_page(self, parent) -> tk.Frame:
        page = tk.Frame(parent, bg=BG)
        page.grid_columnconfigure(0, weight=1)
        page.grid_rowconfigure(1, weight=1)
        head = self._page_head(page, i18n.t("online.title"), i18n.t("online.sub"))
        self._button(head, "刷新状态", self._refresh_servers, kind="ghost", pady=5).pack(
            side="right")

        body = tk.Frame(page, bg=BG)
        body.grid(row=1, column=0, sticky="nsew", padx=22, pady=(0, 16))
        body.grid_columnconfigure(0, weight=1)
        body.grid_columnconfigure(1, weight=0, minsize=320)
        body.grid_rowconfigure(0, weight=1)

        card = self._card(body)
        card.grid(row=0, column=0, sticky="nsew", padx=(0, 12))
        top = tk.Frame(card, bg=PANEL)
        top.pack(fill="x", padx=18, pady=(14, 4))
        self._label(top, "服务器列表", font=FONT_BOLD, bg=PANEL).pack(side="left")
        self._button(top, "添加服务器", self._server_add_dialog, kind="primary", pady=4).pack(
            side="right")
        self._button(top, "打开 servers.dat 目录", self._open_servers_folder, kind="ghost",
                     pady=4).pack(side="right", padx=(0, 8))
        # 计数提示单独一行：长文案和按钮挤同一行会互相裁切
        self.server_counter = self._label(card, "", font=FONT_SM, fg=MUTED, bg=PANEL)
        self.server_counter.pack(anchor="w", padx=18, pady=(0, 6))

        wrap = tk.Frame(card, bg=PANEL)
        wrap.pack(fill="both", expand=True, padx=18, pady=(0, 8))
        self.server_tree = ttk.Treeview(wrap, columns=("name", "addr", "status", "ping"),
                                        show="headings", style="ML.Treeview",
                                        selectmode="browse")
        for column, title, width, stretch, anchor in (
                ("name", "服务器", 128, True, "w"), ("addr", "地址", 168, True, "w"),
                ("status", "状态", 142, False, "w"), ("ping", "延迟", 54, False, "e")):
            self.server_tree.heading(column, text=title)
            self.server_tree.column(column, width=width, anchor=anchor, stretch=stretch)
        self.server_tree.pack(side="left", fill="both", expand=True)
        scroll = ttk.Scrollbar(wrap, orient="vertical", style="ML.Vertical.TScrollbar", command=self.server_tree.yview)
        scroll.pack(side="right", fill="y")
        self.server_tree.configure(yscrollcommand=scroll.set)
        self.server_tree.bind("<Double-1>", lambda _e: self._join_selected_server())
        self._server_menu = tk.Menu(self, tearoff=0, bg=PANEL_SOFT, fg=TEXT, bd=0,
                                    activebackground=ACCENT, activeforeground=ACCENT_FG)
        self._server_menu.add_command(label="进入这个服务器",
                                      command=self._join_selected_server)
        self._server_menu.add_command(label="复制地址", command=self._copy_server_address)
        self._server_menu.add_separator()
        self._server_menu.add_command(label="删除", command=self._delete_selected_server)
        self.server_tree.bind("<Button-3>", self._server_menu_popup)
        self._label(card, "双击一行直接启动游戏并进入这个服务器；PCL 建的 servers.dat 也能读。",
                    font=FONT_SM, fg=MUTED, bg=PANEL).pack(anchor="w", padx=18, pady=(0, 14))

        lan_card = self._card(body)
        lan_card.grid(row=0, column=1, sticky="nsew")
        self._label(lan_card, "局域网世界", font=FONT_BOLD, bg=PANEL).pack(
            anchor="w", padx=18, pady=(14, 4))
        self._label(lan_card, "同一 WiFi 下别人开了「对局域网开放」，这里就能扫到。",
                    font=FONT_SM, fg=MUTED, bg=PANEL, wraplength=270, justify="left").pack(
            anchor="w", padx=18)
        self.lan_button = self._button(lan_card, "扫描局域网世界",
                                       self._start_lan_scan, kind="primary")
        self.lan_button.pack(fill="x", padx=18, pady=(10, 8))
        self.lan_status = self._label(lan_card, "还没扫描", font=FONT_SM, fg=MUTED, bg=PANEL,
                                      wraplength=270, justify="left")
        self.lan_status.pack(anchor="w", padx=18)
        lan_wrap = tk.Frame(lan_card, bg=PANEL)
        lan_wrap.pack(fill="both", expand=True, padx=18, pady=(8, 14))
        self.lan_tree = ttk.Treeview(lan_wrap, columns=("name", "addr"), show="headings",
                                     style="ML.Treeview", selectmode="browse", height=6)
        for column, title, width, stretch, anchor in (("name", "世界", 170, True, "w"),
                                                      ("addr", "地址", 110, False, "w")):
            self.lan_tree.heading(column, text=title)
            self.lan_tree.column(column, width=width, anchor=anchor, stretch=stretch)
        self.lan_tree.pack(fill="both", expand=True)
        self.lan_tree.bind("<Double-1>", lambda _e: self._join_lan_world())
        self._lan_entries: dict[str, dict] = {}
        self._label(lan_card, "双击一行进入；扫不到就先确认防火墙放行 javaw.exe。",
                    font=FONT_SM, fg=MUTED, bg=PANEL, wraplength=270, justify="left").pack(
            anchor="w", padx=18, pady=(0, 14))

        self._server_entries: list[dict] = []
        self._page_wallpaper(page)
        return page

    def _open_servers_folder(self) -> None:
        path = self.active_game_dir()
        try:
            os.makedirs(path, exist_ok=True)
            os.startfile(path)  # noqa: S606
        except OSError as error:
            messagebox.showwarning("打不开目录", f"{path}\n\n{error}", parent=self)

    def _refresh_servers(self) -> None:
        tree = getattr(self, "server_tree", None)
        if tree is None:
            return
        tree.delete(*tree.get_children())
        game_dir = self.active_game_dir()
        try:
            self._server_entries = servers.load(game_dir)
        except OSError as error:
            self._server_entries = []
            self.log(f"读 servers.dat 失败：{error}", "warn")
        for index, item in enumerate(self._server_entries):
            tree.insert("", "end", iid=str(index),
                        values=(item["name"], item["ip"], "检测中…", ""))
        count = len(self._server_entries)
        self.server_counter.configure(
            text=f"{count} 个" if count else "还没有服务器，点右边「添加服务器」")
        if not count:
            return
        self.log(f"联机：读取到 {count} 个服务器，正在测延迟", "muted")

        def probe(index: int, item: dict) -> None:
            result = servers.ping(item["host"], item["port"])
            self.post(self._apply_server_ping, index, result)

        for index, item in enumerate(self._server_entries):
            threading.Thread(target=probe, args=(index, item), daemon=True).start()

    def _apply_server_ping(self, index: int, result: dict) -> None:
        tree = getattr(self, "server_tree", None)
        if tree is None or str(index) not in tree.get_children():
            return
        current = list(tree.item(str(index), "values"))
        if result.get("online"):
            current[2] = f"在线 {result.get('players', '')}".strip()
            current[3] = f"{result.get('latency', 0)} ms"
        else:
            current[2] = "连不上"
            current[3] = "—"
        tree.item(str(index), values=current)

    def _selected_server(self) -> dict | None:
        tree = getattr(self, "server_tree", None)
        if tree is None:
            return None
        picked = tree.selection()
        if not picked:
            return None
        try:
            return self._server_entries[int(picked[0])]
        except (ValueError, IndexError):
            return None

    def _server_menu_popup(self, event) -> None:
        row = self.server_tree.identify_row(event.y)
        if row:
            self.server_tree.selection_set(row)
        try:
            self._server_menu.tk_popup(event.x_root, event.y_root)
        finally:
            self._server_menu.grab_release()

    def _copy_server_address(self) -> None:
        item = self._selected_server()
        if item is None:
            return
        self.clipboard_clear()
        self.clipboard_append(item["ip"])
        self.log(f"已复制服务器地址：{item['ip']}", "muted")

    def _delete_selected_server(self) -> None:
        tree = self.server_tree
        picked = tree.selection()
        item = self._selected_server()
        if item is None:
            return
        if not messagebox.askyesno("删除服务器",
                                   f"从列表里去掉「{item['name']}」？\n\n只改 servers.dat，"
                                   "不影响游戏本身。", icon="warning", default="no",
                                   parent=self):
            return
        try:
            self._server_entries = servers.remove(self.active_game_dir(), int(picked[0]))
        except OSError as error:
            messagebox.showerror("删除失败", str(error), parent=self)
            return
        self.log(f"联机：删除服务器 {item['name']}", "muted")
        self._refresh_servers()

    def _server_add_dialog(self) -> None:
        window = tk.Toplevel(self)
        window.title("添加服务器")
        window.configure(bg=PANEL)
        window.transient(self)
        window.resizable(False, False)
        self._label(window, "名字（留空就用地址）", font=FONT_SM, fg=MUTED, bg=PANEL).pack(
            anchor="w", padx=16, pady=(14, 4))
        name_var = tk.StringVar()
        tk.Entry(window, textvariable=name_var, font=FONT, bg=PANEL_SOFT, fg=TEXT,
                 insertbackground=TEXT, relief="flat", bd=0, highlightthickness=1,
                 highlightbackground=LINE, highlightcolor=ACCENT, width=42).pack(
            fill="x", padx=16, ipady=5)
        self._label(window, "地址（IP 或域名，可带 :端口，默认 25565）",
                    font=FONT_SM, fg=MUTED, bg=PANEL).pack(anchor="w", padx=16, pady=(10, 4))
        addr_var = tk.StringVar()
        entry = tk.Entry(window, textvariable=addr_var, font=FONT, bg=PANEL_SOFT, fg=TEXT,
                         insertbackground=TEXT, relief="flat", bd=0, highlightthickness=1,
                         highlightbackground=LINE, highlightcolor=ACCENT, width=42)
        entry.pack(fill="x", padx=16, ipady=5)
        entry.focus_set()

        def commit(_event=None) -> None:
            address = addr_var.get().strip()
            if not address:
                messagebox.showinfo("提示", "地址不能为空。", parent=window)
                return
            host, port = servers.parse_address(address)
            if not host:
                messagebox.showinfo("提示", "地址看起来不对，检查一下。", parent=window)
                return
            try:
                self._server_entries = servers.add(self.active_game_dir(),
                                                   name_var.get(), f"{host}:{port}")
            except OSError as error:
                messagebox.showerror("添加失败", str(error), parent=window)
                return
            self.log(f"联机：添加服务器 {host}:{port}", "ok")
            window.destroy()
            self._refresh_servers()

        buttons = tk.Frame(window, bg=PANEL)
        buttons.pack(fill="x", padx=16, pady=14)
        self._button(buttons, "添加", commit, kind="primary").pack(side="right")
        self._button(buttons, "取消", window.destroy, kind="ghost").pack(side="right", padx=8)
        window.bind("<Return>", commit)
        window.bind("<Escape>", lambda _e: window.destroy())

    def _join_selected_server(self) -> None:
        item = self._selected_server()
        if item is None:
            messagebox.showinfo("提示", "先在列表里选一个服务器。", parent=self)
            return
        self._join_server(item["ip"])

    def _join_lan_world(self) -> None:
        picked = self.lan_tree.selection()
        if not picked:
            messagebox.showinfo("提示", "先扫一下，再双击一行。", parent=self)
            return
        item = self._lan_entries.get(picked[0])
        if item:
            self._join_server(item["ip"])

    def _join_server(self, address: str) -> None:
        if self.busy:
            messagebox.showinfo("提示", "有任务正在跑，等它结束再进服务器。", parent=self)
            return
        self.collect_settings()
        self.log(f"联机：准备进入 {address}", "muted")
        self.start_game(server=address)

    def _start_lan_scan(self) -> None:
        self.lan_button.configure(state="disabled", text="扫描中…")
        self.lan_status.configure(text="正在听 224.0.2.60:4445 的广播…", fg=MUTED)
        self.lan_tree.delete(*self.lan_tree.get_children())
        self._lan_entries.clear()

        def worker() -> None:
            found = servers.scan_lan(3.0)
            self.post(self._apply_lan_result, found)

        threading.Thread(target=worker, daemon=True).start()

    def _apply_lan_result(self, found: list[dict]) -> None:
        for index, item in enumerate(found):
            iid = str(index)
            self.lan_tree.insert("", "end", iid=iid, values=(item["name"], item["ip"]))
            self._lan_entries[iid] = item
        self.lan_button.configure(state="normal", text="扫描局域网世界")
        if found:
            self.lan_status.configure(text=f"扫到 {len(found)} 个世界，双击进入", fg=ACCENT)
            self.log(f"联机：扫到 {len(found)} 个局域网世界", "ok")
        else:
            self.lan_status.configure(
                text="没扫到。确认对方开了「对局域网开放」，且防火墙放行了 javaw.exe。",
                fg=MUTED)
            self.log("联机：这次没扫到局域网世界", "muted")

    # ---------------------------------------------------------------- 下载页
    def window_title_text(self) -> str:
        """自定义标题；没设就用默认的。"""
        custom = str((getattr(self, "config_data", None) and
                      self.config_data.data.get("window_title")) or "").strip()
        return custom or "MineLight 启动器"

    def apply_window_title(self) -> None:
        try:
            self.title(self.window_title_text())
        except tk.TclError:
            pass

    def _build_download_page(self, parent) -> tk.Frame:
        """PCL 版式：左边一列下载类别，右边是所选类别的说明 + 入口。"""
        page = tk.Frame(parent, bg=BG)
        page.grid_columnconfigure(0, weight=1)
        page.grid_rowconfigure(1, weight=1)
        self._page_head(page, i18n.t("download.title"), i18n.t("download.sub"))

        body = tk.Frame(page, bg=BG)
        body.grid(row=1, column=0, sticky="nsew", padx=16, pady=(6, 18))
        body.grid_columnconfigure(1, weight=1)
        body.grid_rowconfigure(0, weight=1)

        nav = tk.Frame(body, bg=PANEL, width=252)
        nav.grid(row=0, column=0, sticky="nsw")
        nav.grid_propagate(False)
        self._label(nav, i18n.t("download.nav"), font=FONT_BOLD,
                    bg=PANEL).pack(anchor="w", padx=16, pady=(14, 2))
        self._label(nav, i18n.t("dl.nav_hint"), font=("Microsoft YaHei UI", 8), fg=MUTED,
                    bg=PANEL, wraplength=214, justify="left").pack(anchor="w", padx=16)

        content = tk.Frame(body, bg=BG)
        content.grid(row=0, column=1, sticky="nsew", padx=(14, 0))
        content.grid_rowconfigure(0, weight=1)
        content.grid_columnconfigure(0, weight=1)

        categories = self._download_categories()
        nav_rows: list[dict] = []
        state = {"index": -1, "panel": None}

        def paint(index: int) -> None:
            """选中高亮：选中的用主色，其余跟随悬停。"""
            for position, row in enumerate(nav_rows):
                selected = position == index
                bg = PANEL_SOFT if selected else PANEL
                fg = ACCENT if selected else TEXT
                try:
                    row["frame"].configure(bg=bg)
                    row["bar"].configure(bg=ACCENT if selected else bg)
                    row["title"].configure(bg=bg, fg=fg)
                    row["box"].configure(bg=bg)
                except tk.TclError:
                    pass

        def hover(index: int, inside: bool) -> None:
            if state["index"] == index:
                return
            frame = nav_rows[index]["frame"]
            try:
                frame.configure(bg=self._pt_color(frame, 14 if inside else 0)
                                 or (CARD_HOVER if inside else PANEL))
            except tk.TclError:
                pass

        def show(index: int) -> None:
            if not (0 <= index < len(categories)):
                return
            state["index"] = index
            paint(index)
            if state["panel"] is not None:
                state["panel"].destroy()
            state["panel"] = self._download_panel(content, categories[index])
            state["panel"].grid(row=0, column=0, sticky="nsew")

        for position, item in enumerate(categories):
            frame = tk.Frame(nav, bg=PANEL, cursor="hand2")
            frame.pack(fill="x", padx=8, pady=2)
            bar = tk.Frame(frame, bg=PANEL, width=3)
            bar.pack(side="left", fill="y")
            box = tk.Frame(frame, bg=PANEL)
            box.pack(side="left", fill="x", expand=True, padx=(10, 8), pady=9)
            title = tk.Label(box, text=item["title"], bg=PANEL, fg=TEXT,
                             font=("Microsoft YaHei UI", 10), anchor="w",
                             justify="left")
            title.pack(fill="x")
            nav_rows.append({"frame": frame, "bar": bar, "title": title, "box": box})
            for widget in (frame, bar, box, title):
                widget.bind("<Button-1>", lambda _event, i=position: show(i))
                widget.bind("<Enter>", lambda _event, i=position: hover(i, True))
                widget.bind("<Leave>", lambda _event, i=position: hover(i, False))

        show(0)
        self._page_wallpaper(page)
        return page

    def _download_categories(self) -> list[dict]:
        """下载页左边那一列；右边面板按这里的字段渲染。"""
        return [
            {"key": "game", "title": i18n.t("dl.game"), "short": i18n.t("dl.game_desc"),
             "desc": i18n.t("dl.game_desc"),
             "tips": (i18n.t("dl.tip1"), i18n.t("dl.tip4")),
             "action": i18n.t("dl.do_game"), "command": self.open_install_dialog,
             "count_dir": None, "embed_type": "install"},
            {"key": "mods", "title": i18n.t("dl.mods"), "short": i18n.t("dl.mods_desc"),
             "desc": i18n.t("dl.mods_desc"),
             "tips": (i18n.t("dl.tip3"), i18n.t("dl.tip_drag")),
             "action": i18n.t("dl.do_mods"), "command": self.open_mod_search_dialog,
             "count_dir": "mods", "embed_type": "mod"},
            {"key": "pack", "title": i18n.t("dl.pack"), "short": i18n.t("dl.pack_desc"),
             "desc": i18n.t("dl.pack_desc"),
             "tips": (i18n.t("dl.tip1"), i18n.t("dl.tip_drag")),
             "action": i18n.t("dl.do_pack"), "command": self.open_pack_search_dialog,
             "count_dir": None, "embed_type": "modpack"},
            {"key": "packs", "title": i18n.t("dl.packs"), "short": i18n.t("dl.packs_desc"),
             "desc": i18n.t("dl.packs_desc"),
             "tips": (i18n.t("dl.tip2"), i18n.t("dl.tip_drag")),
             "action": i18n.t("dl.do_packs"), "command": self.open_resourcepack_search_dialog,
             "count_dir": "resourcepacks", "suffix": ".zip", "embed_type": "resourcepack"},
            {"key": "shaders", "title": i18n.t("dl.shaders"), "short": i18n.t("dl.shaders_desc"),
             "desc": i18n.t("dl.shaders_desc"),
             "tips": (i18n.t("dl.tip2"), i18n.t("dl.tip3")),
             "action": i18n.t("dl.do_shaders"), "command": self.open_shader_search_dialog,
             "count_dir": "shaderpacks", "suffix": ".zip", "embed_type": "shader"},
            {"key": "manage", "title": i18n.t("dl.manage_mods"),
             "short": i18n.t("dl.manage_mods_desc"), "desc": i18n.t("dl.manage_mods_desc"),
             "tips": (i18n.t("dl.tip_drag"), i18n.t("dl.tip4")),
             "action": i18n.t("dl.do_manage"), "command": self.open_mods_dialog,
             "count_dir": "mods", "embed_type": "manage"},
        ]

    def _download_panel(self, parent, item: dict) -> tk.Frame:
        """下载页右侧：大标题 + 说明 + 小贴士 + 入口按钮 + 当前版本已装数量。

        模组 / 整合包 / 资源包 / 光影这四个类别，说明下面直接就是搜索面板本身，
        和单独开窗口是同一套界面（PCL 也是这么排的）。
        """
        panel = tk.Frame(parent, bg=PANEL)
        if item.get("embed_type"):
            self._download_embedded_panel(panel, item)
            return panel
        pad = tk.Frame(panel, bg=PANEL)
        pad.pack(fill="x", padx=22, pady=(20, 0))
        self._label(pad, item["title"], font=FONT_TITLE, bg=PANEL).pack(anchor="w")
        self._label(pad, item["desc"], font=FONT_SM, fg=MUTED, bg=PANEL, wraplength=560,
                    justify="left").pack(anchor="w", pady=(8, 0))

        version_id = self.selected_version()
        count_line = ""
        if item.get("count_dir"):
            if not version_id:
                count_line = i18n.t("dl.need_version")
            else:
                try:
                    game_dir = self.active_game_dir()
                except Exception:  # noqa: BLE001 - 没选版本时不该弹窗
                    game_dir = ""
                suffix = item.get("suffix")
                folder = os.path.join(game_dir, item["count_dir"]) if game_dir else ""
                if suffix:
                    number = self._count_items(
                        folder, lambda name: name.lower().endswith(suffix))
                else:
                    number = self._count_items(
                        folder, lambda name: name.lower().endswith((".jar", ".jar.disabled")))
                count_line = i18n.t("dl.count", n=number)
        if count_line:
            self._label(pad, count_line, font=FONT_SM, fg=ACCENT,
                        bg=PANEL).pack(anchor="w", pady=(8, 0))

        tips = tk.Frame(panel, bg=PANEL)
        tips.pack(fill="x", padx=22, pady=(18, 0))
        self._label(tips, i18n.t("dl.tips"), font=("Microsoft YaHei UI", 10, "bold"),
                    bg=PANEL).pack(anchor="w")
        for line in item.get("tips") or ():
            self._label(tips, line, font=FONT_SM, fg=MUTED, bg=PANEL, wraplength=600,
                        justify="left").pack(anchor="w", pady=(5, 0))

        actions = tk.Frame(panel, bg=PANEL)
        actions.pack(fill="x", padx=22, pady=(20, 0))
        button = self._button(actions, item["action"], item["command"], kind="primary")
        button.configure(pady=10)
        button.pack(side="left")
        if item["key"] in ("game", "pack"):
            self._label(actions, i18n.t("dl.tip_drag"), font=("Microsoft YaHei UI", 8),
                        fg=MUTED, bg=PANEL).pack(side="left", padx=(12, 0))
        elif not version_id:
            self._button(actions, i18n.t("dl.go"),
                         lambda: self._show_page("launch"), kind="ghost").pack(
                side="left", padx=(12, 0))
        return panel

    def _download_embedded_panel(self, panel: tk.Frame, item: dict) -> None:
        """下载页右侧的搜索面板：一行标题 + 说明 + 计数，下面整块是搜索界面。"""
        head = tk.Frame(panel, bg=PANEL)
        head.pack(fill="x", padx=(12, 12), pady=(14, 0))
        self._label(head, item["title"], font=FONT_BOLD, bg=PANEL).pack(side="left")
        self._button(head, i18n.t("dl.new_window"), item["command"],
                     kind="ghost").pack(side="right")
        self._label(panel, item["desc"], font=FONT_SM, fg=MUTED, bg=PANEL,
                    wraplength=720, justify="left").pack(anchor="w", padx=14, pady=(4, 0))

        version_id = self.selected_version()
        if item.get("count_dir") and item.get("embed_type") != "manage":
            if not version_id:
                tail = i18n.t("dl.need_version")
            else:
                try:
                    game_dir = self.active_game_dir()
                except Exception:  # noqa: BLE001 - 没选版本时不该弹窗
                    game_dir = ""
                suffix = item.get("suffix")
                folder = os.path.join(game_dir, item["count_dir"]) if game_dir else ""
                if suffix:
                    number = self._count_items(
                        folder, lambda name: name.lower().endswith(suffix))
                else:
                    number = self._count_items(
                        folder, lambda name: name.lower().endswith((".jar", ".jar.disabled")))
                tail = i18n.t("dl.count", n=number)
            self._label(panel, tail, font=FONT_SM, fg=ACCENT, bg=PANEL).pack(
                anchor="w", padx=14, pady=(3, 0))

        if item["embed_type"] == "install":
            self._label(panel, i18n.t("dl.install_hint"), font=FONT_SM, fg=MUTED,
                        bg=PANEL, wraplength=720, justify="left").pack(
                anchor="w", padx=14, pady=(3, 0))

        host = tk.Frame(panel, bg=PANEL)
        host.pack(fill="both", expand=True, pady=(6, 0))
        try:
            if item["embed_type"] == "install":
                self.open_install_dialog(embed_into=host)
            elif item["embed_type"] == "manage":
                self.open_mods_dialog(embed_into=host)
            else:
                self.open_mod_search_dialog(initial_type=item["embed_type"], parent=panel,
                                            embed_into=host)
        except Exception as error:  # noqa: BLE001 - 面板挂了也别把整页拖死
            self._label(host, f"面板加载失败：{error}", font=FONT_SM, fg=WARN,
                        bg=PANEL, wraplength=700, justify="left").pack(
                anchor="w", padx=14, pady=10)

    # ---------------------------------------------------------------- 设置页
    def _build_settings_page(self, parent) -> tk.Frame:
        page = tk.Frame(parent, bg=BG)
        page.grid_columnconfigure(0, weight=1)
        page.grid_rowconfigure(1, weight=1)
        head = self._page_head(page, i18n.t("settings.title"), i18n.t("settings.sub"))
        self._button(head, i18n.t("settings.save"), self.collect_settings,
                     kind="primary", pady=5).pack(
            side="right")

        body, holder = self._make_scroll_host(page)

        # 游戏设置
        game_card = self._card(holder)
        game_card.pack(fill="x", pady=(0, 12))
        self._section_title(game_card, i18n.t("set.game"))
        grid = tk.Frame(game_card, bg=PANEL)
        grid.pack(fill="x", padx=18, pady=(0, 16))
        grid.grid_columnconfigure(1, weight=1)

        self._label(grid, i18n.t("set.memory"), font=FONT_SM, fg=MUTED, bg=PANEL).grid(
            row=0, column=0, sticky="w")
        self.memory_var = tk.StringVar(
            value=str(self.config_data.data.get("memory_mb") or 4096))
        mem_spin = tk.Spinbox(grid, from_=512, to=65536, increment=512, width=10,
                              textvariable=self.memory_var, font=FONT, bg=PANEL_SOFT, fg=TEXT,
                              buttonbackground=PANEL_SOFT, insertbackground=TEXT,
                              relief="flat", bd=0, highlightthickness=0)
        mem_spin.grid(row=1, column=0, sticky="w", pady=(2, 0))

        self._label(grid, i18n.t("set.java"), font=FONT_SM, fg=MUTED, bg=PANEL).grid(
            row=0, column=1, sticky="w", padx=(18, 0))
        java_row = tk.Frame(grid, bg=PANEL)
        java_row.grid(row=1, column=1, sticky="we", padx=(18, 0), pady=(2, 0))
        self.java_var = tk.StringVar(value=self.config_data.data.get("java_path") or "")
        self._entry(java_row, self.java_var).pack(side="left", fill="x", expand=True, ipady=5)
        self._button(java_row, i18n.t("set.browse"), self.pick_java, kind="ghost").pack(side="left", padx=(8, 0))

        self._label(grid, i18n.t("set.window"), font=FONT_SM, fg=MUTED,
                    bg=PANEL).grid(row=2, column=0, columnspan=2, sticky="w", pady=(14, 0))
        size_row = tk.Frame(grid, bg=PANEL)
        size_row.grid(row=3, column=0, columnspan=2, sticky="w", pady=(2, 0))
        self.width_var = tk.StringVar(value=str(self.config_data.data.get("width") or ""))
        self.height_var = tk.StringVar(value=str(self.config_data.data.get("height") or ""))
        for var, hint in ((self.width_var, i18n.t("set.w")),
                          (self.height_var, i18n.t("set.h"))):
            self._entry(size_row, var, width=7).pack(side="left", ipady=5)
            self._label(size_row, hint, font=FONT_SM, fg=MUTED,
                        bg=PANEL).pack(side="left", padx=(4, 12))

        # 下载设置
        net_card = self._card(holder)
        net_card.pack(fill="x", pady=(0, 12))
        self._section_title(net_card, i18n.t("set.net"))
        net_grid = tk.Frame(net_card, bg=PANEL)
        net_grid.pack(fill="x", padx=18, pady=(0, 16))
        net_grid.grid_columnconfigure(1, weight=1)

        self._label(net_grid, i18n.t("set.source"), font=FONT_SM, fg=MUTED,
                    bg=PANEL).grid(
            row=0, column=0, sticky="w")
        src_map = source_labels()
        self.source_var = tk.StringVar(
            value=src_map.get(self.config_data.source, src_map["auto"]))
        combo = ttk.Combobox(net_grid, textvariable=self.source_var,
                             values=list(src_map.values()), state="readonly",
                             style="ML.TCombobox", font=FONT_SM, width=24)
        combo.grid(row=1, column=0, sticky="w", pady=(2, 0))
        combo.bind("<<ComboboxSelected>>", lambda _event: self._save_source())

        self.label_proxy = self._label(net_grid, i18n.t("set.proxy"), font=FONT_SM,
                                       fg=MUTED, bg=PANEL)
        self.label_proxy.grid(row=0, column=1, sticky="w", padx=(18, 0))
        proxy_row = tk.Frame(net_grid, bg=PANEL)
        proxy_row.grid(row=1, column=1, sticky="we", padx=(18, 0), pady=(2, 0))
        self.proxy_var = tk.StringVar(value=self.config_data.data.get("proxy") or "")
        proxy_entry = self._entry(proxy_row, self.proxy_var)
        proxy_entry.pack(side="left", fill="x", expand=True, ipady=5)
        proxy_entry.bind("<Return>", lambda _event: self._save_proxy())
        proxy_entry.bind("<FocusOut>", lambda _event: self._save_proxy())
        self._label(proxy_row, "http://127.0.0.1:7890", font=FONT_SM, fg=MUTED,
                    bg=PANEL).pack(side="left", padx=(8, 0))

        bench_row = tk.Frame(net_grid, bg=PANEL)
        bench_row.grid(row=2, column=0, columnspan=2, sticky="w", pady=(12, 0))
        self.bench_button = self._button(bench_row, i18n.t("set.bench"),
                                         self._benchmark_sources, kind="ghost")
        self.bench_button.pack(side="left")
        self.bench_result = self._label(bench_row, "", font=FONT_SM, fg=MUTED, bg=PANEL)
        self.bench_result.pack(side="left", padx=(10, 0))
        self._refresh_bench_label()

        # 外观
        look_card = self._card(holder)
        look_card.pack(fill="x", pady=(0, 12))
        self._section_title(look_card, i18n.t("set.look"))
        scale_row = tk.Frame(look_card, bg=PANEL)
        scale_row.pack(fill="x", padx=18, pady=(0, 16))
        self._label(scale_row, i18n.t("set.ui_scale"), font=FONT_SM, fg=MUTED,
                    bg=PANEL).pack(side="left")
        try:
            current_scale = float(self.config_data.data.get("ui_scale") or 1.0)
        except (TypeError, ValueError):
            current_scale = 1.0
        self.ui_scale_var = tk.StringVar(value=ui_scale_label(current_scale))
        scale_combo = ttk.Combobox(
            scale_row, textvariable=self.ui_scale_var,
            values=[ui_scale_label(s) for s in UI_SCALE_CHOICES], state="readonly",
            style="ML.TCombobox", font=FONT_SM, width=8)
        scale_combo.pack(side="left", padx=(10, 0))
        scale_combo.bind("<<ComboboxSelected>>", lambda _event: self._save_ui_scale())
        self._label(scale_row, i18n.t("set.ui_scale_hint"), font=FONT_SM, fg=MUTED,
                    bg=PANEL).pack(side="left", padx=(10, 0))
        look_row = tk.Frame(look_card, bg=PANEL)
        look_row.pack(fill="x", padx=18, pady=(0, 16))
        self._label(look_row, i18n.t("set.theme"), font=FONT_SM, fg=MUTED,
                    bg=PANEL).pack(side="left")
        theme_map = theme_labels()
        self.theme_var = tk.StringVar(value=theme_map.get(CURRENT_THEME, theme_map["light"]))
        theme_combo = ttk.Combobox(look_row, textvariable=self.theme_var,
                                   values=list(theme_map.values()), state="readonly",
                                   style="ML.TCombobox", font=FONT_SM, width=20)
        theme_combo.pack(side="left", padx=(10, 0))
        theme_combo.bind("<<ComboboxSelected>>", lambda _event: self._save_theme())
        self._label(look_row, i18n.t("set.theme_hint"), font=FONT_SM, fg=MUTED,
                    bg=PANEL).pack(side="left", padx=(10, 0))

        # 外观 → 自定义背景图
        wp_row = tk.Frame(look_card, bg=PANEL)
        wp_row.pack(fill="x", padx=18, pady=(0, 10))
        self._label(wp_row, i18n.t("set.wallpaper"), font=FONT_SM, fg=MUTED,
                    bg=PANEL).pack(side="left")
        self.wallpaper_state = self._label(wp_row, "", font=("Microsoft YaHei UI", 8),
                                           fg=MUTED, bg=PANEL)
        self.wallpaper_state.pack(side="left", padx=(10, 12))
        self._button(wp_row, i18n.t("set.wallpaper_clear"), self.clear_wallpaper,
                     kind="ghost").pack(side="right")
        self._button(wp_row, i18n.t("set.wallpaper_pick"), self.pick_wallpaper,
                     kind="ghost").pack(side="right", padx=(0, 8))

        tune_row = tk.Frame(look_card, bg=PANEL)
        tune_row.pack(fill="x", padx=18, pady=(0, 12))
        self.dim_label = self._label(tune_row, i18n.t("set.wallpaper_dim"), font=FONT_SM,
                                     fg=MUTED, bg=PANEL)
        self.dim_label.pack(side="left")
        self.dim_var = tk.IntVar(value=self.wallpaper_dim)
        ttk.Scale(tune_row, from_=0, to=85, orient="horizontal", variable=self.dim_var,
                  length=132, style="ML.Horizontal.TScale",
                  command=self._save_wallpaper_tuning).pack(side="left", padx=(8, 22))
        self.blur_label = self._label(tune_row, i18n.t("set.wallpaper_blur"), font=FONT_SM,
                                      fg=MUTED, bg=PANEL)
        self.blur_label.pack(side="left")
        self.blur_var = tk.IntVar(value=self.wallpaper_blur)
        ttk.Scale(tune_row, from_=0, to=24, orient="horizontal", variable=self.blur_var,
                  length=110, style="ML.Horizontal.TScale",
                  command=self._save_wallpaper_tuning).pack(side="left", padx=(8, 0))
        self._label(look_card, i18n.t("set.wallpaper_hint"),
                    font=("Microsoft YaHei UI", 8), fg=MUTED, bg=PANEL,
                    wraplength=680, justify="left").pack(anchor="w", padx=18, pady=(0, 14))
        self._update_wallpaper_tuning_labels()
        self._refresh_wallpaper_state()

        # 启动器行为
        opt_card = self._card(holder)
        opt_card.pack(fill="x", pady=(0, 12))
        self._section_title(opt_card, i18n.t("settings.launcher"))
        opts = self.launcher_options()
        opt_pad = tk.Frame(opt_card, bg=PANEL)
        opt_pad.pack(fill="x", padx=18, pady=(0, 14))

        def opt_row(text: str, var, hint: str) -> None:
            row = tk.Frame(opt_pad, bg=PANEL)
            row.pack(fill="x", pady=(0, 2))
            tk.Checkbutton(row, text=text, variable=var, bg=PANEL, fg=TEXT,
                           activebackground=PANEL, activeforeground=TEXT,
                           selectcolor=PANEL_SOFT, font=FONT_SM, bd=0,
                           highlightthickness=0,
                           command=self._save_launcher_options).pack(side="left")
            self._label(row, hint, font=("Microsoft YaHei UI", 8), fg=MUTED,
                        bg=PANEL).pack(side="left", padx=(10, 0))

        self.opt_sound_var = tk.BooleanVar(value=bool(opts.get("sound", True)))
        opt_row(i18n.t("settings.opt_sound"), self.opt_sound_var,
                i18n.t("settings.opt_sound_hint"))
        self.opt_close_confirm_var = tk.BooleanVar(value=bool(opts.get("confirm_close", False)))
        opt_row(i18n.t("settings.opt_confirm"), self.opt_close_confirm_var,
                i18n.t("settings.opt_confirm_hint"))
        self.opt_collapse_var = tk.BooleanVar(
            value=bool(self.config_data.data.get("close_log_on_launch", True)))
        opt_row(i18n.t("settings.opt_collapse"), self.opt_collapse_var,
                i18n.t("settings.opt_collapse_hint"))

        lang_row = tk.Frame(opt_pad, bg=PANEL)
        lang_row.pack(fill="x", pady=(8, 0))
        self._label(lang_row, i18n.t("settings.language"), font=FONT_SM, fg=MUTED,
                    bg=PANEL).pack(side="left")
        self.language_var = tk.StringVar(
            value=i18n.label_of(str(self.config_data.data.get("language") or "zh")))
        lang_combo = ttk.Combobox(lang_row, textvariable=self.language_var,
                                  values=list(i18n.LANG_LABELS.values()), state="readonly",
                                  style="ML.TCombobox", font=FONT_SM, width=14)
        lang_combo.pack(side="left", padx=(10, 0))
        lang_combo.bind("<<ComboboxSelected>>", lambda _event: self._save_language())
        self._label(lang_row, i18n.t("settings.language_hint"), font=("Microsoft YaHei UI", 8),
                    fg=MUTED, bg=PANEL).pack(side="left", padx=(10, 0))

        title_row = tk.Frame(opt_pad, bg=PANEL)
        title_row.pack(fill="x", pady=(12, 0))
        self._label(title_row, i18n.t("settings.window_title"), font=FONT_SM, fg=MUTED,
                    bg=PANEL).pack(side="left")
        self.window_title_var = tk.StringVar(
            value=str(self.config_data.data.get("window_title") or ""))
        title_entry = self._entry(title_row, self.window_title_var)
        title_entry.pack(side="left", fill="x", expand=True, padx=(10, 8), ipady=5)
        title_entry.bind("<Return>", lambda _event: self._save_window_title())
        title_entry.bind("<FocusOut>", lambda _event: self._save_window_title())
        self._button(title_row, i18n.t("settings.window_title_save"),
                     self._save_window_title, kind="ghost").pack(side="left")
        self._label(opt_pad, i18n.t("settings.window_title_hint"),
                    font=("Microsoft YaHei UI", 8), fg=MUTED, bg=PANEL).pack(
            anchor="w", pady=(4, 0))

        opt_row_btns = tk.Frame(opt_pad, bg=PANEL)
        opt_row_btns.pack(fill="x", pady=(8, 0))
        self._button(opt_row_btns, i18n.t("settings.preview"),
                     lambda: (sound.set_muted(False), sound.play("ok")),
                     kind="ghost").pack(side="left")
        self._label(opt_row_btns, i18n.t("settings.preview_hint"), font=FONT_SM,
                    fg=MUTED, bg=PANEL).pack(side="left", padx=(10, 0))

        # 主页公告
        ann_card = self._card(holder)
        ann_card.pack(fill="x", pady=(0, 12))
        self._section_title(ann_card, i18n.t("settings.announce"))
        data = self.announce()
        ann_pad = tk.Frame(ann_card, bg=PANEL)
        ann_pad.pack(fill="x", padx=18, pady=(0, 16))
        self._label(ann_pad, i18n.t("set.ann_title"), font=FONT_SM, fg=MUTED,
                    bg=PANEL).pack(anchor="w")
        self.ann_title_var = tk.StringVar(value=str(data.get("title") or ""))
        self._entry(ann_pad, self.ann_title_var).pack(fill="x", ipady=5, pady=(2, 10))
        self._label(ann_pad, i18n.t("set.ann_text"), font=FONT_SM, fg=MUTED,
                    bg=PANEL).pack(anchor="w")
        ann_box = tk.Frame(ann_pad, bg=PANEL_SOFT)
        ann_box.pack(fill="x", pady=(2, 10))
        self.ann_text = tk.Text(ann_box, height=6, bg=PANEL_SOFT, fg=TEXT, bd=0, relief="flat",
                                wrap="word", font=("Microsoft YaHei UI", 9), padx=10, pady=8,
                                insertbackground=TEXT)
        self.ann_text.pack(fill="x")
        self.ann_text.insert("1.0", str(data.get("text") or ""))
        ann_foot = tk.Frame(ann_pad, bg=PANEL)
        ann_foot.pack(fill="x")
        self.ann_show_var = tk.BooleanVar(value=bool(data.get("show", True)))
        tk.Checkbutton(ann_foot, text=i18n.t("set.ann_show"), variable=self.ann_show_var,
                       bg=PANEL, fg=TEXT, activebackground=PANEL, activeforeground=TEXT,
                       selectcolor=PANEL_SOFT, font=FONT_SM, bd=0,
                       highlightthickness=0).pack(side="left")
        self._button(ann_foot, i18n.t("set.ann_save"), self._save_announce,
                     kind="primary").pack(side="right")
        self._button(ann_foot, i18n.t("set.ann_preview"),
                     lambda: self.open_announce_dialog(True),
                     kind="ghost").pack(side="right", padx=(0, 8))
        self._button(ann_foot, i18n.t("set.ann_reset"), self._reset_announce,
                     kind="ghost").pack(
            side="right", padx=(0, 8))
        self.ann_hint = self._label(ann_pad, i18n.t("set.ann_hint"),
                                    font=FONT_SM, fg=MUTED, bg=PANEL)
        self.ann_hint.pack(anchor="w", pady=(8, 0))

        save_row = tk.Frame(holder, bg=BG)
        save_row.pack(fill="x", pady=(0, 20))
        self._label(save_row, i18n.t("set.footer"),
                    font=FONT_SM, fg=MUTED, bg=BG).pack(side="left")
        self._bind_wheel_tree(holder)
        self._page_wallpaper(page)
        return page

    # ---------------------------------------------------------------- 关于页
    def _build_about_page(self, parent) -> tk.Frame:
        page = tk.Frame(parent, bg=BG)
        page.grid_columnconfigure(0, weight=1)
        page.grid_rowconfigure(1, weight=1)
        self._page_head(page, i18n.t("about.title"), i18n.t("about.sub"))

        body = tk.Frame(page, bg=BG)
        body.grid(row=1, column=0, sticky="nsew", padx=22, pady=(6, 18))

        card = self._card(body)
        card.pack(fill="x", pady=(0, 12))
        pad = tk.Frame(card, bg=PANEL)
        pad.pack(fill="x", padx=18, pady=16)
        self._label(pad, f"MineLight  v{ML_VERSION}", font=("Microsoft YaHei UI", 15, "bold"),
                    bg=PANEL).pack(anchor="w")
        self._label(pad, "纯 Python + Tkinter 写的自研启动器，界面照 PCL 的布局做的；"
                        "功能和 PCL 共用同一个 .minecraft。",
                    font=FONT_SM, fg=MUTED, bg=PANEL, wraplength=640,
                    justify="left").pack(anchor="w", pady=(8, 0))
        for text in (
            "· 游戏目录：" + self.config_data.game_dir,
            "· 版本隔离：每个版本的 mods / 存档 / 日志都在 versions\\<版本 id> 里",
            "· PCL 建的实例标着「PCL」，这里只读取不删，删除请回 PCL",
            "· 下载源与代理在「设置」里改，整合包和模组走同一套",
        ):
            self._label(pad, text, font=FONT_SM, fg=MUTED, bg=PANEL, wraplength=660,
                        justify="left").pack(anchor="w", pady=(4, 0))

        row = tk.Frame(body, bg=BG)
        row.pack(fill="x")
        self._button(row, "打开游戏目录", self.open_game_folder, kind="ghost").pack(side="left")
        self._button(row, "打开程序目录", self.open_app_folder, kind="ghost").pack(
            side="left", padx=(8, 0))
        self._button(row, "清空日志", self.clear_log, kind="ghost").pack(side="left", padx=(8, 0))
        self._page_wallpaper(page)
        return page

    # -------------------------------------------------------------- 日志/进度
    def toggle_log(self, force=None) -> None:
        show = (not self.log_open) if force is None else bool(force)
        self.log_open = show
        if show:
            self.log_panel.grid(row=1, column=1, sticky="ew")
            self.log_toggle.configure(text=i18n.t("launch.hide_log"))
        else:
            self.log_panel.grid_remove()
            self.log_toggle.configure(text=i18n.t("launch.show_log"))
        # 日志面板一伸一收，页面高度全变了，壁纸要按新位置重裁
        if getattr(self, "wallpaper_path", ""):
            self.after(120, self._refresh_wallpaper)

    def clear_log(self) -> None:
        self._log_history.clear()
        self.log_text.configure(state="normal")
        self.log_text.delete("1.0", "end")
        self.log_text.configure(state="disabled")

    def _apply_ui_scale(self) -> float:
        """按配置的 ui_scale 调整 Tk 度量（字体/点尺寸控件整体缩放），返回实际系数。

        基准 DPI 取系统真实值，保证重复调用（建窗 + 构建设置页）结果幂等。
        """
        try:
            scale = float(self.config_data.data.get("ui_scale") or 1.0)
        except (TypeError, ValueError):
            scale = 1.0
        scale = min(1.5, max(0.9, scale))
        try:
            dpi = _system_dpi() or 96.0
            self.tk.call("tk", "scaling", dpi / 72.0 * scale)
        except tk.TclError:
            pass
        return scale

    def _save_ui_scale(self) -> None:
        label = self.ui_scale_var.get()
        try:
            value = float(label.strip().rstrip("%")) / 100.0
        except ValueError:
            return
        value = min(1.5, max(0.9, value))
        current = float(self.config_data.data.get("ui_scale") or 1.0)
        if abs(value - current) < 0.001:
            return
        self.config_data.data["ui_scale"] = value
        self.config_data.save()
        self._apply_ui_scale()
        # 别在 Combobox 事件里直接拆控件，等这一轮事件处理完再重建
        self.after(20, self._after_scale_rebuild)

    def _after_scale_rebuild(self) -> None:
        self._rebuild_ui()
        self.log(i18n.t("log.ui_scale",
                        n=int(round(float(self.config_data.data.get("ui_scale") or 1.0) * 100))),
                 "ok")

    def _save_theme(self) -> None:
        label = self.theme_var.get()
        key = next((name for name, text in theme_labels().items() if text == label), "light")
        if key == CURRENT_THEME:
            return
        current = self.selected_version()
        if current:
            self.config_data.data["version_id"] = current
        self.config_data.data["theme"] = key
        self.config_data.save()
        use_theme(key)
        # 别在 Combobox 自己的事件里拆控件，等这一轮事件处理完再重建
        self.after(20, self._after_theme_rebuild)

    def _after_theme_rebuild(self) -> None:
        self._rebuild_ui()
        self.log(f"配色已切换为「{THEME_LABELS[CURRENT_THEME]}」", "ok")

    def _rebuild_ui(self) -> None:
        """切主题用：老控件全拆掉按新配色重建，选中的版本和日志都留着。"""
        for child in self.winfo_children():
            child.destroy()
        self.configure(bg=BG)
        self._build_style()
        self._build_ui()
        self.refresh_versions()
        self._apply_account_label()

    def open_app_folder(self) -> None:
        try:
            os.startfile(APP_DIR)
        except Exception as error:  # noqa: BLE001
            messagebox.showerror("打开失败", str(error))

    # -------------------------------------------------------------- 日志/进度
    def _append_log_line(self, line: str, tag: str = "info") -> None:
        try:
            self.log_text.configure(state="normal")
            self.log_text.insert("end", line + "\n", tag)
            self._log_line_total = getattr(self, "_log_line_total", 0) + 1
            if self._log_line_total > 3000:
                self.log_text.delete("1.0", "1600.0")
                self._log_line_total -= 1599
            self.log_text.configure(state="disabled")
            # see("end") 要让 Text 整个重排一次，启动时连着写好几条日志光滚动就要几百毫秒；
            # 攒到空闲时再滚一次，界面反应快得多。
            if not getattr(self, "_log_see_pending", False):
                self._log_see_pending = True
                self.after_idle(self._flush_log_see)
        except tk.TclError:
            pass

    def _flush_log_see(self) -> None:
        self._log_see_pending = False
        try:
            self.log_text.see("end")
        except tk.TclError:
            pass

    def log(self, message: str, tag: str = "info") -> None:
        """日志进 Text，同时留一份在内存里——切主题重建界面时原样补回去。"""
        timestamp = time.strftime("%H:%M:%S")
        line = f"[{timestamp}] {message}"
        if not hasattr(self, "_log_history"):
            self._log_history = []
        self._log_history.append((line, tag))
        if len(self._log_history) > 3000:
            del self._log_history[:1500]
        self._append_log_line(line, tag)
        if tag == "error" and not getattr(self, "log_open", True):
            self.toggle_log(True)

    def set_status(self, text: str) -> None:
        self.status_label.configure(text=text)

    def set_progress(self, fraction: float, text: str | None = None) -> None:
        self.progress["value"] = max(0, min(1000, int(fraction * 1000)))
        if text is not None:
            self.set_status(text)

    # ------------------------------------------------- PCL 式启动窗口调度
    def _launch_dialog(self):
        dlg = getattr(self, "launch_dialog", None)
        if dlg is None or getattr(dlg, "_closed", False):
            return None
        return dlg

    def _launch_report(self, key: str, detail: str = "", fraction=None) -> None:
        if self._launch_active and key in LaunchProgressWindow.RANGES:
            lo, hi = LaunchProgressWindow.RANGES[key]
            if fraction is not None:
                frac = lo + (hi - lo) * max(0.0, min(1.0, float(fraction)))
            else:
                frac = lo
            self.set_progress(frac, detail or None)
        dlg = self._launch_dialog()
        if dlg is not None:
            try:
                dlg.report(key, detail, fraction)
            except Exception:  # noqa: BLE001 - 窗口更新不能影响启动
                pass

    def _launch_stage(self, key: str, status: str = "active",
                      detail: str = "", fraction=None) -> None:
        if self._launch_active and status == "done" and \
                key in LaunchProgressWindow.RANGES:
            self.set_progress(LaunchProgressWindow.RANGES[key][1], None)
        dlg = self._launch_dialog()
        if dlg is not None:
            try:
                dlg.set_step(key, status, detail, fraction)
            except Exception:  # noqa: BLE001
                pass

    def _launch_log(self, text: str, tag: str = "info") -> None:
        dlg = self._launch_dialog()
        if dlg is not None:
            try:
                dlg.append_log(text, tag)
            except Exception:  # noqa: BLE001
                pass

    def _launch_output(self) -> None:
        dlg = self._launch_dialog()
        if dlg is not None:
            try:
                dlg.mark_output()
            except Exception:  # noqa: BLE001
                pass

    def _launch_running(self) -> None:
        dlg = self._launch_dialog()
        if dlg is not None:
            try:
                dlg.set_running()
            except Exception:  # noqa: BLE001
                pass

    def _launch_fail(self, message: str) -> None:
        dlg = self._launch_dialog()
        if dlg is None:
            messagebox.showerror("启动失败", str(message))
            return
        try:
            dlg.fail(str(message))
        except Exception:  # noqa: BLE001
            messagebox.showerror("启动失败", str(message))

    def _launch_succeed(self, text: str = "游戏已退出") -> None:
        dlg = self._launch_dialog()
        if dlg is not None:
            try:
                dlg.succeed(text)
            except Exception:  # noqa: BLE001
                pass

    def _on_launch_dialog_closed(self) -> None:
        self.launch_dialog = None

    def _maybe_minimize_launch_dialog(self) -> None:
        dlg = self._launch_dialog()
        if dlg is not None and self.game and self.game.is_running():
            try:
                dlg.minimize()
            except Exception:  # noqa: BLE001
                pass

    def post(self, callback, *args) -> None:
        self.events.put((callback, args))

    def _drain(self) -> None:
        try:
            while True:
                try:
                    callback, args = self.events.get_nowait()
                except queue.Empty:
                    break
                try:
                    callback(*args)
                except Exception as error:  # noqa: BLE001 - UI 回调保护
                    print(f"UI callback failed: {error}")
            self.after(80, self._drain)
        except tk.TclError:
            # 主窗口已经销毁，别再往 Tk 里排 after，否则关闭时会刷一屏 invalid command name
            pass

    # ------------------------------------------------------------------ 版本
    def make_installer(self, with_progress: bool = False,
                       cancel: threading.Event | None = None) -> "mojang.Installer":
        def on_progress(stage, fraction, detail=""):
            self.post(self.set_progress, fraction, f"{stage} {detail}".strip())

        return mojang.Installer(self.config_data.game_dir, source=self.config_data.source,
                                log=lambda message: self.post(self.log, message, "muted"),
                                cancel=cancel,
                                on_progress=on_progress if with_progress else None)

    def refresh_versions(self) -> None:
        self.version_list.configure(state="normal")
        self.version_list.delete(0, "end")
        self.version_ids.clear()
        self.version_meta.clear()
        game_dir = self.config_data.game_dir

        # 先收集成一行行，再统一排序：最近玩过的在最上面（PCL 同款）
        rows: list[tuple[str, str, dict, float]] = []

        for item in instances.list_all(game_dir):
            key = "@pack:" + str(item.get("slug") or "")
            title = item.get("name") or "整合包"
            rows.append((key, title, {
                "kind": f"整合包 · {item.get('loader_label') or '原版'} "
                        f"{item.get('mc_version') or ''}".strip(),
                "instance": item,
                "inherits": item.get("mc_version") or "",
                "launch_version": item.get("launch_version") or "",
            }, float(item.get("mtime") or 0)))

        versions_dir = os.path.join(game_dir, "versions")
        if os.path.isdir(versions_dir):
            entries = []
            try:
                names = os.listdir(versions_dir)
            except OSError:
                names = []
            for name in names:
                meta_path = os.path.join(versions_dir, name, name + ".json")
                if not os.path.exists(meta_path):
                    continue
                try:
                    with open(meta_path, "r", encoding="utf-8") as handle:
                        data = json.load(handle)
                    mtime = os.path.getmtime(meta_path)
                except (OSError, ValueError):
                    data = {}
                    mtime = 0.0
                entries.append((mtime, name, data))
            entries.sort(reverse=True)
            for _mtime, name, data in entries:
                kind = _detect_loader(name, data)
                pcl = _pcl_owned(game_dir, name)
                rows.append((name, name, {
                    "kind": kind,
                    "pcl": pcl,
                    "inherits": data.get("inheritsFrom") or "",
                    # PCL 的实例是「合并版」json，没有 inheritsFrom，
                    # 游戏版本只写在 clientVersion 里
                    "client_version": data.get("clientVersion") or "",
                    "type": data.get("type") or "",
                    "launch_version": name,
                }, float(_mtime or 0)))

        stats = self.play_stats()
        favorites = set(self.favorites())

        def row_key(row: tuple) -> tuple:
            key, _title, _meta, mtime = row
            entry = stats.get(key)
            last = float(entry.get("last") or 0) if isinstance(entry, dict) else 0.0
            # 收藏的永远在最前面（PCL 收藏夹），其余按最近游玩 / 修改时间
            return (0 if key in favorites else 1, -last, -float(mtime or 0),
                    row[0].lower())

        rows.sort(key=row_key)
        keyword = (self.__dict__.get("version_filter") or "").strip().lower()
        for key, title, meta, _mtime in rows:
            if keyword:
                hay = " ".join((str(title), str(key), str(meta.get("kind") or ""),
                                str(meta.get("launch_version") or ""))).lower()
                if keyword not in hay:
                    continue
            self.version_ids.append(key)
            self.version_meta[key] = meta
            star = "★ " if key in favorites else ""
            self.version_list.insert("end",
                                     f"{star}{title}    [{self._subtitle_for(key)}]")
        filter_label = self.__dict__.get("vfilter_label")
        if filter_label is not None:
            if keyword:
                filter_label.configure(
                    text=i18n.t("launch.match", shown=len(self.version_ids), total=len(rows)),
                    fg=ACCENT)
            else:
                filter_label.configure(text=i18n.t("launch.isolation"), fg=MUTED)
        if not self.version_ids:
            if keyword:
                self.version_list.insert("end", i18n.t("launch.search_empty"))
                self.version_detail.configure(text=f"没有名字里带“{keyword}”的版本。")
            else:
                self.version_list.insert("end", i18n.t("launch.empty"))
                self.version_detail.configure(text=i18n.t("launch.none_hint"))
            self.version_list.configure(state="disabled")
            self.version_name.configure(text=i18n.t("launch.no_version"))
            self.delete_button.configure(state="disabled")
            self._notify_install_redraws()
            return
        self.version_list.configure(state="normal")
        self.delete_button.configure(state="normal")
        wanted = self.config_data.data.get("version_id")
        index = self.version_ids.index(wanted) if wanted in self.version_ids else 0
        self.version_list.selection_set(index)
        self.version_list.activate(index)
        self._show_selected_version()
        self.config_data.save()
        self._notify_install_redraws()

    def _notify_install_redraws(self) -> None:
        """版本列表变化后，让已打开的安装面板实时重算已装数量（避免启动竞态显示 0）。"""
        # 直接读实例 __dict__：旧测试会用 object.__new__(Launcher) 造没走 __init__ 的裸对象，
        # 用 getattr(self, name, []) 会触发 Tkinter Misc.__getattr__ -> self.tk 递归爆栈
        hooks = self.__dict__.get("_install_redraws") or []
        for hook in list(hooks):
            try:
                hook()
            except Exception:  # noqa: BLE001 - 面板可能已销毁
                pass

    # ------------------------------------------------------------ 启动器行为
    def launcher_options(self) -> dict:
        raw = self.config_data.data.get("launcher")
        merged = {"sound": True, "confirm_close": False}
        if isinstance(raw, dict):
            merged.update({k: raw[k] for k in merged if k in raw})
        return merged

    def _save_launcher_options(self) -> None:
        data = {
            "sound": bool(self.opt_sound_var.get()),
            "confirm_close": bool(self.opt_close_confirm_var.get()),
        }
        self.config_data.data["launcher"] = data
        self.config_data.data["close_log_on_launch"] = bool(self.opt_collapse_var.get())
        self.config_data.save()

    def _save_window_title(self) -> None:
        value = self.window_title_var.get().strip() if hasattr(self, "window_title_var") else ""
        if value == str(self.config_data.data.get("window_title") or ""):
            return
        self.config_data.data["window_title"] = value[:60]
        self.config_data.save()
        self.apply_window_title()

    def _save_language(self) -> None:
        code = i18n.code_of(self.language_var.get())
        if code == i18n.get_language():
            return
        current = self.selected_version()
        if current:
            self.config_data.data["version_id"] = current
        self.config_data.data["language"] = code
        self.config_data.save()
        i18n.set_language(code)
        # 别在 Combobox 自己的事件里拆控件
        self.after(20, self._after_language_rebuild)

    def _after_language_rebuild(self) -> None:
        self._rebuild_ui()
        self.log(f"界面语言已切换为 {i18n.label_of(i18n.get_language())}", "ok")

    def sound(self, kind: str = "ok") -> None:
        if not self.launcher_options().get("sound", True):
            return
        try:
            sound.play(kind)
        except Exception:  # noqa: BLE001 - 提示音永远不该影响主流程
            pass

    # ------------------------------------------------------------ 主页公告
    def announce(self, save: bool = False) -> dict:
        raw = self.config_data.data.get("announce")
        if not isinstance(raw, dict):
            raw = {}
            self.config_data.data["announce"] = raw
        merged = dict(ANNOUNCE_DEFAULT)
        merged.update({k: v for k, v in raw.items() if k in ANNOUNCE_DEFAULT})
        if save and merged != raw:
            self.config_data.data["announce"] = merged
        return merged

    @staticmethod
    def _announce_hash(title: str, text: str) -> str:
        import hashlib
        return hashlib.md5((title + "\n" + text).encode("utf-8")).hexdigest()[:12]

    def _maybe_show_announce(self) -> None:
        data = self.announce()
        if not data.get("show", True):
            return
        if not (str(data.get("title") or "").strip() or str(data.get("text") or "").strip()):
            return
        if data.get("seen") == self._announce_hash(str(data.get("title") or ""),
                                                  str(data.get("text") or "")):
            return  # 内容没变就不再打扰
        self.open_announce_dialog(preview=False)

    def open_announce_dialog(self, preview: bool = True) -> None:
        data = self.announce()
        title = str(data.get("title") or i18n.t("ann.title")).strip() or i18n.t("ann.title")
        text = str(data.get("text") or "")
        dialog = self._make_dialog(i18n.t("ann.win"), 560, 380)
        try:
            dialog.grab_release()  # 公告不是模态框，别把主界面锁住
        except Exception:
            pass
        head = tk.Frame(dialog, bg=PANEL)
        head.pack(fill="x", padx=20, pady=(16, 6))
        self._label(head, i18n.t("ann.title"), font=("Microsoft YaHei UI", 8), fg=MUTED,
                    bg=PANEL).pack(anchor="w")
        self._label(head, title, font=("Microsoft YaHei UI", 13, "bold"), bg=PANEL).pack(
            anchor="w", pady=(2, 0))
        foot = tk.Frame(dialog, bg=PANEL)
        foot.pack(side="bottom", fill="x", padx=20, pady=(0, 14))
        holder = tk.Frame(dialog, bg=PANEL_SOFT)
        holder.pack(fill="both", expand=True, padx=20, pady=(0, 12))
        body = tk.Text(holder, bg=PANEL_SOFT, fg=TEXT, bd=0, relief="flat", wrap="word",
                       height=8, font=("Microsoft YaHei UI", 9), padx=12, pady=10,
                       insertbackground=TEXT)
        body.pack(fill="both", expand=True)
        body.insert("1.0", text or i18n.t("ann.empty"))
        body.configure(state="disabled")
        if preview:
            self._label(foot, i18n.t("ann.preview"), font=("Microsoft YaHei UI", 8),
                        fg=MUTED, bg=PANEL).pack(side="left")
        else:
            self._label(foot, i18n.t("ann.once"), font=("Microsoft YaHei UI", 8),
                        fg=MUTED, bg=PANEL).pack(side="left")

        def close() -> None:
            if not preview:
                data2 = self.announce()
                data2["seen"] = self._announce_hash(title, text)
                self.config_data.data["announce"] = data2
                self.config_data.save()
            dialog.destroy()

        self._button(foot, i18n.t("ann.ok"), close, kind="primary").pack(side="right")
        dialog.bind("<Escape>", lambda _e: close())
        dialog.protocol("WM_DELETE_WINDOW", close)

    def _save_announce(self) -> None:
        title = self.ann_title_var.get().strip() or ANNOUNCE_DEFAULT["title"]
        text = self.ann_text.get("1.0", "end-1c")
        data = self.announce()
        data.update({"title": title, "text": text,
                     "show": bool(self.ann_show_var.get()), "seen": ""})
        self.config_data.data["announce"] = data
        self.config_data.save()
        self.ann_hint.configure(text="已保存，下次启动会弹这条公告", fg=ACCENT)

    def _reset_announce(self) -> None:
        self.ann_title_var.set(ANNOUNCE_DEFAULT["title"])
        self.ann_text.delete("1.0", "end")
        self.ann_text.insert("1.0", ANNOUNCE_DEFAULT["text"])
        self.ann_show_var.set(True)
        self._save_announce()
        self.ann_hint.configure(text="已恢复默认公告", fg=ACCENT)

    def _on_version_filter(self, event=None) -> None:
        try:
            text = self.vfilter_entry.get().strip()
        except Exception:
            return
        if text == self.version_filter:
            return
        self.version_filter = text
        self.refresh_versions()

    def _clear_version_filter(self) -> None:
        try:
            self.vfilter_entry.delete(0, "end")
        except Exception:
            pass
        if self.version_filter:
            self.version_filter = ""
            self.refresh_versions()

    # ------------------------------------------------------------ 游玩记录
    def play_stats(self) -> dict:
        raw = self.config_data.data.get("play_stats")
        if not isinstance(raw, dict):
            raw = {}
            self.config_data.data["play_stats"] = raw
        return raw

    def _play_entry(self, version_id: str) -> dict:
        stats = self.play_stats()
        entry = stats.get(version_id)
        if not isinstance(entry, dict):
            entry = {}
            stats[version_id] = entry
        return entry

    def _game_dir_for(self, version_id: str) -> str:
        """只算路径、不建目录（版本卡要遍历所有版本，不能有副作用）。"""
        meta = self.version_meta.get(version_id) or {}
        base = getattr(self.config_data, "game_dir", "") or ""
        if not base:
            return ""
        inst = meta.get("instance")
        if inst:
            return instances.instance_dir(base, inst["slug"])
        # 以前这里调 mojang.version_dir；为了启动时不把整个 mojang 模块拉进来，
        # 直接拼路径——它本来就只是 join(game_dir, "versions", version_id)。
        return os.path.join(base, "versions", version_id)

    def _crash_summary(self, version_id: str) -> str:
        """版本卡副标题里的「上次崩溃 N 天前」；崩溃之后又正常玩过就不再提示。"""
        game_dir = self._game_dir_for(version_id)
        if not game_dir:
            return ""
        try:
            path = crash.latest_report(game_dir)
            if not path:
                return ""
            stamp = os.path.getmtime(path)
        except OSError:
            return ""
        entry = self.play_stats().get(version_id)
        last = float(entry.get("last") or 0) if isinstance(entry, dict) else 0.0
        if last and last > stamp:
            return ""
        return i18n.t("play.crash", t=_ago_text(stamp))

    def _play_summary(self, version_id: str) -> str:
        """版本卡副标题里那段：上次 3 天前 · 累计 12.4 小时。"""
        entry = self.play_stats().get(version_id)
        if not isinstance(entry, dict):
            return ""
        bits = []
        last = float(entry.get("last") or 0)
        total = float(entry.get("total") or 0)
        if last:
            bits.append(i18n.t("play.last", t=_ago_text(last)))
        if total >= 60:
            bits.append(i18n.t("play.total", t=_duration_text(total)))
        return "  ·  ".join(bits)

    def _record_play_start(self, version_id: str) -> None:
        now = time.time()
        entry = self._play_entry(version_id)
        pending = float(entry.get("start") or 0)
        if pending:  # 上次没走到退出回调（进程被杀），把这段也补进去，最多算 24 小时
            entry["total"] = float(entry.get("total") or 0) + min(86400.0, max(0.0, now - pending))
        entry["start"] = now
        entry["last"] = now
        entry["count"] = int(entry.get("count") or 0) + 1
        self.config_data.save()
        self.refresh_play_texts()

    def _record_play_end(self, version_id: str) -> None:
        entry = self._play_entry(version_id)
        started = float(entry.get("start") or 0)
        if not started:
            return
        played = max(0.0, time.time() - started)
        if played < 5:  # 点了就跑的情况，别把「累计 3 秒」写进配置
            played = 0.0
        entry["total"] = float(entry.get("total") or 0) + min(86400.0, played)
        entry.pop("start", None)
        self.config_data.save()
        self.refresh_play_texts()

    def refresh_play_texts(self) -> None:
        """不重建整个列表，只把卡片副标题里的时间刷一遍（游戏运行时每秒都能刷）。"""
        for index, version_id in enumerate(self.version_ids):
            self.version_list.set_sub(index, self._subtitle_for(version_id))

    def _subtitle_for(self, version_id: str) -> str:
        meta = self.version_meta.get(version_id) or {}
        kind = meta.get("kind") or ""
        bits = [i18n.kind(kind)] if kind else []
        if meta.get("pcl"):
            bits.append("PCL")
        play = self._play_summary(version_id)
        if play:
            bits.append(play)
        trouble = self._crash_summary(version_id)
        if trouble:
            bits.append(trouble)
        return "  ·  ".join(bits)

    def selected_version(self) -> str | None:
        selection = self.version_list.curselection()
        if not selection:
            return None
        index = selection[0]
        if index >= len(self.version_ids):
            return None
        return self.version_ids[index]

    def selected_instance(self) -> dict | None:
        """当前选中的是整合包就返回它的元信息，否则 None。"""
        version_id = self.selected_version()
        if not version_id:
            return None
        return (self.version_meta.get(version_id) or {}).get("instance")

    def active_game_dir(self) -> str:
        """当前选中版本自己的游戏目录。

        整合包用它的实例目录；原版 / Fabric / Forge / NeoForge / Quilt 用 PCL 那套
        「版本隔离」：mods、saves、options.txt、日志都放在 versions/<版本 id>/ 里，
        所以删这个版本时它们跟着一起删，别的版本一点不受影响。
        """
        inst = self.selected_instance()
        if inst:
            return instances.instance_dir(self.config_data.game_dir, inst["slug"])
        version_id = self.selected_version()
        if not version_id:
            return self.config_data.game_dir
        if self.isolation_enabled(version_id):
            return mojang.version_dir(self.config_data.game_dir, version_id)
        return self.config_data.game_dir

    def _isolation_forced(self, version_id: str) -> bool:
        """整合包实例 / PCL 实例的目录结构由它们自己管，隔离开关不允许动。"""
        meta = self.version_meta.get(version_id, {}) or {}
        return bool(meta.get("instance") or meta.get("pcl"))

    def isolation_enabled(self, version_id: str | None = None) -> bool:
        """这个版本是否走 versions/<id> 隔离目录。

        显式设置优先；老版本没有设置时，隔离目录 / 标记在就视为开；
        再没有就默认开（和历史行为一致：启动时会自动建隔离目录）。
        """
        version_id = version_id or self.selected_version()
        if not version_id:
            return True
        if self._isolation_forced(version_id):
            return True
        bucket = self.config_data.data.get("version_settings")
        entry = bucket.get(version_id) if isinstance(bucket, dict) else None
        if isinstance(entry, dict) and "isolated" in entry:
            return bool(entry["isolated"])
        game_dir = self.config_data.game_dir
        path = mojang.version_dir(game_dir, version_id)
        if os.path.exists(os.path.join(path, ".minelight-isolated.json")):
            return True
        if os.path.isdir(path) and any(
                os.path.isdir(os.path.join(path, folder))
                for folder in ("mods", "saves", "logs")):
            return True
        return True

    def _set_isolation(self, version_id: str, enabled: bool) -> None:
        bucket = self.config_data.data.setdefault("version_settings", {})
        if not isinstance(bucket, dict):
            bucket = {}
            self.config_data.data["version_settings"] = bucket
        entry = bucket.setdefault(version_id, {})
        if not isinstance(entry, dict):
            entry = {}
            bucket[version_id] = entry
        entry["isolated"] = bool(enabled)

    def _migrate_shared_to_version(self, version_id: str, path: str | None = None) -> bool:
        """把共享 .minecraft 里的 mods / saves 复制一份到版本隔离目录。"""
        game_dir = self.config_data.game_dir
        path = path or mojang.version_dir(game_dir, version_id)
        shared = game_dir
        jars: list[str] = []
        worlds: list[str] = []
        try:
            jars = [name for name in os.listdir(os.path.join(shared, "mods"))
                    if name.lower().endswith(".jar")]
        except OSError:
            pass
        try:
            worlds = [name for name in os.listdir(os.path.join(shared, "saves"))
                      if os.path.isdir(os.path.join(shared, "saves", name))]
        except OSError:
            pass
        if not jars and not worlds:
            return False
        try:
            if jars:
                target_mods = os.path.join(path, "mods")
                os.makedirs(target_mods, exist_ok=True)
                for name in jars:
                    shutil.copy2(os.path.join(shared, "mods", name),
                                 os.path.join(target_mods, name))
            if worlds:
                target_saves = os.path.join(path, "saves")
                os.makedirs(target_saves, exist_ok=True)
                for name in worlds:
                    shutil.copytree(os.path.join(shared, "saves", name),
                                    os.path.join(target_saves, name),
                                    dirs_exist_ok=True)
            self.log(f"已把共享的 {len(jars)} 个模组 / {len(worlds)} 个存档"
                     f"复制到「{version_id}」", "ok")
            return True
        except OSError as error:
            self.log(f"复制共享 mods/存档失败：{error}", "warn")
            return False

    def toggle_isolation(self) -> None:
        """版本设置页勾选框：开 / 关这个版本的版本隔离。"""
        version_id = self.selected_version()
        if not version_id:
            messagebox.showinfo("提示", i18n.t("vset.no_version"))
            if hasattr(self, "vset_isolation_var"):
                self.vset_isolation_var.set(True)
            return
        if self.busy or (self.game is not None and self.game.is_running()):
            messagebox.showinfo("提示", i18n.t("loader.busy"))
            self._sync_isolation_checkbox(version_id)
            return
        if self._isolation_forced(version_id):
            messagebox.showinfo(i18n.t("vset.isolation_forced_title"),
                                i18n.t("vset.isolation_forced"), parent=self)
            self._sync_isolation_checkbox(version_id)
            return
        current = self.isolation_enabled(version_id)
        if current:
            if not messagebox.askyesno(
                    i18n.t("vset.isolation_toggle"),
                    i18n.t("vset.isolation_off_confirm", id=version_id), parent=self):
                self._sync_isolation_checkbox(version_id)
                return
            self._set_isolation(version_id, False)
            self.config_data.save()
            self.log(i18n.t("vset.isolation_off_done", id=version_id,
                            path=self.config_data.game_dir), "ok")
        else:
            if not messagebox.askyesno(
                    i18n.t("vset.isolation_toggle"),
                    i18n.t("vset.isolation_on_confirm", id=version_id), parent=self):
                self._sync_isolation_checkbox(version_id)
                return
            path = mojang.version_dir(self.config_data.game_dir, version_id)
            os.makedirs(path, exist_ok=True)
            migrated = self._migrate_shared_to_version(version_id, path)
            try:
                mojang.write_json(
                    os.path.join(path, ".minelight-isolated.json"),
                    {"isolated": True, "migrated": migrated,
                     "at": time.strftime("%Y-%m-%d %H:%M:%S"), "manual": True})
            except OSError:
                pass
            self._set_isolation(version_id, True)
            self.config_data.save()
            self.log(i18n.t("vset.isolation_on_done", id=version_id, path=path), "ok")
        self._refresh_version_page()
        self._show_selected_version()

    def _sync_isolation_checkbox(self, version_id: str | None = None) -> None:
        if not hasattr(self, "vset_isolation_var"):
            return
        version_id = version_id or self.selected_version()
        self.vset_isolation_var.set(
            self.isolation_enabled(version_id) if version_id else True)

    def prepare_version_dir(self, version_id: str) -> str:
        """确保这个版本的隔离目录存在，首次用时问一句要不要把老的共享 mods/saves 复制过来。"""
        path = mojang.version_dir(self.config_data.game_dir, version_id)
        if _pcl_owned(self.config_data.game_dir, version_id):
            # PCL 的实例：mods / 存档 / 隔离都是 PCL 管，别问也别往里写标记文件
            return path
        if not self.isolation_enabled(version_id):
            # 用户在版本设置里关了隔离：直接用共享 .minecraft，不建隔离目录
            return self.config_data.game_dir
        marker = os.path.join(path, ".minelight-isolated.json")
        if os.path.exists(marker):
            return path
        try:
            os.makedirs(path, exist_ok=True)
        except OSError:
            return path
        shared = self.config_data.game_dir
        jars: list[str] = []
        worlds: list[str] = []
        try:
            jars = [name for name in os.listdir(os.path.join(shared, "mods"))
                    if name.lower().endswith(".jar")]
        except OSError:
            pass
        try:
            worlds = [name for name in os.listdir(os.path.join(shared, "saves"))
                      if os.path.isdir(os.path.join(shared, "saves", name))]
        except OSError:
            pass
        migrated = False
        if jars or worlds:
            answer = messagebox.askyesno(
                "版本隔离",
                f"「{version_id}」以后用自己独立的 mods 和存档目录：\n{path}\n\n"
                f"老的共享目录里还有 {len(jars)} 个模组、{len(worlds)} 个存档，"
                "要复制一份到这个版本吗？\n\n"
                "选「否」就从这个空目录开始，共享目录原样不动，别的版本也不受影响。",
                parent=self)
            if answer:
                try:
                    if jars:
                        target_mods = os.path.join(path, "mods")
                        os.makedirs(target_mods, exist_ok=True)
                        for name in jars:
                            shutil.copy2(os.path.join(shared, "mods", name),
                                         os.path.join(target_mods, name))
                    if worlds:
                        target_saves = os.path.join(path, "saves")
                        os.makedirs(target_saves, exist_ok=True)
                        for name in worlds:
                            shutil.copytree(os.path.join(shared, "saves", name),
                                            os.path.join(target_saves, name),
                                            dirs_exist_ok=True)
                    migrated = True
                    self.log(f"已把共享的 {len(jars)} 个模组 / {len(worlds)} 个存档"
                             f"复制到「{version_id}」", "ok")
                except OSError as error:
                    self.log(f"复制共享 mods/存档失败：{error}", "warn")
        try:
            mojang.write_json(marker, {"isolated": True, "migrated": migrated,
                                       "at": time.strftime("%Y-%m-%d %H:%M:%S")})
        except OSError:
            pass
        return path

    def active_launch_version(self) -> str:
        """真正要启动的版本 id（整合包是它装好的 Fabric/Forge 版本）。"""
        version_id = self.selected_version() or ""
        meta = self.version_meta.get(version_id) or {}
        return (meta.get("launch_version") or version_id) if version_id else ""

    def _show_selected_version(self) -> None:
        version_id = self.selected_version()
        if not version_id:
            return
        self.hide_update_hint()
        meta = self.version_meta.get(version_id, {})
        self.config_data.data["version_id"] = version_id
        inst = meta.get("instance")
        if inst:
            count = instances.mod_count(self.config_data.game_dir, inst["slug"])
            self.version_name.configure(text=inst.get("name") or i18n.t("word.modpack"))
            detail = (f"{i18n.t('word.modpack')} · Minecraft {inst.get('mc_version') or '?'} · "
                      f"{i18n.kind(inst.get('loader_label') or '原版')}")
            if inst.get("loader_version"):
                detail += f" {inst['loader_version']}"
            detail += " · " + i18n.t("word.mods", n=count)
            if inst.get("pack_version"):
                detail += " · " + i18n.t("word.packver", v=inst["pack_version"])
            summary = (inst.get("summary") or "").strip()
            if summary:
                detail += "\n" + (summary[:150] + ("…" if len(summary) > 150 else ""))
            detail += "\n" + i18n.t("detail.pack_isolated")
            self.version_detail.configure(text=detail)
            self.after(60, self.check_pack_update)
            return
        self.version_name.configure(text=version_id)
        detail = (i18n.t("word.pcl") + " · " if meta.get("pcl") else "") \
            + i18n.kind(meta.get("kind", "原版"))
        if meta.get("inherits"):
            detail += " · " + i18n.t("detail.based_on", v=meta["inherits"])
        elif meta.get("client_version"):
            detail += f" · Minecraft {meta['client_version']}"
        if meta.get("type"):
            detail += f" · {meta['type']}"
        vdir = self.active_game_dir()
        try:
            jars = [name for name in os.listdir(os.path.join(vdir, "mods"))
                    if name.lower().endswith((".jar", ".jar.disabled"))]
        except OSError:
            jars = []
        try:
            worlds = [name for name in os.listdir(os.path.join(vdir, "saves"))
                      if os.path.isdir(os.path.join(vdir, "saves", name))]
        except OSError:
            worlds = []
        isolation_line = (i18n.t("detail.isolated") if self.isolation_enabled(version_id)
                          else i18n.t("detail.shared"))
        detail += (" · " + i18n.t("word.mods", n=len(jars)) + " · "
                   + i18n.t("word.saves", n=len(worlds)) + "\n" + isolation_line)
        if meta.get("pcl"):
            detail += "\n" + i18n.t("detail.pcl_only")
        self.version_detail.configure(text=detail)

    # ------------------------------------------------------------------ 模组
    def install_mod_files(self, files, parent=None):
        """把一批本地文件装进 mods：只认 jar，同名先问要不要覆盖。

        返回 (新装的文件名, 覆盖的文件名, 跳过个数)，三个窗口（模组管理、搜索下载、
        主窗口拖放）都走这一条路，行为才对得上。
        """
        owner = parent or self
        paths = [path for path in (files or []) if os.path.isfile(path)]
        jars = [path for path in paths if path.lower().endswith(".jar")]
        skipped = len(paths) - len(jars)
        folder = mods.ensure_mods_dir(self.active_game_dir())
        existing = set(os.listdir(folder))
        clash = [path for path in jars if os.path.basename(path) in existing]
        keep = jars
        if clash:
            names = "\n".join("· " + os.path.basename(path) for path in clash[:8])
            if len(clash) > 8:
                names += f"\n· ……等 {len(clash)} 个"
            answer = messagebox.askyesno(
                "已经有同名模组",
                "mods 里已经有这些文件了：\n\n" + names +
                "\n\n覆盖吗？选「否」就只加剩下的。",
                parent=owner)
            if not answer:
                keep = [path for path in jars if path not in clash]
        added: list[str] = []
        replaced: list[str] = []
        for path in keep:
            name = os.path.basename(path)
            target = os.path.join(folder, name)
            if os.path.exists(target):
                replaced.append(name)
            else:
                added.append(name)
            temp = target + ".part"
            try:
                shutil.copy2(path, temp)
                os.replace(temp, target)
            finally:
                if os.path.exists(temp):
                    try:
                        os.remove(temp)
                    except OSError:
                        pass
        return added, replaced, skipped

    # ------------------------------------------------------------ 整合包安装
    def install_pack_from_file(self, path: str, name=None, summary="", project_id="",
                               pack_version="", icon="", parent=None, on_done=None,
                               confirm=True, update_of=None) -> bool:
        """把本地整合包装成一个独立实例（或更新已有实例）。

        主窗口拖放 / 搜索窗口 / 更新检查都走这一条路。
        update_of 给了实例元信息就是「就地更新」：沿用原目录，保留存档与自装模组。
        """
        owner = parent or self
        if self.busy:
            messagebox.showinfo("提示", "有任务正在运行，请等它结束。", parent=owner)
            return False
        try:
            info = modpack.describe(path)
        except Exception as error:  # noqa: BLE001
            messagebox.showerror("整合包打不开", str(error), parent=owner)
            self.log(f"整合包解析失败：{error}", "error")
            return False
        pack_name = (name or info["name"]).strip() or os.path.basename(path)
        if confirm and not update_of:
            if info["size_known"]:
                size_text = f"约 {modpack.human_size(info['total_size'])}"
            else:
                size_text = "安装时逐个解析"
            body = (f"{pack_name}\n"
                    f"{info['format_label']} · Minecraft {info['mc_version'] or '?'} · "
                    f"{info['loader_label']}"
                    + (f" {info['loader_version']}" if info["loader_version"] else "") + "\n"
                    f"{info['file_count']} 个文件 · {size_text}\n\n"
                    "会装成一个独立实例（自己的 mods / 配置 / 存档），"
                    "原版和其它版本不受影响。")
            if info["format"] == "curseforge":
                body += ("\nCurseForge 的文件要按编号去官方 CDN 取，"
                         "个别老文件可能取不到，装完会列出来。")
            if not self.make_installer().is_installed(info["mc_version"] or ""):
                body += f"\n首次要下载原版 {info['mc_version']} 和加载器，可能要几分钟。"
            if not messagebox.askyesno("安装整合包", body + "\n\n现在安装吗？", parent=owner):
                return False

        self.busy = True
        self.launch_button.configure(state="disabled")
        self.install_button.configure(state="disabled")
        self.delete_button.configure(state="disabled")
        self.cancel_event.clear()
        self.set_progress(0, "更新整合包" if update_of else "安装整合包")
        self.log(f"{'开始更新' if update_of else '开始安装'}整合包：{pack_name}", "warn")

        window = PackProgress(self, title="更新整合包" if update_of else "安装整合包",
                              total_bytes=info["total_size"],
                              on_cancel=self.cancel_event.set)

        def on_stage(text, fraction, detail=""):
            self.post(window.update_stage, text, fraction, detail)
            self.post(self.set_progress, fraction, f"{text} {detail}".strip())

        def worker():
            installer = self.make_installer(with_progress=True, cancel=self.cancel_event)
            try:
                data = modpack.install(
                    path, self.config_data.game_dir, installer,
                    name=pack_name, summary=summary, project_id=project_id,
                    pack_version=pack_version, icon=icon,
                    on_stage=on_stage,
                    log=lambda message: self.post(self.log, message, "muted"),
                    cancel=self.cancel_event,
                    slug=(update_of or {}).get("slug") or None,
                    previous=update_of,
                    cache_dir=os.path.join(APP_DIR, "cache", "curseforge"))
            except Exception as error:  # noqa: BLE001
                self.post(window.update_stage, "失败", 1.0, "")
                self.post(window.finish, f"失败：{error}"[:60], 1500)
                self.post(self.log, f"整合包安装失败：{error}", "error")
                self.post(messagebox.showerror, "整合包安装失败", str(error), parent=owner)
                self.post(self.set_progress, 0, "就绪")
                return
            self.post(window.update_stage, "完成", 1.0, "")
            self.post(window.finish, "完成", 900)
            self.post(self._after_pack_install, data, on_done,
                      bool(update_of))

        threading.Thread(target=worker, daemon=True).start()
        return True

    def _after_pack_install(self, data: dict, on_done=None, updated: bool = False) -> None:
        self.busy = False
        self._reset_buttons()
        self.refresh_versions()
        key = "@pack:" + str(data.get("slug") or "")
        if key in self.version_ids:
            index = self.version_ids.index(key)
            self.version_list.selection_clear(0, "end")
            self.version_list.selection_set(index)
            self.version_list.activate(index)
            self.version_list.see(index)
            self._show_selected_version()
            self.config_data.save()
        count = data.get("mods") or 0
        folder = instances.instance_dir(self.config_data.game_dir, data.get("slug") or "")
        self.log(f"整合包{'更新' if updated else ''}已装好：{data.get('name')} · "
                 f"{count} 个模组 · {folder}", "ok")
        if on_done is not None:
            on_done()
        missing = data.get("missing") or []
        body = (f"{data.get('name')} 已经{'更新' if updated else '装好'}，"
                f"左侧列表最上面就是它。\n\n"
                f"游戏版本 {data.get('mc_version')} · {data.get('loader_label')}\n"
                f"专属目录：{folder}\n\n点「启动游戏」就能进；模组在「模组管理」里单独管，"
                "不会和别的版本混在一起。")
        if updated:
            body += "\n\n存档和玩家自己加的模组都保留了，只有上一版由启动器装的 jar 被替换。"
        if missing:
            body += (f"\n\n注意：有 {len(missing)} 个文件没能自动下载"
                     "（CurseForge 上查不到对应文件名，多半是老版本文件）。\n"
                     "把缺的 jar 拖进窗口或用「模组管理 → 添加模组」补上就行，"
                     "列表已记在 instance.json 的 missing 里。")
            self.log(f"有 {len(missing)} 个 CurseForge 文件缺失：" + "、".join(missing[:10]),
                     "warn")
        messagebox.showinfo("整合包已更新" if updated else "整合包已安装", body)
        self.lift()
        self.focus_force()
        self.check_pack_update(verbose=True)
        if not updated and not missing:
            if messagebox.askyesno(i18n.t("pack.done_title"),
                                   i18n.t("pack.launch_now", name=data.get("name") or ""),
                                   parent=self):
                self.start_game()

    # ------------------------------------------------------- 整合包更新检查
    def hide_update_hint(self) -> None:
        hint = getattr(self, "update_hint", None)
        if hint is not None:
            hint.pack_forget()
            hint.configure(text="")

    def _update_cache(self) -> dict:
        if not hasattr(self, "update_cache_data"):
            self.update_cache_data = {}
        return self.update_cache_data

    def check_pack_update(self, verbose: bool = False, inst: dict | None = None) -> None:
        """查一下选中的整合包在 Modrinth 上有没有新版；有就在详情区挂一行提示。"""
        inst = inst or self.selected_instance()
        self.hide_update_hint()
        if not inst:
            return
        project_id = str(inst.get("project_id") or "")
        if not project_id or inst.get("format") == "curseforge":
            if verbose:
                self.log("这个整合包没有可查的更新来源（不是 Modrinth 装的）", "muted")
            return
        pack_version = str(inst.get("pack_version") or "")
        cache_key = (project_id, str(inst.get("mc_version") or ""), pack_version)
        cache = self._update_cache()
        if cache_key in cache and not verbose:
            latest = cache[cache_key]
            if latest is None:
                return
            self.show_update_hint(inst, latest)
            return
        if verbose:
            self.log("正在检查整合包更新…", "muted")

        def worker():
            try:
                latest = modsearch.latest_pack(project_id,
                                               inst.get("mc_version") or None,
                                               inst.get("loader") or None)
            except Exception as error:  # noqa: BLE001
                cache[cache_key] = None
                if verbose:
                    self.post(self.log, f"检查更新失败：{error}", "muted")
                return
            if latest and str(latest.get("version_number") or "") == pack_version:
                latest = None
            cache[cache_key] = latest
            self.post(self._apply_update_result, inst, latest, verbose)

        threading.Thread(target=worker, daemon=True).start()

    def _apply_update_result(self, inst: dict, latest, verbose: bool) -> None:
        current = self.selected_instance()
        if not current or current.get("slug") != inst.get("slug"):
            return
        if not latest:
            if verbose:
                self.log(f"「{inst.get('name')}」已是最新版（{inst.get('pack_version') or '?'}）",
                         "ok")
            return
        self.log(f"发现新版本：{latest.get('version_name') or latest.get('version_number')}"
                 f"（当前 {inst.get('pack_version') or '?'}）", "ok")
        self.show_update_hint(inst, latest)

    def show_update_hint(self, inst: dict, latest: dict) -> None:
        hint = getattr(self, "update_hint", None)
        if hint is None:
            return
        label = latest.get("version_name") or latest.get("version_number") or "新版本"
        text = f"↑ 发现新版本 {label}（当前 {inst.get('pack_version') or '?'}）· 点这里更新"
        hint.configure(text=text)
        hint.pack(fill="x", padx=18, pady=(0, 14))
        hint.bind("<Button-1>", lambda _event: self.start_pack_update(inst, latest))

    def start_pack_update(self, inst: dict, latest: dict) -> None:
        """下载新版整合包，然后就地更新实例（保留存档与自装模组）。"""
        if self.busy:
            messagebox.showinfo("提示", "有任务正在运行，请等它结束。")
            return
        if self.game is not None and self.game.is_running():
            messagebox.showwarning("提示", "游戏正在运行，先点「结束游戏」再更新整合包。")
            return
        label = latest.get("version_name") or latest.get("version_number") or "新版本"
        question = (f"把「{inst.get('name')}」更新到 {label}？\n\n"
                    f"当前版本：{inst.get('pack_version') or '?'}\n"
                    f"Minecraft {inst.get('mc_version')} · "
                    f"{inst.get('loader_label')} {inst.get('loader_version') or ''}\n\n"
                    "存档、options、玩家自己加的模组都保留；"
                    "上一版由启动器装的 jar 会被替换成新版的。")
        if not messagebox.askyesno("更新整合包", question, parent=self):
            return
        cache_dir = os.path.join(APP_DIR, "cache", "packs")
        os.makedirs(cache_dir, exist_ok=True)
        target = os.path.join(cache_dir, latest.get("filename") or "pack.mrpack")
        if os.path.exists(target):
            try:
                if os.path.getsize(target) == int(latest.get("size") or 0):
                    # 只比大小不够：中断留下的同尺寸坏包会被当成新版本装上
                    sha1 = latest.get("sha1") or ""
                    if not sha1 or net.sha1_file(target) == sha1:
                        self._hand_off_update(target, inst, latest)
                        return
            except (OSError, ValueError):
                pass

        self.busy = True
        self.launch_button.configure(state="disabled")
        self.install_button.configure(state="disabled")
        self.delete_button.configure(state="disabled")
        self.set_progress(0, "下载新版整合包")
        self.cancel_event.clear()
        window = PackProgress(self, title="下载整合包更新",
                              total_bytes=int(latest.get("size") or 0),
                              on_cancel=self.cancel_event.set)
        size_total = int(latest.get("size") or 0)
        moved = {"bytes": 0}

        def on_bytes(count: int) -> None:
            moved["bytes"] += count
            fraction = (moved["bytes"] / size_total) if size_total else 0.0
            self.post(window.update_stage, f"下载 {label}", fraction,
                      os.path.basename(target))

        def worker():
            try:
                net.download_file(latest["url"], target, source="official",
                                  cancel=self.cancel_event, on_bytes=on_bytes,
                                  sha1=latest.get("sha1") or None,
                                  size=size_total or None, retries=3)
            except Exception as error:  # noqa: BLE001
                self.post(window.update_stage, "失败", 1.0, "")
                self.post(window.finish, f"失败：{error}"[:60], 1500)
                self.post(self.log, f"下载新版整合包失败：{error}", "error")
                self.post(messagebox.showerror, "下载失败", str(error), parent=self)
                self.busy = False
                self.post(self.set_progress, 0, "就绪")
                self.post(self._reset_buttons)
                return
            self.post(window.update_stage, "下载完成", 1.0, "")
            self.post(window.finish, "下载完成", 900)
            self.post(self._hand_off_update, target, inst, latest)

        threading.Thread(target=worker, daemon=True).start()

    def _hand_off_update(self, path: str, inst: dict, latest: dict) -> None:
        self.busy = False
        self._reset_buttons()
        self.install_pack_from_file(
            path, name=inst.get("name") or "", summary=inst.get("summary") or "",
            project_id=str(inst.get("project_id") or ""),
            pack_version=str(latest.get("version_number") or latest.get("version_name") or ""),
            icon=inst.get("icon") or "", confirm=False, update_of=inst)

    def open_mods_dialog(self, embed_into=None) -> None:
        # 先把这个版本的游戏目录准备好（首次隔离可能弹「要不要复制共享 mods」），
        # 再建模组窗口；顺序反了会变成 messagebox 和模组窗口的 grab 互相抢。
        # embed_into 传 Frame 时直接长在下载页右侧（PCL 式内嵌），不传就是独立窗口。
        version_id = self.selected_version() or ""
        kind = (self.version_meta.get(version_id) or {}).get("kind", "")
        inst = self.selected_instance()
        game_dir = self.active_game_dir()
        if not inst and self.selected_version():
            game_dir = self.prepare_version_dir(self.selected_version())

        embedded = embed_into is not None
        if embedded:
            dialog = tk.Frame(embed_into, bg=PANEL)
            dialog.pack(fill="both", expand=True)
        else:
            width, height = 940, 660
            dialog = tk.Toplevel(self)
            dialog.title(i18n.t("mm.title"))
            dialog.configure(bg=PANEL)
            dialog.geometry(f"{width}x{height}")
            dialog.transient(self)
            dialog.grab_set()
            dialog.update_idletasks()
            x = self.winfo_rootx() + (self.winfo_width() - width) // 2
            y = self.winfo_rooty() + (self.winfo_height() - height) // 2
            dialog.geometry(f"{width}x{height}+{max(0, x)}+{max(0, y)}")

        head = tk.Frame(dialog, bg=PANEL)
        head.pack(fill="x", padx=(12 if embedded else 18),
                  pady=(8 if embedded else 16, 4))
        titles = tk.Frame(head, bg=PANEL)
        titles.pack(side="left", anchor="w")
        if not embedded:
            self._label(titles, i18n.t("mm.title"), font=FONT_BOLD, bg=PANEL).pack(anchor="w")
        kind_text = kind or i18n.t("mm.unknown_kind")
        folder_name = os.path.basename(game_dir) or "mods"
        if not self.selected_version():
            note = i18n.t("mm.note_no_version")
        elif inst:
            note = i18n.t("mm.note_pack", name=inst.get("name") or "")
            if kind == "原版":
                note += i18n.t("mm.note_pack_vanilla")
        else:
            meta_now = self.version_meta.get(version_id) or {}
            if meta_now.get("pcl"):
                note = i18n.t("mm.note_pcl", id=version_id, kind=kind_text, folder=folder_name)
            else:
                note = i18n.t("mm.note_normal", id=version_id, kind=kind_text, folder=folder_name)
            if kind == "原版":
                note += i18n.t("mm.note_vanilla")
        note_label = self._label(titles, note, font=FONT_SM, fg=MUTED, bg=PANEL,
                                 wraplength=560 if embedded else 760, justify="left")
        note_label.pack(anchor="w", pady=(0 if embedded else 4, 0))
        counter = self._label(head, "", font=FONT_SM, fg=MUTED, bg=PANEL)
        counter.pack(side="right")
        if embedded:
            def _fit_note(_event=None):
                try:
                    avail = head.winfo_width() - counter.winfo_width() - 42
                    if avail > 180:
                        note_label.configure(wraplength=avail)
                except tk.TclError:
                    pass
            head.bind("<Configure>", _fit_note)
            counter.bind("<Configure>", _fit_note)
            dialog.after(120, _fit_note)

        bar = tk.Frame(dialog, bg=PANEL)
        bar.pack(fill="x", padx=(12 if embedded else 18),
                 pady=(0, 4 if embedded else 8))
        self._button(bar, i18n.t("mm.search"), lambda: open_search(),
                     kind="primary").pack(side="right")
        self._button(bar, i18n.t("mm.add"), lambda: add_mods(),
                      kind="ghost").pack(side="right", padx=8)
        self._button(bar, i18n.t("mm.refresh"), lambda: reload_mods(),
                     kind="ghost").pack(side="right")
        self._button(bar, i18n.t("mu.btn"), self.open_mod_update_dialog,
                     kind="ghost").pack(side="right", padx=8)
        self._label(bar, i18n.t("mm.filter"), font=FONT_SM, fg=MUTED,
                    bg=PANEL).pack(side="left", padx=(0, 6))
        filter_var = tk.StringVar()
        filter_entry = tk.Entry(bar, textvariable=filter_var, font=FONT, bg=PANEL_SOFT,
                                fg=TEXT, insertbackground=TEXT, relief="flat", bd=0,
                                highlightthickness=1, highlightbackground=LINE,
                                highlightcolor=ACCENT)
        filter_entry.pack(side="left", fill="x", expand=True, ipady=7)

        body = tk.Frame(dialog, bg=PANEL)
        body.pack(fill="both", expand=True, padx=(12 if embedded else 18))
        info = tk.Frame(body, bg=PANEL_SOFT, width=272)
        info.pack(side="right", fill="y", padx=(10, 0))
        info.pack_propagate(False)
        # 按钮区先占住底部：字体放大、描述变长时，优先保证「启用/删除/打开目录」可见
        info_actions = tk.Frame(info, bg=PANEL_SOFT)
        info_actions.pack(side="bottom", fill="x", padx=12,
                          pady=(4 if embedded else 8, 6 if embedded else 14))

        table_wrap = tk.Frame(body, bg=PANEL)
        table_wrap.pack(side="left", fill="both", expand=True)
        columns = ("name", "version", "state")
        tree = ttk.Treeview(table_wrap, columns=columns, show="tree headings",
                            style="ML.Treeview", selectmode="browse",
                            height=6 if embedded else 10)
        tree.heading("#0", text="")
        icon_col_w = 52 if embedded else 64
        tree.column("#0", width=icon_col_w, minwidth=icon_col_w, stretch=False,
                     anchor="center")
        for column, title, col_width, stretch, anchor in (
                ("name", i18n.t("mm.col.name"), 170 if embedded else 252, True, "w"),
                ("version", i18n.t("mm.col.version"), 100 if embedded else 128, False, "w"),
                ("state", i18n.t("mm.col.state"), 64 if embedded else 84, False, "center")):
            tree.heading(column, text=title)
            tree.column(column, width=col_width, anchor=anchor, stretch=stretch)
        tree.pack(side="left", fill="both", expand=True)
        scroll = ttk.Scrollbar(table_wrap, orient="vertical", style="ML.Vertical.TScrollbar", command=tree.yview)
        scroll.pack(side="right", fill="y")
        tree.configure(yscrollcommand=scroll.set)

        icon_label = tk.Label(info, bg=PANEL_SOFT)
        icon_label.pack(pady=(4 if embedded else 16, 4 if embedded else 8))
        name_label = self._label(info, i18n.t("mm.pick"), font=FONT_BOLD, bg=PANEL_SOFT,
                                 wraplength=236, justify="left")
        name_label.pack(anchor="w", padx=16)
        meta_label = self._label(info, "", font=FONT_SM, fg=MUTED, bg=PANEL_SOFT,
                                 wraplength=236, justify="left")
        meta_label.pack(anchor="w", padx=16, pady=(4 if embedded else 6, 0))
        file_label = self._label(info, "", font=FONT_SM, fg=MUTED, bg=PANEL_SOFT,
                                 wraplength=236, justify="left")
        file_label.pack(anchor="w", padx=16, pady=(4 if embedded else 8, 0))
        desc_label = self._label(info, "", font=FONT_SM, fg=TEXT, bg=PANEL_SOFT,
                                 wraplength=236, justify="left")
        desc_label.pack(anchor="w", padx=16, pady=(4 if embedded else 8, 0))

        btn_pady = 4 if embedded else 7
        toggle_button = self._button(info_actions, i18n.t("mm.toggle"), lambda: toggle_mods(),
                                     kind="primary", pady=btn_pady)
        toggle_button.pack(fill="x")
        self._button(info_actions, i18n.t("mm.delete"), lambda: delete_mods(),
                     kind="danger", pady=btn_pady).pack(fill="x",
                                                        pady=(4 if embedded else 6, 0))
        self._button(info_actions, i18n.t("mm.reveal"), lambda: reveal_selected(),
                     kind="ghost", pady=btn_pady).pack(fill="x",
                                                       pady=(4 if embedded else 6, 0))

        entries: dict[str, dict] = {}
        photos: dict[str, tk.PhotoImage] = {}
        scanned = {"items": []}
        icon_dir = os.path.join(APP_DIR, "cache", "modicons")

        def placeholder_for(target: int = 32) -> tk.PhotoImage:
            # 干净的 1px 描边空图标位；旧版上下两条粗 LINE 在详情卡里像一条灰横条
            photo = photos.get(f"blank{target}")
            if photo is None:
                photo = tk.PhotoImage(width=target, height=target)
                photo.put(PANEL_SOFT, to=(0, 0, target, target))
                for i in range(target):
                    photo.put(LINE, to=(i, 0, i + 1, 1))
                    photo.put(LINE, to=(i, target - 1, i + 1, target))
                    photo.put(LINE, to=(0, i, 1, i + 1))
                    photo.put(LINE, to=(target - 1, i, target, i + 1))
                photos[f"blank{target}"] = photo
            return photo

        def placeholder() -> tk.PhotoImage:
            return placeholder_for(32)

        def icon_for(item: dict, target: int = 32) -> tk.PhotoImage | None:
            member = item.get("icon") or ""
            if not member:
                return None
            try:
                stamp = f"{item['path']}{os.path.getmtime(item['path'])}"
            except OSError:
                stamp = item["path"]
            key = hashlib.sha1(stamp.encode("utf-8", "replace")).hexdigest()[:16]
            cache_key = f"{key}@{target}"
            if cache_key in photos:
                return photos[cache_key]
            path = os.path.join(icon_dir, key + ".png")
            if not (os.path.exists(path) and os.path.getsize(path) > 0):
                blob = mods.read_icon(item["path"], member)
                if not blob:
                    return None
                try:
                    os.makedirs(icon_dir, exist_ok=True)
                    with open(path, "wb") as handle:
                        handle.write(blob)
                except OSError:
                    return None
            try:
                photo = tk.PhotoImage(file=path)
            except tk.TclError:
                # 缓存坏了（比如老版本留下的坏 PNG）就删掉，下次重新从 jar 里抠
                try:
                    os.remove(path)
                except OSError:
                    pass
                return None
            if photo.width() > target or photo.height() > target:
                # 向上取整：保证缩完宽高都不超过目标尺寸（向下取整会让 48px 图标原样塞进 32px 列）
                scale = max(photo.width(), photo.height())
                factor = max(1, (scale + target - 1) // target)
                photo = photo.subsample(factor)
            elif photo.width() < target:
                # 小图标（16×16 之类）用 zoom 放大，整数倍，别让它缩成一小块
                factor = max(1, target // max(1, photo.width()))
                if factor > 1 and photo.width() * factor <= target * 2:
                    photo = photo.zoom(factor)
            photos[cache_key] = photo
            return photo

        def selected_items() -> list[dict]:
            return [entries[iid] for iid in tree.selection() if iid in entries]

        def human_size(value: int) -> str:
            size = float(value or 0)
            for unit in ("B", "KB", "MB", "GB"):
                if size < 1024 or unit == "GB":
                    return f"{size:.0f} {unit}" if unit == "B" else f"{size:.1f} {unit}"
                size /= 1024
            return f"{size:.1f} GB"

        def show_info(_event=None) -> None:
            items = selected_items()
            item = items[0] if items else None
            if item is None:
                icon_label.configure(image="")
                photos["detail"] = placeholder_for(32 if embedded else 64)
                icon_label.configure(image=photos["detail"])
                name_label.configure(text=i18n.t("mm.pick_detail"))
                meta_label.configure(text="")
                file_label.configure(text="")
                desc_label.configure(text="")
                toggle_button.configure(text=i18n.t("mm.toggle"), state="disabled")
                return
            toggle_button.configure(state="normal",
                                    text=i18n.t("mm.toggle_on") if item["enabled"]
                                    else i18n.t("mm.toggle_off"))
            photo = icon_for(item, 32 if embedded else 64)
            if photo is not None:
                icon_label.configure(image=photo)
            else:
                photos["detail"] = placeholder_for(32 if embedded else 64)
                icon_label.configure(image=photos["detail"])
            name_label.configure(text=item.get("name") or item["file"])
            meta = []
            if item.get("version"):
                meta.append(i18n.t("mm.meta_version", v=item["version"]))
            if item.get("loader"):
                meta.append(item["loader"])
            if item.get("mc"):
                meta.append(i18n.t("mm.meta_mc", mc=item["mc"]))
            meta_label.configure(text=" · ".join(meta) or i18n.t("mm.no_info"))
            file_label.configure(text=f"{item['file']} · {human_size(item.get('size', 0))}")
            desc_text = item.get("desc") or ""
            if embedded and len(desc_text) > 70:
                desc_text = desc_text[:70].rstrip() + "…"
            desc_label.configure(text=desc_text)
            if item.get("error"):
                desc_label.configure(text=item["error"], fg=WARN)
            else:
                desc_label.configure(fg=TEXT)

        def reload_mods(focus_file: str = "", rescan: bool = True) -> None:
            keep = tree.selection()
            keep_iid = keep[0] if keep else ""
            tree.delete(*tree.get_children())
            entries.clear()
            if rescan:
                photos.clear()
                mods.ensure_mods_dir(game_dir)
                scanned["items"] = mods.scan(game_dir)
            data = scanned["items"]
            needle = filter_var.get().strip().lower()
            shown = 0
            for item in data:
                haystack = f"{item['file']} {item.get('name', '')}".lower()
                if needle and needle not in haystack:
                    continue
                state_text = i18n.t("mm.state_on") if item["enabled"] else i18n.t("mm.state_off")
                if item.get("error"):
                    state_text = i18n.t("mm.state_error")
                photo = icon_for(item) or placeholder()
                iid = tree.insert("", "end", image=photo, values=(
                    item.get("name") or item["file"], item.get("version") or "—", state_text))
                entries[iid] = item
                shown += 1
            enabled = sum(1 for item in data if item["enabled"])
            text = i18n.t("mm.counter", total=len(data), on=enabled)
            if needle:
                text += i18n.t("mm.counter_filter", shown=shown)
            if not data:
                text = i18n.t("mm.empty")
            counter.configure(text=text)
            children = tree.get_children()
            if focus_file:
                keep_iid = next((iid for iid in children
                                 if entries[iid]["file"].lower() == focus_file.lower()), keep_iid) or keep_iid
            if children:
                target = keep_iid if keep_iid in entries else children[0]
                tree.selection_set(target)
                tree.focus(target)
                tree.see(target)
            show_info()

        def add_mods(paths: list[str] | None = None) -> None:
            """PCL 式添加：点按钮选 jar，或直接把 jar 拖进窗口；同名先问，加完选中新模组。"""
            if paths is None:
                picked = filedialog.askopenfilenames(
                    parent=dialog, title=i18n.t("mm.add_title"),
                    filetypes=[(i18n.t("mm.filetype_jar"), "*.jar"),
                               (i18n.t("mm.filetype_all"), "*.*")])
                paths = list(picked or [])
                if not paths:
                    return  # 用户点了取消，别弹「只支持 jar」吓人
            files = [p for p in (paths or []) if os.path.isfile(p)]
            if not any(p.lower().endswith(".jar") for p in files):
                messagebox.showinfo(
                    i18n.t("mm.add"),
                    i18n.t("mm.add_only_jar") if not files
                    else i18n.t("mm.add_no_jar", n=len(files)), parent=dialog)
                return
            try:
                added, replaced, skipped = self.install_mod_files(files, parent=dialog)
            except Exception as error:  # noqa: BLE001
                messagebox.showerror(i18n.t("mm.add_fail"), str(error), parent=dialog)
                return
            if not added and not replaced:
                flash(i18n.t("mm.add_none"))
                return
            words = []
            if added:
                words.append(i18n.t("mm.add_words_added", n=len(added)))
            if replaced:
                words.append(i18n.t("mm.add_words_replaced", n=len(replaced)))
            if skipped:
                words.append(i18n.t("mm.add_words_skipped", n=skipped))
            text = "、".join(words) if words else i18n.t("mm.add_words_none")
            self.log(i18n.t("mm.add_log", text=text), "ok")
            reload_mods((added or replaced or [""])[0])
            flash(i18n.t("mm.add_flash", text=text))

        def toggle_mods() -> None:
            items = selected_items()
            if not items:
                messagebox.showinfo(i18n.t("vset.tip_title"), i18n.t("mm.need_select"),
                                    parent=dialog)
                return
            for item in items:
                try:
                    new_path = mods.set_enabled(item["path"], not item["enabled"])
                except Exception as error:  # noqa: BLE001
                    messagebox.showerror(i18n.t("mm.op_fail"), str(error), parent=dialog)
                    break
                self.log(i18n.t("mm.log_disable", name=os.path.basename(new_path))
                         if item["enabled"]
                         else i18n.t("mm.log_enable", name=os.path.basename(new_path)),
                         "muted")
            reload_mods()

        def delete_mods() -> None:
            items = selected_items()
            if not items:
                messagebox.showinfo(i18n.t("vset.tip_title"), i18n.t("mm.need_select"),
                                    parent=dialog)
                return
            listing = "\n".join(item["file"] for item in items[:8])
            if len(items) > 8:
                listing += i18n.t("mm.delete_more", n=len(items) - 8)
            if not messagebox.askyesno(
                    i18n.t("mm.delete_title"),
                    i18n.t("mm.delete_confirm", n=len(items), listing=listing),
                    icon="warning", default="no", parent=dialog):
                return
            for item in items:
                try:
                    mods.remove(item["path"])
                except Exception as error:  # noqa: BLE001
                    messagebox.showerror(i18n.t("mm.delete_fail"), str(error), parent=dialog)
                    break
            self.log(i18n.t("mm.log_deleted", n=len(items)), "warn")
            reload_mods()

        def reveal_selected() -> None:
            items = selected_items()
            if not items:
                messagebox.showinfo(i18n.t("vset.tip_title"), i18n.t("mm.need_select"),
                                    parent=dialog)
                return
            path = items[0]["path"]
            try:
                subprocess.Popen(["explorer.exe", "/select,", path])
            except OSError as error:
                messagebox.showerror(i18n.t("mm.open_fail"), str(error), parent=dialog)

        def open_folder() -> None:
            folder = mods.ensure_mods_dir(game_dir)
            try:
                os.startfile(folder)  # noqa: S606 - Windows 打开资源管理器
            except OSError as error:
                messagebox.showerror(i18n.t("mm.open_fail"), str(error), parent=dialog)

        def open_search() -> None:
            if not embedded:
                try:
                    dialog.grab_release()
                except tk.TclError:
                    pass
            window = self.open_mod_search_dialog(reload_mods, parent=dialog)

            if not embedded:
                def restore_grab(event) -> None:
                    if event.widget is not window:
                        return
                    try:
                        dialog.grab_set()
                    except tk.TclError:
                        pass

                window.bind("<Destroy>", restore_grab)

        menu = tk.Menu(dialog, tearoff=0, bg=PANEL_SOFT, fg=TEXT, bd=0,
                       activebackground=ACCENT, activeforeground="#08130c")
        menu.add_command(label=i18n.t("mm.menu_toggle"), command=lambda: toggle_mods())
        menu.add_command(label=i18n.t("mm.menu_delete"), command=lambda: delete_mods())
        menu.add_separator()
        menu.add_command(label=i18n.t("mm.menu_reveal"), command=lambda: reveal_selected())
        menu.add_command(label=i18n.t("mm.menu_folder"), command=lambda: open_folder())

        def popup(event) -> None:
            row = tree.identify_row(event.y)
            if row:
                tree.selection_set(row)
                tree.focus(row)
                show_info()
            try:
                menu.tk_popup(event.x_root, event.y_root)
            finally:
                menu.grab_release()

        tree.bind("<<TreeviewSelect>>", show_info)
        tree.bind("<Button-3>", popup)
        tree.bind("<Double-1>", lambda _e: reveal_selected())
        filter_var.trace_add("write", lambda *_args: reload_mods(rescan=False))

        footer = tk.Frame(dialog, bg=PANEL)
        footer.pack(fill="x", padx=(12 if embedded else 18),
                    pady=(2 if embedded else 8, 4 if embedded else 14))
        hint_default = i18n.t("mm.hint_embed") if embedded else i18n.t("mm.hint")
        hint_label = self._label(footer, hint_default, font=FONT_SM, fg=MUTED, bg=PANEL,
                                 wraplength=700 if embedded else 680, justify="left")
        hint_label.pack(side="left")
        if not embedded:
            self._button(footer, i18n.t("mm.close"), dialog.destroy,
                         kind="ghost").pack(side="right")

        flash_after: list[str] = []

        def flash(text: str) -> None:
            """底部提示条临时换成结果文字，几秒后自己变回去（不走弹窗）。"""
            for after_id in list(flash_after):
                try:
                    dialog.after_cancel(after_id)
                except tk.TclError:
                    pass
            flash_after.clear()
            hint_label.configure(text=text, fg=ACCENT)

            def restore() -> None:
                flash_after.clear()
                try:
                    hint_label.configure(text=hint_default, fg=MUTED)
                except tk.TclError:
                    pass

            flash_after.append(dialog.after(4000, restore))

        def on_drop(paths: list[str]) -> None:
            try:
                dialog.lift()
            except tk.TclError:
                return
            add_mods(paths)

        if dropfiles.accept(dialog, on_drop):
            def release_hook(event) -> None:
                if event.widget is dialog:
                    dropfiles.release(dialog)
            dialog.bind("<Destroy>", release_hook, add="+")
        else:
            hint_label.configure(text=i18n.t("mm.hint_no_drop"))

        reload_mods()

    # ------------------------------------------------------------ 资源包 / 存档
    def open_mod_update_dialog(self) -> None:
        """检查模组更新（对齐 PCL 的「检查模组更新」）：列出可更新的，支持一键更新。"""
        version_id = self.selected_version()
        if not version_id:
            messagebox.showinfo(i18n.t("mu.title"), i18n.t("mu.need_version"))
            return
        inst = self.selected_instance()
        game_dir = self.active_game_dir()
        if not inst:
            game_dir = self.prepare_version_dir(version_id)
        mc_version, loader = self._current_loader()

        dialog = self._make_dialog(i18n.t("mu.title"), 880, 650)
        head = tk.Frame(dialog, bg=PANEL)
        head.pack(fill="x", padx=18, pady=(16, 6))
        titles = tk.Frame(head, bg=PANEL)
        titles.pack(side="left", anchor="w")
        self._label(titles, i18n.t("mu.title"), font=FONT_BOLD, bg=PANEL).pack(anchor="w")
        sub = f"{version_id} · Minecraft {mc_version or '?'}"
        if loader:
            sub += f" · {loader}"
        self._label(titles, i18n.t("mu.sub", version=sub), font=FONT_SM, fg=MUTED,
                    bg=PANEL).pack(anchor="w", pady=(4, 0))
        counter = self._label(head, "", font=FONT_SM, fg=MUTED, bg=PANEL)
        counter.pack(side="right")

        bar = tk.Frame(dialog, bg=PANEL)
        bar.pack(fill="x", padx=18, pady=(0, 8))
        status = self._label(bar, "", font=FONT_SM, fg=MUTED, bg=PANEL)
        status.pack(side="left")
        # 从右往左 pack：界面上依次是「更新选中的 / 全部更新 / 关闭」
        close_btn = self._button(bar, i18n.t("mu.close"), lambda: close(), kind="ghost")
        close_btn.pack(side="right")
        all_btn = self._button(bar, i18n.t("mu.update_all"), lambda: start_update(False),
                               kind="primary")
        all_btn.pack(side="right", padx=8)
        sel_btn = self._button(bar, i18n.t("mu.update_sel"), lambda: start_update(True),
                               kind="ghost")
        sel_btn.pack(side="right")

        table_wrap = tk.Frame(dialog, bg=PANEL)
        table_wrap.pack(fill="both", expand=True, padx=18, pady=(0, 16))
        columns = ("now", "new", "state")
        tree = ttk.Treeview(table_wrap, columns=columns, show="tree headings",
                            style="ML.Treeview", selectmode="extended")
        tree.heading("#0", text=i18n.t("mu.col.mod"))
        tree.column("#0", width=300, minwidth=200, stretch=True, anchor="w")
        for column, title, col_width, stretch, anchor_side in (
                ("now", i18n.t("mu.col.now"), 180, False, "w"),
                ("new", i18n.t("mu.col.new"), 180, False, "w"),
                ("state", i18n.t("mu.col.state"), 120, False, "center")):
            tree.heading(column, text=title)
            tree.column(column, width=col_width, anchor=anchor_side, stretch=stretch)
        tree.pack(side="left", fill="both", expand=True)
        scroll = ttk.Scrollbar(table_wrap, orient="vertical", style="ML.Vertical.TScrollbar", command=tree.yview)
        scroll.pack(side="right", fill="y")
        tree.configure(yscrollcommand=scroll.set)
        tree.tag_configure("update", foreground=ACCENT)
        tree.tag_configure("muted", foreground=MUTED)

        cancel = threading.Event()
        rows: dict[str, dict] = {}
        state = {"checking": False, "updating": False, "found": 0}
        order = {"update": 0, "latest": 1, "unknown": 2, "missing": 3}

        def resort() -> None:
            """并发查完的顺序是乱的，按「可更新 → 已是最新 → 比不了 → 没对上」+ 名字重排。"""
            if not alive():
                return
            wanted = sorted(rows.items(),
                            key=lambda kv: (order.get(kv[1].get("state"), 9),
                                            (kv[1].get("name") or "").lower()))
            for position, (iid, _row) in enumerate(wanted):
                try:
                    tree.move(iid, "", position)
                except tk.TclError:
                    pass

        def alive() -> bool:
            try:
                return bool(dialog.winfo_exists())
            except tk.TclError:
                return False

        def set_status(text: str) -> None:
            if alive():
                status.configure(text=text)

        def set_counter(text: str) -> None:
            if alive():
                counter.configure(text=text)

        def add_row(row: dict) -> None:
            if not alive():
                return
            iid = row.get("mod_id") or row.get("file") or ""
            if not iid or tree.exists(iid):
                return
            rows[iid] = row
            tag = ()
            if row.get("state") == "update":
                tag = ("update",)
                state["found"] += 1
            elif row.get("state") == "missing":
                tag = ("muted",)
            try:
                tree.insert("", "end", iid=iid, text=row.get("name") or iid,
                            values=(row.get("installed") or "?",
                                    row.get("latest") or "?",
                                    i18n.t("mu.state." + (row.get("state") or "missing"))),
                            tags=tag)
            except tk.TclError:
                pass
            resort()

        def mark_updated(row: dict) -> None:
            row["state"] = "latest"
            if not alive():
                return
            iid = row.get("mod_id") or ""
            if tree.exists(iid):
                tree.item(iid, tags=())
                tree.set(iid, "state", i18n.t("mu.state.latest"))
            resort()

        def run_check() -> None:
            if state["checking"] or state["updating"]:
                return
            state["checking"] = True
            state["found"] = 0
            cancel.clear()
            for iid in list(rows):
                rows.pop(iid, None)
                if tree.exists(iid):
                    tree.delete(iid)
            set_status(i18n.t("mu.checking", done=0, total=0))

            def on_item(row: dict) -> None:
                self.post(add_row, row)

            def on_progress(done: int, total: int) -> None:
                self.post(set_status, i18n.t("mu.checking", done=done, total=total))

            def worker() -> None:
                error = ""
                try:
                    found = modupdate.check(game_dir, mc_version or "", loader or "",
                                            cancel=cancel, on_item=on_item,
                                            on_progress=on_progress)
                except net.Cancelled:
                    found = []
                except Exception as problem:  # noqa: BLE001
                    found = []
                    error = str(problem)
                self.post(finish_check, found, error)

            threading.Thread(target=worker, daemon=True).start()

        def finish_check(rows_done: list, error: str) -> None:
            state["checking"] = False
            if not alive():
                return
            if error:
                set_status(i18n.t("mu.failed", error=error[:120]))
            elif not rows_done:
                set_status(i18n.t("mu.empty"))
            else:
                counts = modupdate.summarize(rows_done)
                set_status(i18n.t("mu.done", update=counts["update"],
                                  latest=counts["latest"]))
            set_counter(i18n.t("mu.count", n=len(rows_done)))

        def start_update(only_selected: bool) -> None:
            if state["checking"] or state["updating"]:
                return
            if only_selected:
                picks = [iid for iid in tree.selection() if iid in rows]
                targets = [rows[iid] for iid in picks if rows[iid].get("state") == "update"]
            else:
                targets = [row for row in rows.values() if row.get("state") == "update"]
            if not targets:
                messagebox.showinfo(i18n.t("mu.title"), i18n.t("mu.nothing"))
                return
            if not messagebox.askyesno(
                    i18n.t("mu.title"),
                    f"更新 {len(targets)} 个模组？旧的 jar 会被新版本替换，"
                    "重启游戏才生效。"):
                return
            state["updating"] = True
            cancel.clear()

            def worker() -> None:
                done = 0
                failed: list[str] = []
                for row in targets:
                    if cancel.is_set():
                        break
                    self.post(set_status, i18n.t("mu.updating", name=row.get("name") or ""))
                    try:
                        items = modsearch.plan(row["project_id"], mc_version or None,
                                              loader or None, with_required=False,
                                              cancel=cancel)
                        modsearch.download(items, game_dir, cancel=cancel)
                        done += 1
                        self.post(mark_updated, row)
                    except net.Cancelled:
                        break
                    except Exception as problem:  # noqa: BLE001 - 单个失败不影响别的
                        failed.append(f"{row.get('name')}: {problem}")
                self.post(finish_update, done, failed)

            threading.Thread(target=worker, daemon=True).start()

        def finish_update(done: int, failed: list) -> None:
            state["updating"] = False
            if not alive():
                return
            if failed:
                set_status(i18n.t("mu.failed", error=failed[0][:120]))
                messagebox.showwarning(i18n.t("mu.title"), "\n".join(failed[:6]))
            else:
                set_status(i18n.t("mu.updated", n=done))

        def close() -> None:
            if state["updating"]:
                return
            cancel.set()
            dialog.destroy()

        dialog.protocol("WM_DELETE_WINDOW", close)
        dialog.after(120, run_check)

    def _make_dialog(self, title: str, width: int, height: int) -> tk.Toplevel:
        dialog = tk.Toplevel(self)
        dialog.title(title)
        dialog.configure(bg=PANEL)
        dialog.transient(self)
        dialog.update_idletasks()
        x = self.winfo_rootx() + (self.winfo_width() - width) // 2
        y = self.winfo_rooty() + (self.winfo_height() - height) // 2
        dialog.geometry(f"{width}x{height}+{max(0, x)}+{max(0, y)}")
        dialog.grab_set()
        return dialog

    @staticmethod
    def _human_size(value: int) -> str:
        size = float(value or 0)
        for unit in ("B", "KB", "MB", "GB"):
            if size < 1024 or unit == "GB":
                return f"{size:.0f} {unit}" if unit == "B" else f"{size:.1f} {unit}"
            size /= 1024
        return f"{size:.1f} GB"

    def open_backup_dialog(self) -> None:
        """存档备份列表：还原 / 删除 / 打开备份文件夹（对齐 PCL 的存档备份）。"""
        version_id = self.selected_version()
        if not version_id:
            messagebox.showinfo(i18n.t("bk.title"), i18n.t("crash.pick"))
            return
        inst = self.selected_instance()
        game_dir = self.active_game_dir()
        if not inst:
            game_dir = self.prepare_version_dir(version_id)

        dialog = self._make_dialog(i18n.t("bk.title"), 820, 640)
        head = tk.Frame(dialog, bg=PANEL)
        head.pack(fill="x", padx=18, pady=(16, 6))
        titles = tk.Frame(head, bg=PANEL)
        titles.pack(side="left", anchor="w")
        self._label(titles, i18n.t("bk.title"), font=FONT_BOLD, bg=PANEL).pack(anchor="w")
        self._label(titles, f"{version_id} · {i18n.t('bk.sub')}", font=FONT_SM, fg=MUTED,
                    bg=PANEL).pack(anchor="w", pady=(4, 0))
        counter = self._label(head, "", font=FONT_SM, fg=MUTED, bg=PANEL)
        counter.pack(side="right")

        bar = tk.Frame(dialog, bg=PANEL)
        bar.pack(fill="x", padx=18, pady=(0, 8))
        self._button(bar, i18n.t("bk.open_folder"),
                     lambda: open_folder(), kind="ghost").pack(side="right")
        self._button(bar, i18n.t("bk.refresh"), lambda: reload(),
                     kind="ghost").pack(side="right", padx=(0, 8))
        hint = self._label(bar, "", font=FONT_SM, fg=MUTED, bg=PANEL)
        hint.pack(side="left")

        table_wrap = tk.Frame(dialog, bg=PANEL)
        table_wrap.pack(fill="both", expand=True, padx=18)
        tree = ttk.Treeview(table_wrap, columns=("world", "file", "time", "size"),
                            show="headings", style="ML.Treeview", selectmode="browse")
        for column, key, col_width, stretch, anchor_side in (
                ("world", "bk.col.world", 150, False, "w"),
                ("file", "bk.col.file", 300, True, "w"),
                ("time", "bk.col.time", 150, False, "w"),
                ("size", "bk.col.size", 90, False, "e")):
            tree.heading(column, text=i18n.t(key))
            tree.column(column, width=col_width, anchor=anchor_side, stretch=stretch)
        tree.pack(side="left", fill="both", expand=True)
        scroll = ttk.Scrollbar(table_wrap, orient="vertical", style="ML.Vertical.TScrollbar", command=tree.yview)
        scroll.pack(side="right", fill="y")
        tree.configure(yscrollcommand=scroll.set)

        entries: dict[str, dict] = {}

        def selected() -> dict | None:
            picked = tree.selection()
            return entries.get(picked[0]) if picked else None

        def human_size(size: int) -> str:
            value = float(size or 0)
            for unit in ("B", "KB", "MB", "GB"):
                if value < 1024 or unit == "GB":
                    return f"{value:.0f} {unit}" if unit == "B" else f"{value:.1f} {unit}"
                value /= 1024
            return f"{value:.1f} GB"

        def reload() -> None:
            tree.delete(*tree.get_children())
            entries.clear()
            rows = worlds.list_backups(game_dir)
            for item in rows:
                stamp = time.strftime("%Y-%m-%d %H:%M:%S",
                                      time.localtime(item["time"])) if item["time"] else "—"
                node = tree.insert("", "end", values=(item["world"], item["file"], stamp,
                                                      human_size(item["size"])))
                entries[node] = item
            counter.configure(text=i18n.t("bk.count", n=len(rows)))
            hint.configure(text="" if rows else i18n.t("bk.empty"))
            if rows:
                first = tree.get_children()[0]
                tree.selection_set(first)

        def open_folder() -> None:
            path = worlds.backups_dir(game_dir)
            try:
                os.makedirs(path, exist_ok=True)
                os.startfile(path)  # noqa: S606 - Windows 打开资源管理器
            except OSError as error:
                messagebox.showwarning(i18n.t("bk.title"), f"{path}\n\n{error}")

        def restore() -> None:
            item = selected()
            if not item:
                messagebox.showinfo(i18n.t("bk.title"), i18n.t("bk.empty"))
                return
            if not messagebox.askyesno(i18n.t("bk.title"),
                                       i18n.t("bk.restore_ask", file=item["file"]),
                                       parent=dialog):
                return
            try:
                target = worlds.restore_backup(item["path"], game_dir)
            except Exception as error:  # noqa: BLE001 - 失败要提示而不是崩
                messagebox.showerror(i18n.t("bk.title"),
                                     i18n.t("bk.fail", error=error), parent=dialog)
                self.log(i18n.t("bk.fail", error=error), "error")
                return
            self.log(i18n.t("bk.restored_log", file=item["file"], path=target), "ok")
            self.sound("ok")
            messagebox.showinfo(i18n.t("bk.title"), i18n.t("bk.restored", path=target),
                                parent=dialog)
            reload()

        def delete() -> None:
            item = selected()
            if not item:
                return
            if not messagebox.askyesno(i18n.t("bk.title"),
                                       i18n.t("bk.delete_ask", file=item["file"]),
                                       parent=dialog):
                return
            try:
                worlds.delete_backup(item["path"])
            except OSError as error:
                messagebox.showerror(i18n.t("bk.title"), str(error), parent=dialog)
                return
            self.log(i18n.t("bk.deleted", file=item["file"]), "warn")
            reload()

        tree.bind("<Double-1>", lambda _event: restore())

        buttons = tk.Frame(dialog, bg=PANEL)
        buttons.pack(fill="x", padx=18, pady=12)
        self._button(buttons, i18n.t("bk.close"), dialog.destroy,
                     kind="ghost").pack(side="right")
        self._button(buttons, i18n.t("bk.restore"), restore,
                     kind="primary").pack(side="right", padx=(0, 8))
        self._button(buttons, i18n.t("bk.delete"), delete, kind="danger").pack(side="left")
        reload()

    def open_packs_dialog(self) -> None:
        version_id = self.selected_version() or "未选择版本"
        inst = self.selected_instance()
        game_dir = self.active_game_dir()
        if not inst and self.selected_version():
            game_dir = self.prepare_version_dir(self.selected_version())

        dialog = self._make_dialog("资源包管理", 940, 620)
        head = tk.Frame(dialog, bg=PANEL)
        head.pack(fill="x", padx=18, pady=(16, 6))
        titles = tk.Frame(head, bg=PANEL)
        titles.pack(side="left", anchor="w")
        self._label(titles, "资源包管理", font=FONT_BOLD, bg=PANEL).pack(anchor="w")
        note = (f"{version_id} · 只影响这个版本；启停列表和游戏里的「资源包」页面一致，"
                "重启游戏才生效")
        self._label(titles, note, font=FONT_SM, fg=MUTED, bg=PANEL).pack(anchor="w", pady=(4, 0))
        counter = self._label(head, "", font=FONT_SM, fg=MUTED, bg=PANEL)
        counter.pack(side="right")

        bar = tk.Frame(dialog, bg=PANEL)
        bar.pack(fill="x", padx=18, pady=(0, 8))
        self._button(bar, "打开文件夹", lambda: open_folder(), kind="ghost").pack(side="right")
        self._button(bar, "添加资源包", lambda: add_pack(), kind="primary").pack(
            side="right", padx=8)
        self._label(bar, "筛选", font=FONT_SM, fg=MUTED, bg=PANEL).pack(side="left", padx=(0, 6))
        filter_var = tk.StringVar()
        tk.Entry(bar, textvariable=filter_var, font=FONT, bg=PANEL_SOFT, fg=TEXT,
                 insertbackground=TEXT, relief="flat", bd=0, highlightthickness=1,
                 highlightbackground=LINE, highlightcolor=ACCENT).pack(
            side="left", fill="x", expand=True, ipady=7)

        body = tk.Frame(dialog, bg=PANEL)
        body.pack(fill="both", expand=True, padx=18)
        info = tk.Frame(body, bg=PANEL_SOFT, width=272)
        info.pack(side="right", fill="y", padx=(10, 0))
        info.pack_propagate(False)

        table_wrap = tk.Frame(body, bg=PANEL)
        table_wrap.pack(side="left", fill="both", expand=True)
        tree = ttk.Treeview(table_wrap, columns=("name", "state", "size"),
                            show="headings", style="ML.Treeview", selectmode="browse")
        for column, title, col_width, stretch, anchor in (
                ("name", "资源包", 330, True, "w"), ("state", "状态", 84, False, "center"),
                ("size", "大小", 90, False, "e")):
            tree.heading(column, text=title)
            tree.column(column, width=col_width, anchor=anchor, stretch=stretch)
        tree.pack(side="left", fill="both", expand=True)
        scroll = ttk.Scrollbar(table_wrap, orient="vertical", style="ML.Vertical.TScrollbar", command=tree.yview)
        scroll.pack(side="right", fill="y")
        tree.configure(yscrollcommand=scroll.set)

        name_label = self._label(info, "选一个资源包", font=FONT_BOLD, bg=PANEL_SOFT,
                                 wraplength=236, justify="left")
        name_label.pack(anchor="w", padx=16, pady=(18, 0))
        meta_label = self._label(info, "", font=FONT_SM, fg=MUTED, bg=PANEL_SOFT,
                                 wraplength=236, justify="left")
        meta_label.pack(anchor="w", padx=16, pady=(8, 0))
        desc_label = self._label(info, "", font=FONT_SM, fg=TEXT, bg=PANEL_SOFT,
                                 wraplength=236, justify="left")
        desc_label.pack(anchor="w", padx=16, pady=(10, 0))

        actions = tk.Frame(info, bg=PANEL_SOFT)
        actions.pack(side="bottom", fill="x", padx=12, pady=(8, 14))
        toggle_button = self._button(actions, "启用 / 停用", lambda: toggle(), kind="primary")
        toggle_button.pack(fill="x")
        order_row = tk.Frame(actions, bg=PANEL_SOFT)
        order_row.pack(fill="x", pady=(6, 0))
        self._button(order_row, "↑ 上移", lambda: move(-1), kind="ghost").pack(
            side="left", expand=True, fill="x")
        self._button(order_row, "↓ 下移", lambda: move(1), kind="ghost").pack(
            side="left", expand=True, fill="x", padx=(6, 0))
        self._button(actions, "删除这个资源包", lambda: delete_pack(), kind="danger").pack(
            fill="x", pady=(6, 0))

        entries: dict[str, dict] = {}
        cache = {"items": []}

        def selected() -> dict | None:
            picked = tree.selection()
            return entries.get(picked[0]) if picked else None

        def show_info(_event=None) -> None:
            item = selected()
            if item is None:
                name_label.configure(text="选一个资源包")
                meta_label.configure(text="")
                desc_label.configure(text="")
                toggle_button.configure(text="启用 / 停用", state="disabled")
                return
            toggle_button.configure(
                state="normal", text="停用这个资源包" if item["enabled"] else "启用这个资源包")
            name_label.configure(text=item["name"])
            meta_label.configure(text=f"{item['kind']} · {self._human_size(item['size'])}")
            if item["desc"]:
                desc_label.configure(text=item["desc"], fg=TEXT)
            elif item["enabled"]:
                desc_label.configure(text="已启用，排在游戏资源包列表里", fg=MUTED)
            else:
                desc_label.configure(text="未启用（文件已改名成 .disabled，游戏读不到）", fg=MUTED)

        def reload_packs(focus: str = "") -> None:
            keep = selected()
            keep_file = keep["file"] if keep else focus
            tree.delete(*tree.get_children())
            entries.clear()
            packs.ensure_dir(game_dir)
            cache["items"] = packs.scan(game_dir)
            needle = filter_var.get().strip().lower()
            shown = 0
            for item in cache["items"]:
                if needle and needle not in item["name"].lower():
                    continue
                iid = tree.insert("", "end", values=(
                    item["name"][:-4] if item["name"].lower().endswith(".zip")
                    else item["name"],
                    "启用" if item["enabled"] else "已停用",
                    self._human_size(item["size"])))
                entries[iid] = item
                shown += 1
            enabled = sum(1 for item in cache["items"] if item["enabled"])
            text = f"共 {len(cache['items'])} 个 · 启用 {enabled}"
            if needle:
                text += f" · 筛出 {shown}"
            if not cache["items"]:
                text = "resourcepacks 是空的"
            counter.configure(text=text)
            children = tree.get_children()
            if children:
                target = next((iid for iid in children
                               if keep_file and entries[iid]["file"] == keep_file), children[0])
                tree.selection_set(target)
                tree.focus(target)
                tree.see(target)
            show_info()

        def add_pack() -> None:
            picked = filedialog.askopenfilenames(
                parent=dialog, title="选择资源包 zip",
                filetypes=[("资源包 zip", "*.zip"), ("所有文件", "*.*")])
            if not picked:
                return
            folder = packs.ensure_dir(game_dir)
            added = 0
            for path in picked:
                if not os.path.isfile(path) or not path.lower().endswith(".zip"):
                    continue
                target = os.path.join(folder, os.path.basename(path))
                if os.path.exists(target):
                    if not messagebox.askyesno(
                            "同名资源包", f"{os.path.basename(path)} 已经存在，覆盖吗？",
                            parent=dialog):
                        continue
                try:
                    shutil.copy2(path, target)
                except OSError as error:
                    messagebox.showerror("添加失败", str(error), parent=dialog)
                    continue
                packs.set_enabled({"path": target, "id": packs.pack_id(
                    os.path.basename(path).lower())}, True)
                added += 1
            if added:
                self.log(f"资源包：添加并启用 {added} 个", "ok")
                reload_packs()
                flash(f"已添加 {added} 个资源包（已启用）")

        def toggle() -> None:
            item = selected()
            if item is None:
                return
            try:
                packs.set_enabled(item, not item["enabled"])
            except OSError as error:
                messagebox.showerror("操作失败", str(error), parent=dialog)
                return
            self.log(f"资源包{'停用' if item['enabled'] else '启用'}：{item['name']}", "muted")
            reload_packs(item["file"])

        def move(delta: int) -> None:
            item = selected()
            if item is None:
                return
            if not item["enabled"]:
                flash("先启用才能调顺序")
                return
            if not packs.move(game_dir, item, delta):
                flash("已经到最上 / 最下了")
                return
            reload_packs(item["file"])

        def delete_pack() -> None:
            item = selected()
            if item is None:
                return
            if not messagebox.askyesno(
                    "删除资源包", f"确认删除「{item['name']}」？\n\n文件会直接从 "
                    "resourcepacks 里删掉，不能恢复。", icon="warning", default="no",
                    parent=dialog):
                return
            try:
                if item["enabled"]:
                    packs.set_enabled(item, False)
                packs.remove(item)
            except OSError as error:
                messagebox.showerror("删除失败", str(error), parent=dialog)
                return
            self.log(f"资源包：删除 {item['name']}", "warn")
            reload_packs()

        def open_folder() -> None:
            folder = packs.ensure_dir(game_dir)
            try:
                os.startfile(folder)  # noqa: S606
            except OSError as error:
                messagebox.showerror("打不开", str(error), parent=dialog)

        menu = tk.Menu(dialog, tearoff=0, bg=PANEL_SOFT, fg=TEXT, bd=0,
                       activebackground=ACCENT, activeforeground=ACCENT_FG)
        menu.add_command(label="启用 / 停用", command=lambda: toggle())
        menu.add_command(label="上移", command=lambda: move(-1))
        menu.add_command(label="下移", command=lambda: move(1))
        menu.add_separator()
        menu.add_command(label="删除", command=lambda: delete_pack())
        menu.add_command(label="打开 resourcepacks 文件夹", command=lambda: open_folder())

        def popup(event) -> None:
            row = tree.identify_row(event.y)
            if row:
                tree.selection_set(row)
                tree.focus(row)
                show_info()
            try:
                menu.tk_popup(event.x_root, event.y_root)
            finally:
                menu.grab_release()

        tree.bind("<<TreeviewSelect>>", show_info)
        tree.bind("<Button-3>", popup)
        tree.bind("<Double-1>", lambda _e: toggle())
        filter_var.trace_add("write", lambda *_args: reload_packs())

        footer = tk.Frame(dialog, bg=PANEL)
        footer.pack(fill="x", padx=18, pady=(8, 14))
        hint_default = ("提示：上移 / 下移决定资源包之间的覆盖顺序，越靠上优先级越低；"
                        "停用只是改名成 .disabled，随时能再启用。")
        hint_label = self._label(footer, hint_default, font=FONT_SM, fg=MUTED, bg=PANEL,
                                 wraplength=680, justify="left")
        hint_label.pack(side="left")
        self._button(footer, "关闭", dialog.destroy, kind="ghost").pack(side="right")

        flash_after: list[str] = []

        def flash(text: str) -> None:
            for after_id in list(flash_after):
                try:
                    dialog.after_cancel(after_id)
                except tk.TclError:
                    pass
            flash_after.clear()
            hint_label.configure(text=text, fg=ACCENT)

            def restore() -> None:
                flash_after.clear()
                try:
                    hint_label.configure(text=hint_default, fg=MUTED)
                except tk.TclError:
                    pass

            flash_after.append(dialog.after(4000, restore))

        reload_packs()

    def open_shaders_dialog(self) -> None:
        """光影管理：列出 shaderpacks，启用 / 停用 / 删除 / 添加，可跳在线搜索。"""
        version_id = self.selected_version() or "未选择版本"
        inst = self.selected_instance()
        game_dir = self.active_game_dir()
        if not inst and self.selected_version():
            game_dir = self.prepare_version_dir(self.selected_version())

        dialog = self._make_dialog(i18n.t("sh.title"), 880, 640)
        head = tk.Frame(dialog, bg=PANEL)
        head.pack(fill="x", padx=18, pady=(16, 6))
        titles = tk.Frame(head, bg=PANEL)
        titles.pack(side="left", anchor="w")
        self._label(titles, i18n.t("sh.title"), font=FONT_BOLD, bg=PANEL).pack(anchor="w")
        self._label(titles, i18n.t("sh.note", version=version_id), font=FONT_SM,
                    fg=MUTED, bg=PANEL).pack(anchor="w", pady=(4, 0))
        counter = self._label(head, "", font=FONT_SM, fg=MUTED, bg=PANEL)
        counter.pack(side="right")

        bar = tk.Frame(dialog, bg=PANEL)
        bar.pack(fill="x", padx=18, pady=(0, 8))
        self._button(bar, i18n.t("sh.search"), self.open_shader_search_dialog,
                     kind="ghost").pack(side="right")
        self._button(bar, i18n.t("sh.add"), lambda: add_shader(), kind="primary").pack(
            side="right", padx=8)
        self._button(bar, i18n.t("sh.open_folder"), lambda: open_folder(),
                     kind="ghost").pack(side="right")
        self._label(bar, i18n.t("sh.filter"),
                    font=FONT_SM, fg=MUTED, bg=PANEL).pack(side="left", padx=(0, 6))
        filter_var = tk.StringVar()
        tk.Entry(bar, textvariable=filter_var, font=FONT, bg=PANEL_SOFT, fg=TEXT,
                 insertbackground=TEXT, relief="flat", bd=0, highlightthickness=1,
                 highlightbackground=LINE, highlightcolor=ACCENT).pack(
            side="left", fill="x", expand=True, ipady=7)

        body = tk.Frame(dialog, bg=PANEL)
        body.pack(fill="both", expand=True, padx=18)
        tree = ttk.Treeview(body, columns=("name", "state", "size"),
                            show="headings", style="ML.Treeview", selectmode="browse")
        for column, title, col_width, stretch, anchor in (
                ("name", i18n.t("sh.col_name"), 380, True, "w"),
                ("state", i18n.t("sh.col_state"), 130, False, "center"),
                ("size", i18n.t("sh.col_size"), 110, False, "e")):
            tree.heading(column, text=title)
            tree.column(column, width=col_width, anchor=anchor, stretch=stretch)
        tree.pack(side="left", fill="both", expand=True)
        scroll = ttk.Scrollbar(body, orient="vertical", style="ML.Vertical.TScrollbar", command=tree.yview)
        scroll.pack(side="right", fill="y")
        tree.configure(yscrollcommand=scroll.set)

        entries: dict[str, dict] = {}

        def selected() -> dict | None:
            picked = tree.selection()
            return entries.get(picked[0]) if picked else None

        def reload_shaders(focus: str = "") -> None:
            keep = selected()
            keep_file = keep["file"] if keep else focus
            tree.delete(*tree.get_children())
            entries.clear()
            shaders.ensure_dir(game_dir)
            items = shaders.list_shaders(game_dir)
            needle = filter_var.get().strip().lower()
            shown = 0
            for item in items:
                if needle and needle not in item["name"].lower():
                    continue
                if item["enabled"]:
                    state = i18n.t("sh.state_on")
                elif item["disabled_file"]:
                    state = i18n.t("sh.state_disabled")
                else:
                    state = i18n.t("sh.state_off")
                iid = tree.insert("", "end", values=(
                    item["name"], state, self._human_size(item["size"])))
                entries[iid] = item
                shown += 1
            active = sum(1 for item in items if item["enabled"])
            counter.configure(text=(i18n.t("sh.counter", total=len(items), active=active)
                                    if items else i18n.t("sh.empty")))
            children = tree.get_children()
            if children:
                target = next((iid for iid in children
                               if keep_file and entries[iid]["file"] == keep_file),
                              children[0])
                tree.selection_set(target)
                tree.focus(target)
                tree.see(target)

        def enable_selected() -> None:
            item = selected()
            if item is None:
                flash(i18n.t("sh.no_selection"))
                return
            try:
                shaders.enable_shader(game_dir, item["file"])
            except OSError as error:
                messagebox.showerror(i18n.t("sh.title"), str(error), parent=dialog)
                return
            self.log(i18n.t("sh.enabled", name=item["name"]), "ok")
            reload_shaders(item["file"])

        def disable_current() -> None:
            try:
                shaders.disable_shader(game_dir)
            except OSError as error:
                messagebox.showerror(i18n.t("sh.title"), str(error), parent=dialog)
                return
            self.log(i18n.t("sh.disabled"), "muted")
            reload_shaders()

        def delete_selected() -> None:
            item = selected()
            if item is None:
                flash(i18n.t("sh.no_selection"))
                return
            if not messagebox.askyesno(
                    i18n.t("sh.delete"),
                    i18n.t("sh.confirm_delete", name=item["name"]),
                    icon="warning", default="no", parent=dialog):
                return
            try:
                shaders.delete_shader(game_dir, item["file"])
            except OSError as error:
                messagebox.showerror(i18n.t("sh.delete"), str(error), parent=dialog)
                return
            self.log(i18n.t("sh.deleted", name=item["name"]), "warn")
            reload_shaders()

        def add_shader() -> None:
            picked = filedialog.askopenfilenames(
                parent=dialog, title=i18n.t("sh.add_title"),
                filetypes=[("Shader zip", "*.zip"), ("所有文件", "*.*")])
            if not picked:
                return
            added = 0
            for path in picked:
                if not os.path.isfile(path) or not path.lower().endswith(".zip"):
                    continue
                name = os.path.basename(path)
                target = os.path.join(shaders.shader_dir(game_dir), name)
                if os.path.exists(target) and not messagebox.askyesno(
                        i18n.t("sh.overwrite_title"),
                        i18n.t("sh.overwrite", name=name), parent=dialog):
                    continue
                try:
                    shaders.add_shader(game_dir, path)
                    added += 1
                except OSError as error:
                    messagebox.showerror(i18n.t("sh.add"), str(error), parent=dialog)
            if added:
                self.log(i18n.t("sh.added", n=added), "ok")
                reload_shaders()

        def open_folder() -> None:
            folder = shaders.ensure_dir(game_dir)
            try:
                os.startfile(folder)  # noqa: S606
            except OSError as error:
                messagebox.showerror("打不开", str(error), parent=dialog)

        menu = tk.Menu(dialog, tearoff=0, bg=PANEL_SOFT, fg=TEXT, bd=0,
                       activebackground=ACCENT, activeforeground=ACCENT_FG)
        menu.add_command(label=i18n.t("sh.enable"), command=enable_selected)
        menu.add_command(label=i18n.t("sh.disable"), command=disable_current)
        menu.add_separator()
        menu.add_command(label=i18n.t("sh.delete"), command=delete_selected)
        menu.add_command(label=i18n.t("sh.open_folder"), command=open_folder)

        def popup(event) -> None:
            row = tree.identify_row(event.y)
            if row:
                tree.selection_set(row)
                tree.focus(row)
            try:
                menu.tk_popup(event.x_root, event.y_root)
            finally:
                menu.grab_release()

        tree.bind("<Button-3>", popup)
        tree.bind("<Double-1>", lambda _e: enable_selected())
        filter_var.trace_add("write", lambda *_args: reload_shaders())

        footer = tk.Frame(dialog, bg=PANEL)
        footer.pack(fill="x", padx=18, pady=(8, 14))
        hint_label = self._label(footer, i18n.t("sh.hint"), font=FONT_SM, fg=MUTED,
                                 bg=PANEL, wraplength=430, justify="left")
        hint_label.pack(side="left")
        self._button(footer, i18n.t("sh.delete"), delete_selected,
                     kind="danger").pack(side="right")
        self._button(footer, i18n.t("sh.disable"), disable_current,
                     kind="ghost").pack(side="right", padx=(0, 8))
        self._button(footer, i18n.t("sh.enable"), enable_selected,
                     kind="primary").pack(side="right", padx=(0, 8))
        self._button(footer, i18n.t("sh.close"), dialog.destroy, kind="ghost").pack(side="right", padx=(0, 8))

        flash_after: list[str] = []

        def flash(text: str) -> None:
            for after_id in list(flash_after):
                try:
                    dialog.after_cancel(after_id)
                except tk.TclError:
                    pass
            flash_after.clear()
            hint_label.configure(text=text, fg=ACCENT)

            def restore() -> None:
                flash_after.clear()
                try:
                    hint_label.configure(text=i18n.t("sh.hint"), fg=MUTED)
                except tk.TclError:
                    pass

            flash_after.append(dialog.after(3000, restore))

        reload_shaders()

    def open_crash_dialog(self, version_id: str = "") -> None:
        """对齐 PCL 的「崩溃分析」：读崩溃报告 / latest.log，给原因和建议。"""
        target = version_id or self.selected_version()
        if not target:
            messagebox.showinfo(i18n.t("crash.title"), i18n.t("crash.pick"))
            return
        game_dir = self.active_game_dir()

        dialog = tk.Toplevel(self)
        dialog.title(i18n.t("crash.title"))
        dialog.configure(bg=PANEL)
        width, height = 780, 660
        dialog.geometry(f"{width}x{height}")
        dialog.transient(self)
        dialog.grab_set()
        dialog.update_idletasks()
        x = self.winfo_rootx() + (self.winfo_width() - width) // 2
        y = self.winfo_rooty() + (self.winfo_height() - height) // 2
        dialog.geometry(f"+{max(0, x)}+{max(0, y)}")

        head = tk.Frame(dialog, bg=PANEL)
        head.pack(fill="x", padx=18, pady=(16, 4))
        self._label(head, i18n.t("crash.title"), font=FONT_BOLD, bg=PANEL).pack(side="left")
        self._label(head, f" {target} · {i18n.t('crash.sub')}", font=FONT_SM, fg=MUTED,
                    bg=PANEL).pack(side="left")

        source_var = tk.StringVar(value="")
        self._label(dialog, "", textvariable=source_var, font=FONT_SM, fg=MUTED,
                    bg=PANEL, wraplength=700, justify="left").pack(
            anchor="w", padx=18, pady=(0, 6))

        body_holder = tk.Frame(dialog, bg=BG)
        body_holder.pack(fill="both", expand=True, padx=18, pady=(0, 8))

        preview_wrap = tk.Frame(dialog, bg=PANEL)
        preview_wrap.pack(fill="both", expand=True, padx=18, pady=(0, 8))
        self._label(preview_wrap, i18n.t("crash.preview"), font=FONT_SM, fg=MUTED,
                    bg=PANEL).pack(anchor="w")
        preview_box = tk.Text(preview_wrap, bg=PANEL_SOFT, fg=MUTED, font=("Consolas", 9),
                              bd=0, highlightthickness=0, wrap="none", height=9,
                              insertbackground=TEXT)
        preview_scroll = ttk.Scrollbar(preview_wrap, orient="vertical", style="ML.Vertical.TScrollbar", command=preview_box.yview)
        preview_scroll.pack(side="right", fill="y", pady=(2, 0))
        preview_box.pack(side="left", fill="both", expand=True, pady=(2, 0))
        preview_box.configure(yscrollcommand=preview_scroll.set)
        preview_box.tag_configure("err", foreground=ACCENT)
        preview_box.configure(state="disabled")

        def fill_preview(text: str, head: bool = True) -> None:
            preview_box.configure(state="normal")
            preview_box.delete("1.0", "end")
            lines = [line for line in (text or "").splitlines() if line.strip()]
            # 崩溃报告从开头看（Description / 异常 / 堆栈都在前面）；日志看末尾
            body = "\n".join(lines[:200] if head else lines[-160:])
            preview_box.insert("1.0", body or i18n.t("crash.no_report"))
            for index, line in enumerate(body.splitlines(), start=1):
                if any(word in line for word in ("Exception", "Error", "Caused by")):
                    preview_box.tag_add("err", f"{index}.0", f"{index}.end")
            preview_box.configure(state="disabled")
            preview_box.yview_moveto(0.0)

        state: dict = {"result": None}

        def clear_body() -> None:
            for child in body_holder.winfo_children():
                child.destroy()

        def info_card(parent, rows) -> None:
            card = self._card(parent)
            card.pack(fill="x", pady=(0, 8))
            pad = tk.Frame(card, bg=PANEL)
            pad.pack(fill="x", padx=14, pady=10)
            pad.grid_columnconfigure(1, weight=1)
            for index, (name, value) in enumerate(rows):
                if not value:
                    continue
                self._label(pad, name, font=FONT_SM, fg=MUTED, bg=PANEL).grid(
                    row=index, column=0, sticky="nw")
                self._label(pad, value, font=FONT_SM, bg=PANEL, wraplength=610,
                            justify="left").grid(row=index, column=1, sticky="w",
                                                 padx=(12, 0))

        def render(result: dict) -> None:
            clear_body()
            if result.get("source") == "crash":
                source_var.set(i18n.t("crash.source_crash",
                                      name=os.path.basename(result.get("path") or "")))
            elif result.get("source") == "log":
                source_var.set(i18n.t("crash.source_log"))
            else:
                source_var.set(i18n.t("crash.source_none"))
            if not result.get("source"):
                info_card(body_holder, [(i18n.t("crash.verdict"),
                                         i18n.t("crash.no_report"))])
                return
            info_card(body_holder, [
                (i18n.t("crash.mc"), result.get("mc_version", "")),
                (i18n.t("crash.java"), result.get("java_version", "")),
                (i18n.t("crash.desc"), result.get("description", "")),
                (i18n.t("crash.first_error"), result.get("first_error", "")),
                (i18n.t("crash.mods"), result.get("suspected", "")),
            ])
            findings = result.get("findings") or []
            verdict_card = self._card(body_holder)
            verdict_card.pack(fill="x", pady=(0, 8))
            pad = tk.Frame(verdict_card, bg=PANEL)
            pad.pack(fill="x", padx=14, pady=10)
            if findings:
                first = findings[0]["rule"]
                self._label(pad, i18n.t("crash.verdict"), font=FONT_SM, fg=MUTED,
                            bg=PANEL).pack(anchor="w")
                self._label(pad, i18n.t("crash.rule." + first),
                            font=("Microsoft YaHei UI", 12, "bold"), fg=ACCENT,
                            bg=PANEL).pack(anchor="w", pady=(2, 6))
                self._label(pad, i18n.t("crash.advice"), font=FONT_SM, fg=MUTED,
                            bg=PANEL).pack(anchor="w")
                for item in findings[:4]:
                    self._label(pad, "· " + i18n.t("crash.rule.%s.hint" % item["rule"]),
                                font=FONT_SM, bg=PANEL, wraplength=690,
                                justify="left").pack(anchor="w", pady=(2, 0))
            else:
                self._label(pad, i18n.t("crash.verdict"), font=FONT_SM, fg=MUTED,
                            bg=PANEL).pack(anchor="w")
                self._label(pad, i18n.t("crash.unknown"), font=FONT_SM, bg=PANEL,
                            wraplength=690, justify="left").pack(anchor="w", pady=(2, 0))
            # 依据：原文那几行
            if findings:
                ev_card = self._card(body_holder)
                ev_card.pack(fill="x", pady=(0, 8))
                pad = tk.Frame(ev_card, bg=PANEL)
                pad.pack(fill="x", padx=14, pady=10)
                self._label(pad, i18n.t("crash.evidence"), font=FONT_SM, fg=MUTED,
                            bg=PANEL).pack(anchor="w")
                for item in findings[:4]:
                    self._label(pad, "· " + item["evidence"], font=("Consolas", 8),
                                fg=MUTED, bg=PANEL, wraplength=700,
                                justify="left").pack(anchor="w", pady=(2, 0))

        def reload() -> None:
            source_var.set("…")
            clear_body()

            def worker() -> None:
                result = crash.diagnose(game_dir)
                text = crash.read_report(result.get("path") or "")
                self.post(finish, result, text)

            def finish(result: dict, text: str) -> None:
                state["result"] = result
                render(result)
                fill_preview(text, head=result.get("source") != "log")

            threading.Thread(target=worker, daemon=True).start()

        def copy_result() -> None:
            result = state.get("result") or {}
            rows = []
            findings = result.get("findings") or []
            if findings:
                rows.append(i18n.t("crash.rule." + findings[0]["rule"]))
                for item in findings[:4]:
                    rows.append("· " + i18n.t("crash.rule.%s.hint" % item["rule"]))
            else:
                rows.append(i18n.t("crash.unknown"))
            rows.append("")
            rows.append("%s: %s" % (i18n.t("crash.desc"), result.get("description", "")))
            rows.append("%s: %s" % (i18n.t("crash.mc"), result.get("mc_version", "")))
            rows.append("%s: %s" % (i18n.t("crash.java"), result.get("java_version", "")))
            if result.get("suspected"):
                rows.append("%s: %s" % (i18n.t("crash.mods"), result.get("suspected")))
            self.clipboard_clear()
            self.clipboard_append("\n".join(rows))
            self.set_status(i18n.t("crash.copied"))

        buttons = tk.Frame(dialog, bg=PANEL)
        buttons.pack(fill="x", padx=18, pady=(0, 14))
        self._button(buttons, i18n.t("crash.close"), dialog.destroy,
                     kind="ghost").pack(side="right")
        self._button(buttons, i18n.t("crash.again"), reload,
                     kind="ghost").pack(side="right", padx=(0, 8))
        self._button(buttons, i18n.t("crash.copy"), copy_result,
                     kind="ghost").pack(side="right", padx=(0, 8))
        self._button(buttons, i18n.t("crash.open_logs"),
                     lambda: self.open_subfolder("logs"),
                     kind="ghost").pack(side="left")
        def open_report() -> None:
            path = (state.get("result") or {}).get("path") or ""
            if not path or not os.path.isfile(path):
                messagebox.showinfo(i18n.t("crash.title"), i18n.t("crash.no_report"))
                return
            try:
                os.startfile(path)  # noqa: S606 - Windows 打开文本文件
            except OSError as error:
                messagebox.showwarning(i18n.t("crash.title"), f"{path}\n\n{error}")

        report_button = self._button(buttons, i18n.t("crash.open_report"),
                                     open_report, kind="ghost")
        report_button.pack(side="left", padx=(8, 0))
        reload()

    def open_saves_dialog(self) -> None:
        version_id = self.selected_version() or "未选择版本"
        inst = self.selected_instance()
        game_dir = self.active_game_dir()
        if not inst and self.selected_version():
            game_dir = self.prepare_version_dir(self.selected_version())

        dialog = self._make_dialog("世界管理", 940, 640)
        head = tk.Frame(dialog, bg=PANEL)
        head.pack(fill="x", padx=18, pady=(16, 6))
        titles = tk.Frame(head, bg=PANEL)
        titles.pack(side="left", anchor="w")
        self._label(titles, "世界管理", font=FONT_BOLD, bg=PANEL).pack(anchor="w")
        self._label(titles, f"{version_id} · 备份会把整个存档打包成 zip 放进 saves\\backups，"
                            "复制 / 重命名直接动文件夹",
                    font=FONT_SM, fg=MUTED, bg=PANEL).pack(anchor="w", pady=(4, 0))
        counter = self._label(head, "", font=FONT_SM, fg=MUTED, bg=PANEL)
        counter.pack(side="right")

        bar = tk.Frame(dialog, bg=PANEL)
        bar.pack(fill="x", padx=18, pady=(0, 8))
        self._button(bar, "打开 saves 文件夹", lambda: open_folder(), kind="ghost").pack(
            side="right")
        self._button(bar, "备份选中的世界", lambda: backup(), kind="primary").pack(
            side="right", padx=8)
        self._button(bar, "备份与恢复", self.open_backup_dialog, kind="ghost").pack(
            side="right", padx=(0, 8))
        self._label(bar, "筛选", font=FONT_SM, fg=MUTED, bg=PANEL).pack(side="left", padx=(0, 6))
        filter_var = tk.StringVar()
        tk.Entry(bar, textvariable=filter_var, font=FONT, bg=PANEL_SOFT, fg=TEXT,
                 insertbackground=TEXT, relief="flat", bd=0, highlightthickness=1,
                 highlightbackground=LINE, highlightcolor=ACCENT).pack(
            side="left", fill="x", expand=True, ipady=7)

        body = tk.Frame(dialog, bg=PANEL)
        body.pack(fill="both", expand=True, padx=18)
        info = tk.Frame(body, bg=PANEL_SOFT, width=272)
        info.pack(side="right", fill="y", padx=(10, 0))
        info.pack_propagate(False)

        table_wrap = tk.Frame(body, bg=PANEL)
        table_wrap.pack(side="left", fill="both", expand=True)
        tree = ttk.Treeview(table_wrap, columns=("name", "folder", "played", "size"),
                            show="tree headings", style="ML.Treeview",
                            selectmode="browse")
        tree.heading("#0", text="")
        tree.column("#0", width=52, minwidth=52, stretch=False, anchor="center")
        for column, title, col_width, stretch, anchor in (
                ("name", "世界", 200, True, "w"), ("folder", "文件夹", 150, False, "w"),
                ("played", "最后游玩", 120, False, "w"), ("size", "大小", 84, False, "e")):
            tree.heading(column, text=title)
            tree.column(column, width=col_width, anchor=anchor, stretch=stretch)
        tree.pack(side="left", fill="both", expand=True)
        scroll = ttk.Scrollbar(table_wrap, orient="vertical", style="ML.Vertical.TScrollbar", command=tree.yview)
        scroll.pack(side="right", fill="y")
        tree.configure(yscrollcommand=scroll.set)

        icon_label = tk.Label(info, bg=PANEL_SOFT)
        icon_label.pack(pady=(16, 6))
        name_label = self._label(info, "选一个世界", font=FONT_BOLD, bg=PANEL_SOFT,
                                 wraplength=236, justify="left")
        name_label.pack(anchor="w", padx=16)
        meta_label = self._label(info, "", font=FONT_SM, fg=MUTED, bg=PANEL_SOFT,
                                 wraplength=236, justify="left")
        meta_label.pack(anchor="w", padx=16, pady=(8, 0))
        path_label = self._label(info, "", font=FONT_SM, fg=MUTED, bg=PANEL_SOFT,
                                 wraplength=236, justify="left")
        path_label.pack(anchor="w", padx=16, pady=(8, 0))

        actions = tk.Frame(info, bg=PANEL_SOFT)
        actions.pack(side="bottom", fill="x", padx=12, pady=(8, 14))
        self._button(actions, "备份这个存档", lambda: backup(), kind="primary").pack(fill="x")
        row2 = tk.Frame(actions, bg=PANEL_SOFT)
        row2.pack(fill="x", pady=(6, 0))
        self._button(row2, "复制", lambda: duplicate(), kind="ghost").pack(
            side="left", expand=True, fill="x")
        self._button(row2, "重命名", lambda: rename(), kind="ghost").pack(
            side="left", expand=True, fill="x", padx=(6, 0))
        self._button(actions, "打开世界文件夹", lambda: reveal(), kind="ghost").pack(
            fill="x", pady=(6, 0))
        self._button(actions, "删除这个存档", lambda: delete_world(), kind="danger").pack(
            fill="x", pady=(6, 0))

        entries: dict[str, dict] = {}
        photos: dict[str, tk.PhotoImage] = {}
        cache = {"items": []}

        def selected() -> dict | None:
            picked = tree.selection()
            return entries.get(picked[0]) if picked else None

        def icon_for(item: dict, target: int = 32) -> tk.PhotoImage | None:
            path = item.get("icon") or ""
            if not path:
                return None
            key = f"{path}@{target}"
            if key in photos:
                return photos[key]
            try:
                photo = tk.PhotoImage(file=path)
            except tk.TclError:
                return None
            if photo.width() > target or photo.height() > target:
                scale = max(photo.width(), photo.height())
                factor = max(1, (scale + target - 1) // target)
                photo = photo.subsample(factor)
            photos[key] = photo
            return photo

        def show_info(_event=None) -> None:
            item = selected()
            if item is None:
                icon_label.configure(image="")
                name_label.configure(text="选一个世界")
                meta_label.configure(text="")
                path_label.configure(text="")
                return
            photo = icon_for(item, 96)
            if photo is not None:
                icon_label.configure(image=photo)
            else:
                blank = photos.get("blank")
                if blank is None:
                    blank = tk.PhotoImage(width=96, height=96)
                    blank.put(PANEL, to=(0, 0, 96, 96))
                    photos["blank"] = blank
                icon_label.configure(image=blank)
            name_label.configure(text=item["name"])
            meta_label.configure(text=f"{self._human_size(item['size'])} · "
                                      f"最后游玩 {self._fmt_time(item['played'])}")
            path_label.configure(text=f"saves\\{item['folder']}")

        def reload_worlds(focus: str = "") -> None:
            keep = selected()
            keep_folder = keep["folder"] if keep else focus
            tree.delete(*tree.get_children())
            entries.clear()
            worlds.ensure_dir(game_dir)
            cache["items"] = worlds.scan(game_dir)
            needle = filter_var.get().strip().lower()
            shown = 0
            for item in cache["items"]:
                if needle and needle not in f"{item['name']} {item['folder']}".lower():
                    continue
                photo = icon_for(item) or ""
                iid = tree.insert("", "end", image=photo, values=(
                    item["name"], item["folder"], self._fmt_time(item["played"]),
                    self._human_size(item["size"])))
                entries[iid] = item
                shown += 1
            text = f"共 {len(cache['items'])} 个世界"
            if needle:
                text += f" · 筛出 {shown}"
            if not cache["items"]:
                text = "saves 里还没有存档"
            counter.configure(text=text)
            children = tree.get_children()
            if children:
                target = next((iid for iid in children
                               if keep_folder and entries[iid]["folder"] == keep_folder),
                              children[0])
                tree.selection_set(target)
                tree.focus(target)
                tree.see(target)
            show_info()

        def backup() -> None:
            item = selected()
            if item is None:
                return
            try:
                target = worlds.backup(item)
            except (OSError, ValueError) as error:
                messagebox.showerror("备份失败", str(error), parent=dialog)
                return
            self.log(f"存档备份：{os.path.basename(target)}", "ok")
            flash(f"已备份到 saves\\backups\\{os.path.basename(target)}")

        def duplicate() -> None:
            item = selected()
            if item is None:
                return
            try:
                target = worlds.duplicate(item)
            except (OSError, ValueError) as error:
                messagebox.showerror("复制失败", str(error), parent=dialog)
                return
            self.log(f"存档复制：{os.path.basename(target)}", "muted")
            reload_worlds(os.path.basename(target))

        def rename() -> None:
            item = selected()
            if item is None:
                return
            window = tk.Toplevel(dialog)
            window.title("重命名世界")
            window.configure(bg=PANEL)
            window.transient(dialog)
            window.resizable(False, False)
            self._label(window, "新的文件夹名（游戏里显示的还是 level.dat 里的名字）",
                        font=FONT_SM, fg=MUTED, bg=PANEL).pack(anchor="w", padx=16, pady=(14, 6))
            value = tk.StringVar(value=item["folder"])
            entry = tk.Entry(window, textvariable=value, font=FONT, bg=PANEL_SOFT, fg=TEXT,
                             insertbackground=TEXT, relief="flat", bd=0, highlightthickness=1,
                             highlightbackground=LINE, highlightcolor=ACCENT, width=38)
            entry.pack(fill="x", padx=16, ipady=6)
            entry.focus_set()
            entry.select_range(0, "end")

            def commit(_event=None) -> None:
                try:
                    target = worlds.rename(item, value.get())
                except (OSError, ValueError) as error:
                    messagebox.showerror("重命名失败", str(error), parent=window)
                    return
                window.destroy()
                self.log(f"存档重命名：{os.path.basename(target)}", "muted")
                reload_worlds(os.path.basename(target))

            buttons = tk.Frame(window, bg=PANEL)
            buttons.pack(fill="x", padx=16, pady=14)
            self._button(buttons, "确定", commit, kind="primary").pack(side="right")
            self._button(buttons, "取消", window.destroy, kind="ghost").pack(
                side="right", padx=8)
            window.bind("<Return>", commit)
            window.bind("<Escape>", lambda _e: window.destroy())

        def delete_world() -> None:
            item = selected()
            if item is None:
                return
            if not messagebox.askyesno(
                    "删除存档", f"确认删除世界「{item['name']}」？\n\n整个文件夹 "
                    f"saves\\{item['folder']} 会被删掉，建议先备份。",
                    icon="warning", default="no", parent=dialog):
                return
            try:
                worlds.remove(item)
            except OSError as error:
                messagebox.showerror("删除失败", str(error), parent=dialog)
                return
            self.log(f"存档删除：{item['folder']}", "warn")
            reload_worlds()

        def reveal() -> None:
            item = selected()
            if item is None:
                return
            try:
                subprocess.Popen(["explorer.exe", item["path"]])
            except OSError as error:
                messagebox.showerror("打不开", str(error), parent=dialog)

        def open_folder() -> None:
            folder = worlds.ensure_dir(game_dir)
            try:
                os.startfile(folder)  # noqa: S606
            except OSError as error:
                messagebox.showerror("打不开", str(error), parent=dialog)

        menu = tk.Menu(dialog, tearoff=0, bg=PANEL_SOFT, fg=TEXT, bd=0,
                       activebackground=ACCENT, activeforeground=ACCENT_FG)
        menu.add_command(label="备份这个存档", command=lambda: backup())
        menu.add_command(label="复制一份", command=lambda: duplicate())
        menu.add_command(label="重命名文件夹", command=lambda: rename())
        menu.add_separator()
        menu.add_command(label="打开世界文件夹", command=lambda: reveal())
        menu.add_command(label="删除这个存档", command=lambda: delete_world())

        def popup(event) -> None:
            row = tree.identify_row(event.y)
            if row:
                tree.selection_set(row)
                tree.focus(row)
                show_info()
            try:
                menu.tk_popup(event.x_root, event.y_root)
            finally:
                menu.grab_release()

        tree.bind("<<TreeviewSelect>>", show_info)
        tree.bind("<Button-3>", popup)
        tree.bind("<Double-1>", lambda _e: reveal())
        filter_var.trace_add("write", lambda *_args: reload_worlds())

        footer = tk.Frame(dialog, bg=PANEL)
        footer.pack(fill="x", padx=18, pady=(8, 14))
        hint_default = ("提示：备份是整包 zip，放在 saves\\backups；换整合包前先备份一次，"
                        "出问题把它解压回 saves 就能继续玩。")
        hint_label = self._label(footer, hint_default, font=FONT_SM, fg=MUTED, bg=PANEL,
                                 wraplength=680, justify="left")
        hint_label.pack(side="left")
        self._button(footer, "关闭", dialog.destroy, kind="ghost").pack(side="right")

        flash_after: list[str] = []

        def flash(text: str) -> None:
            for after_id in list(flash_after):
                try:
                    dialog.after_cancel(after_id)
                except tk.TclError:
                    pass
            flash_after.clear()
            hint_label.configure(text=text, fg=ACCENT)

            def restore() -> None:
                flash_after.clear()
                try:
                    hint_label.configure(text=hint_default, fg=MUTED)
                except tk.TclError:
                    pass

            flash_after.append(dialog.after(4000, restore))

        reload_worlds()

    @staticmethod
    def _fmt_time(stamp: float) -> str:
        if not stamp:
            return "—"
        try:
            return time.strftime("%Y-%m-%d %H:%M", time.localtime(stamp))
        except (OverflowError, OSError, ValueError):
            return "—"

    # -------------------------------------------------------------- 模组搜索
    def _loader_of(self, version_id: str) -> tuple[str, str]:
        """指定版本的 (游戏版本, 加载器)；原版返回空串加载器。"""
        if not version_id:
            return "", ""
        meta = self.version_meta.get(version_id) or {}
        inst = meta.get("instance")
        if inst:
            loader = "" if (inst.get("loader") or "vanilla") in ("", "vanilla") \
                else (inst.get("loader") or "")
            return inst.get("mc_version") or "", loader
        kind = meta.get("kind", "")
        loader = {"Fabric": "fabric", "Forge": "forge", "NeoForge": "neoforge"}.get(kind, "")
        mc_version = (meta.get("inherits") or meta.get("client_version")
                      or (version_id if kind == "原版" else ""))
        return mc_version, loader

    def _current_loader(self) -> tuple[str, str]:
        """返回 (游戏版本, 加载器名)；原版版本加载器为空串。"""
        return self._loader_of(self.selected_version() or "")


    def open_loader_dialog(self, version_id: str | None = None) -> None:
        """版本右键 / 版本设置页「装加载器」：给这个版本的游戏版本新建一个带加载器的版本。"""
        version_id = version_id or self.selected_version() or ""
        title = i18n.t("loader.title")
        if not version_id:
            messagebox.showinfo(title, i18n.t("loader.no_version"))
            return
        if self.busy:
            messagebox.showinfo(title, i18n.t("loader.busy"))
            return
        mc_version, current = self._loader_of(version_id)
        if not mc_version:
            messagebox.showinfo(title, i18n.t("loader.no_mc"))
            return
        meta = self.version_meta.get(version_id, {})
        display = (meta.get("instance") or {}).get("name") or version_id

        dialog = tk.Toplevel(self)
        dialog.title(title)
        dialog.configure(bg=PANEL)
        width, height = 580, 420
        dialog.geometry(f"{width}x{height}")
        dialog.resizable(False, False)
        dialog.transient(self)
        dialog.grab_set()
        dialog.update_idletasks()
        x = self.winfo_rootx() + (self.winfo_width() - width) // 2
        y = self.winfo_rooty() + (self.winfo_height() - height) // 2
        dialog.geometry(f"+{max(0, x)}+{max(0, y)}")

        self._label(dialog, display, font=FONT_BOLD, bg=PANEL).pack(
            anchor="w", padx=20, pady=(18, 2))
        self._label(dialog, i18n.t("loader.hint", mc=mc_version), font=FONT_SM, fg=MUTED,
                    bg=PANEL, wraplength=520, justify="left").pack(anchor="w", padx=20)

        hints = []
        if meta.get("pcl"):
            hints.append(("loader.pcl_hint", WARN))
        if current:
            hints.append(("loader.current", WARN))
        for key, color in hints:
            self._label(dialog, i18n.t(key, loader=current), font=FONT_SM, fg=color, bg=PANEL,
                        wraplength=520, justify="left").pack(anchor="w", padx=20, pady=(4, 0))

        tk.Frame(dialog, bg=LINE, height=1).pack(fill="x", padx=20, pady=14)

        kind_row = tk.Frame(dialog, bg=PANEL)
        kind_row.pack(fill="x", padx=20)
        kind_var = tk.StringVar(value="fabric")
        kind_buttons: dict[str, tk.Button] = {}

        def choose_kind(value: str) -> None:
            kind_var.set(value)
            for key, button in kind_buttons.items():
                active = key == value
                button.configure(bg=ACCENT if active else PANEL_SOFT,
                                 fg="#08130c" if active else TEXT,
                                 activebackground=ACCENT_DARK if active else "#2b313c")

        for value, text in (("fabric", "Fabric"), ("forge", "Forge"),
                            ("neoforge", "NeoForge"), ("quilt", "Quilt")):
            button = self._button(kind_row, text, lambda v=value: choose_kind(v),
                                  padx=15, pady=7)
            kind_buttons[value] = button
            button.pack(side="left", padx=(0, 8))
        # 已经是某个加载器时，默认选另一个，避免一上手就重复
        choose_kind("forge" if current == "fabric" else "fabric")

        ver_row = tk.Frame(dialog, bg=PANEL)
        ver_row.pack(fill="x", padx=20, pady=(14, 0))
        self._label(ver_row, i18n.t("loader.version"), font=FONT_SM, fg=MUTED,
                    bg=PANEL).pack(side="left")
        ver_var = tk.StringVar()
        ver_combo = ttk.Combobox(ver_row, textvariable=ver_var, values=[],
                                 state="normal", style="ML.TCombobox", font=FONT_SM, width=20)
        ver_combo.pack(side="left", padx=(10, 8))
        fetch_button = self._button(ver_row, i18n.t("loader.fetch"),
                                    lambda: fetch_versions(), kind="ghost")
        fetch_button.pack(side="left")
        self._label(dialog, i18n.t("loader.version_hint"), font=FONT_SM, fg=MUTED,
                    bg=PANEL).pack(anchor="w", padx=20, pady=(4, 0))

        status_var = tk.StringVar(value="")
        self._label(dialog, "", textvariable=status_var, font=FONT_SM, fg=MUTED,
                    bg=PANEL, wraplength=520, justify="left").pack(
            anchor="w", padx=20, pady=(10, 0))

        def fetch_versions() -> None:
            if not dialog.winfo_exists():
                return
            kind = kind_var.get()
            status_var.set(i18n.t("loader.fetching"))
            fetch_button.configure(state="disabled")

            def alived() -> bool:
                try:
                    return bool(dialog.winfo_exists())
                except tk.TclError:
                    return False

            def worker():
                try:
                    installer = self.make_installer()
                    if kind == "fabric":
                        rows = [((item.get("loader") or {}).get("version") or "")
                                for item in fabric.loader_versions(installer, mc_version)]
                    elif kind == "quilt":
                        rows = [((item.get("loader") or {}).get("version") or "")
                                for item in quilt.loader_versions(installer, mc_version)]
                    elif kind == "neoforge":
                        rows = list(forge.neoforge_versions(installer, mc_version))
                    else:
                        rows = list(forge.list_versions(installer, mc_version))
                    rows = [one for one in rows if one]
                    if not alived():
                        return
                    self.post(ver_combo.configure, values=rows)
                    if rows and not ver_var.get().strip():
                        self.post(ver_var.set, rows[0])
                    self.post(status_var.set, i18n.t("loader.fetched", n=len(rows)))
                except Exception as error:  # noqa: BLE001
                    if alived():
                        self.post(status_var.set, str(error)[:160])
                finally:
                    if alived():
                        self.post(fetch_button.configure, state="normal")

            threading.Thread(target=worker, daemon=True).start()

        def start() -> None:
            kind = kind_var.get()
            loader_text = (ver_var.get() or "").strip() or None
            dialog.destroy()
            self.log(i18n.t("loader.started", mc=mc_version, kind=kind,
                            ver=loader_text or "latest"), "warn")
            self.run_install(mc_version, kind, loader_text)

        buttons = tk.Frame(dialog, bg=PANEL)
        buttons.pack(fill="x", padx=20, pady=16)
        self._button(buttons, i18n.t("loader.start"), start, kind="primary").pack(side="right")
        self._button(buttons, i18n.t("loader.cancel"), dialog.destroy,
                     kind="ghost").pack(side="right", padx=(0, 10))

    def open_pack_search_dialog(self) -> None:
        """左侧「整合包」按钮：直接打开搜索窗口并停在「整合包」类型。"""
        self.open_mod_search_dialog(initial_type="modpack")

    def open_resourcepack_search_dialog(self) -> None:
        """下载页「资源包」：打开搜索窗并停在资源包类型。"""
        self.open_mod_search_dialog(initial_type="resourcepack")

    def open_shader_search_dialog(self) -> None:
        """下载页「光影」：打开搜索窗并停在光影类型。"""
        self.open_mod_search_dialog(initial_type="shader")

    def open_mod_search_dialog(self, on_installed=None, parent=None, initial_type: str = "mod",
                               embed_into=None):
        """搜索安装界面。embed_into 传一个 Frame 就直接长在里面（下载页右侧），
        不传就还是原来的独立窗口。"""
        labels = localized_search_labels()
        type_titles = labels["titles"]
        search_types = labels["types"]
        sort_labels = labels["sort"]
        category_labels = labels["category"]
        resource_categories = labels["resource"]
        shader_categories = labels["shader"]
        # 未选中条目时详情卡的占位标题要随搜索类型变化，不能一律写「选中一个模组」
        pick_text_by_type = {
            "mod": i18n.t("sr.pick_mod"),
            "modpack": i18n.t("sr.pick_pack"),
            "resourcepack": i18n.t("sr.pick_resourcepack"),
            "shader": i18n.t("sr.pick_shader"),
        }

        embedded = embed_into is not None
        if embedded:
            dialog = tk.Frame(embed_into, bg=PANEL)
            dialog.pack(fill="both", expand=True)
        else:
            width, height = 1080, 720
            dialog = tk.Toplevel(self)
            dialog.title(type_titles.get(initial_type, "模组"))
            dialog.configure(bg=PANEL)
            dialog.geometry(f"{width}x{height}")
            owner = parent or self
            dialog.transient(owner)
            dialog.update_idletasks()
            x = owner.winfo_rootx() + (owner.winfo_width() - width) // 2
            y = owner.winfo_rooty() + (owner.winfo_height() - height) // 2
            dialog.geometry(f"{width}x{height}+{max(0, x)}+{max(0, y)}")

        mc_default, loader_default = self._current_loader()
        vanilla = not loader_default and initial_type == "mod"
        loader_default = loader_default or "fabric"

        if not embedded:
            head = tk.Frame(dialog, bg=PANEL)
            head.pack(fill="x", padx=18, pady=(16, 8))
            self._label(head, type_titles.get(initial_type, "模组"),
                        font=FONT_BOLD, bg=PANEL).pack(anchor="w")
            self._label(head, "Modrinth 官方源 · 免费、不用登录 · 双击条目或按回车直接安装；"
                              "整合包装成一个独立实例（自己的 mods / 配置 / 存档）；"
                              "资源包、光影直接放进当前版本的 resourcepacks / shaderpacks",
                        font=FONT_SM, fg=MUTED, bg=PANEL, wraplength=1020,
                        justify="left", anchor="w").pack(anchor="w", pady=(4, 0))

        bar = tk.Frame(dialog, bg=PANEL)
        bar.pack(fill="x", padx=(12 if embedded else 18), pady=(6 if embedded else 0, 4))
        self._label(bar, i18n.t("sr.game_version"), font=FONT_SM, fg=MUTED,
                    bg=PANEL).pack(side="right", padx=(12, 4))
        mc_var = tk.StringVar(value=mc_default)
        tk.Entry(bar, textvariable=mc_var, width=9, font=FONT_SM, bg=PANEL_SOFT, fg=TEXT,
                 insertbackground=TEXT, relief="flat", bd=0, highlightthickness=1,
                 highlightbackground=LINE, highlightcolor=ACCENT).pack(side="right", ipady=5)
        loader_var = tk.StringVar(value=loader_default)
        loader_combo = ttk.Combobox(bar, textvariable=loader_var, values=list(modsearch.LOADERS),
                                    state="readonly", style="ML.TCombobox", font=FONT_SM,
                                    width=9)
        loader_combo.pack(side="right", padx=(0, 8))
        self._label(bar, i18n.t("sr.loader"), font=FONT_SM, fg=MUTED,
                    bg=PANEL).pack(side="right", padx=(0, 4))
        search_button = self._button(bar, i18n.t("sr.search"), lambda: do_search(0),
                                     kind="primary")
        search_button.pack(side="right", padx=(8, 12))
        query_var = tk.StringVar()
        entry = tk.Entry(bar, textvariable=query_var, font=FONT, bg=PANEL_SOFT, fg=TEXT,
                         insertbackground=TEXT, relief="flat", bd=0, highlightthickness=1,
                         highlightbackground=LINE, highlightcolor=ACCENT)
        entry.pack(side="left", fill="x", expand=True, ipady=7)
        entry.focus_set()

        filters = tk.Frame(dialog, bg=PANEL)
        filters.pack(fill="x", padx=(12 if embedded else 18), pady=(0, 4))
        self._label(filters, i18n.t("sr.type"), font=FONT_SM, fg=MUTED,
                    bg=PANEL).pack(side="left", padx=(0, 4))
        type_var = tk.StringVar(value=type_titles.get(initial_type, "模组"))
        type_combo = ttk.Combobox(filters, textvariable=type_var,
                                  values=list(search_types.keys()),
                                  state="readonly", style="ML.TCombobox", font=FONT_SM,
                                  width=max(8, min(16, max(len(k) for k in search_types))))
        type_combo.pack(side="left")
        self._label(filters, i18n.t("sr.sort"), font=FONT_SM, fg=MUTED,
                    bg=PANEL).pack(side="left", padx=(10, 4))
        sort_var = tk.StringVar(value=list(sort_labels)[1])
        ttk.Combobox(filters, textvariable=sort_var, values=list(sort_labels.keys()),
                     state="readonly", style="ML.TCombobox", font=FONT_SM,
                     width=max(10, min(16, max(len(k) for k in sort_labels)))).pack(side="left")
        self._label(filters, i18n.t("sr.category"), font=FONT_SM, fg=MUTED,
                    bg=PANEL).pack(side="left", padx=(10, 4))
        category_var = tk.StringVar(value=list(category_labels)[0])
        category_combo = ttk.Combobox(filters, textvariable=category_var,
                                      values=list(category_labels.keys()), state="readonly",
                                      style="ML.TCombobox", font=FONT_SM,
                                      width=max(10, min(16, max(len(k) for k in category_labels))))
        category_combo.pack(side="left")
        lang_button = self._button(filters, i18n.t("sr.lang_to_en"), lambda: toggle_language(),
                                   kind="ghost")
        lang_button.pack(side="right")

        hint_label = self._label(dialog, "", font=FONT_SM, fg=WARN, bg=PANEL,
                                 wraplength=680 if embedded else 1020, justify="left")
        hint_label.pack(anchor="w", padx=18, pady=(1, 0))

        body = tk.Frame(dialog, bg=PANEL)
        body.pack(fill="both", expand=True, padx=(12 if embedded else 18), pady=(6, 4))
        info = tk.Frame(body, bg=PANEL_SOFT, width=280 if embedded else 340)
        info.pack(side="right", fill="y", padx=(10, 0))
        info.pack_propagate(False)
        # 详情卡内部改用 grid 分行后，宽度传播由 grid 接管；必须一并关掉，
        # 否则简介 Text 的默认请求宽度会把 280 宽的卡片撑到六百多像素
        info.grid_propagate(False)

        table_wrap = tk.Frame(body, bg=PANEL)
        table_wrap.pack(side="left", fill="both", expand=True)
        columns = ("title", "desc", "downloads", "updated")
        tree = ttk.Treeview(table_wrap, columns=columns, show="tree headings",
                            style="ML.Treeview", selectmode="browse")
        tree.heading("#0", text=i18n.t("sr.col_icon"))
        tree.column("#0", width=56, minwidth=56, stretch=False, anchor="center")
        col_title = i18n.t("sr.col_title")
        col_desc = i18n.t("sr.col_desc")
        custom_width = ((("title", col_title, 200, False), ("desc", col_desc, 300, True))
                        if embedded else
                        (("title", col_title, 210, False), ("desc", col_desc, 230, True),
                         ("downloads", i18n.t("sr.col_downloads"), 80, False),
                         ("updated", i18n.t("sr.col_updated"), 80, False)))
        for column, title, col_width, stretch in custom_width:
            tree.heading(column, text=title)
            tree.column(column, width=col_width, anchor="w", stretch=stretch)
        if embedded:
            # 面板窄，下载量 / 更新时间这两列放不下，直接不显示（详情栏里还有）
            tree.configure(displaycolumns=("title", "desc"))
        tree.pack(side="left", fill="both", expand=True)
        scroll = ttk.Scrollbar(table_wrap, orient="vertical", style="ML.Vertical.TScrollbar", command=tree.yview)
        scroll.pack(side="right", fill="y")
        tree.configure(yscrollcommand=scroll.set)

        if embedded:
            def fit_columns(_event=None) -> None:
                """内嵌面板的宽度跟着窗口变，列宽按实际宽度分，
                否则「简介」按写死宽度算的省略号会被裁掉一半。"""
                # 减去 #0「详情」列（放图标）和右侧滚动条，剩下的才是两列真正能用的宽度
                total = tree.winfo_width() - 72
                if total < 160:
                    return
                title_width = max(110, int(total * 0.45))
                tree.column("title", width=title_width, minwidth=90)
                tree.column("desc", width=max(80, total - title_width - 12), minwidth=80)

            tree.bind("<Configure>", fit_columns)

        # 详情卡标题/元信息最多占固定行数：超长项目名（极端长标题 / 中英双语）
        # 不能把顶部撑高、把简介和底部按钮挤出卡片。
        # 用一个不映射的测量 Label 让 Tk 自己算 wraplength 折行高度（手写折行规则会和
        # Tk 的词换行/CJK 断行不一致，导致截断后仍超行），再二分截断加省略号。
        title_wrap = 150 if embedded else 190
        title_probe = tk.Label(dialog, font=FONT_BOLD, wraplength=title_wrap, justify="left")
        meta_probe = tk.Label(dialog, font=FONT_SM, wraplength=title_wrap, justify="left")
        title_ls = tkfont.Font(root=dialog, font=FONT_BOLD).metrics("linespace")
        meta_ls = tkfont.Font(root=dialog, font=FONT_SM).metrics("linespace")

        def _visual_lines(text: str, probe: tk.Label, linespace: int) -> int:
            probe.configure(text=text)
            dialog.update_idletasks()
            return max(1, int(round(probe.winfo_reqheight() / max(1, linespace))))

        def _cap(text: str, probe: tk.Label, linespace: int, max_lines: int) -> str:
            text = str(text or "")
            if not text or _visual_lines(text, probe, linespace) <= max_lines:
                probe.configure(text="")
                return text
            ellipsis = "…"
            # 二分找最长前缀，使「前缀 + 省略号」的实际折行不超过 max_lines
            lo, hi = 0, len(text)
            while lo < hi:
                mid = (lo + hi + 1) // 2
                if _visual_lines(text[:mid].rstrip() + ellipsis, probe, linespace) <= max_lines:
                    lo = mid
                else:
                    hi = mid - 1
            result = text[:lo].rstrip() + ellipsis
            probe.configure(text="")  # 测量 Label 不保留文本，避免污染遍历/断言
            return result

        # 内嵌详情卡只有两百多像素高，标题/元信息各压到 2 行给简介和按钮留位；
        # 独立窗口高，放宽到 4/3 行
        title_lines = 2 if embedded else 4
        meta_lines = 2 if embedded else 3

        def cap_title(text: str, max_lines=None) -> str:
            return _cap(text, title_probe, title_ls,
                        title_lines if max_lines is None else max_lines)

        def cap_meta(text: str, max_lines=None) -> str:
            return _cap(text, meta_probe, meta_ls,
                        meta_lines if max_lines is None else max_lines)

        # 详情卡内部用 grid 分行：头部 / 版本下拉 / 简介(吃剩余高度) / 底部按钮。
        # grid 行之间永不重叠；pack 在「头部请求高度超过卡片」时会让 expand 的简介
        # 与头部叠在一起，grid 不会。
        info.grid_columnconfigure(0, weight=1)
        info.grid_rowconfigure(2, weight=1)

        top = tk.Frame(info, bg=PANEL_SOFT)
        top.grid(row=0, column=0, sticky="ew",
                 padx=14, pady=(10 if embedded else 14, 0))
        big_icon = tk.Label(top, bg=PANEL_SOFT)
        big_icon.pack(side="left", anchor="n")
        texts = tk.Frame(top, bg=PANEL_SOFT)
        texts.pack(side="left", fill="x", expand=True, padx=(12, 0))
        big_title = tk.Label(texts,
                             text=cap_title(pick_text_by_type.get(initial_type, i18n.t("sr.pick_mod"))),
                             font=FONT_BOLD, fg=TEXT,
                             bg=PANEL_SOFT, wraplength=title_wrap,
                             justify="left", anchor="w")
        big_title.pack(fill="x")
        big_meta = tk.Label(texts, text="", font=FONT_SM, fg=MUTED, bg=PANEL_SOFT,
                            wraplength=title_wrap, justify="left", anchor="w")
        big_meta.pack(fill="x", pady=(6, 0))

        # 整合包专用的「可选版本」下拉（PCL 详情页里的那一块），模组模式整块藏起来
        version_box = tk.Frame(info, bg=PANEL_SOFT)
        self._label(version_box, i18n.t("sr.version_box"), font=FONT_SM, fg=MUTED,
                    bg=PANEL_SOFT).pack(
            anchor="w", padx=14)
        version_var = tk.StringVar(value="")
        version_combo = ttk.Combobox(version_box, textvariable=version_var, state="disabled",
                                     style="ML.TCombobox", font=FONT_SM, width=30)
        version_combo.pack(fill="x", padx=14, pady=(4, 0))
        version_hint = tk.Label(version_box, text="", font=("Microsoft YaHei UI", 8),
                                fg=MUTED, bg=PANEL_SOFT, anchor="w", justify="left",
                                wraplength=300)
        version_hint.pack(fill="x", padx=14, pady=(4, 0))

        info_actions = tk.Frame(info, bg=PANEL_SOFT)
        # 底部按钮栏固定在第 3 行、始终拿完整高度；grid 保证它不会被长标题/简介压成细条
        info_actions.grid(row=3, column=0, sticky="ew", padx=12,
                         pady=(4, 6) if embedded else (10, 14))
        download_button = self._button(info_actions, i18n.t("sr.install"),
                                       lambda: download_selected(),
                                       kind="primary", pady=3 if embedded else 6)
        download_button.pack(fill="x")
        self._button(info_actions, i18n.t("sr.open_project"), lambda: open_project(),
                     kind="ghost", pady=3 if embedded else 6).pack(
            fill="x", pady=(4, 0) if embedded else (6, 0))

        desc_wrap = tk.Frame(info, bg=PANEL_SOFT)
        desc_wrap.grid(row=2, column=0, sticky="nsew",
                       pady=(6 if embedded else 10, 0))
        desc = tk.Text(desc_wrap, bg=PANEL_SOFT, fg=TEXT, font=FONT_SM, relief="flat",
                       bd=0, wrap="word", highlightthickness=0, padx=14, pady=8,
                       insertbackground=TEXT, spacing1=2, spacing3=4)
        desc_scroll = ttk.Scrollbar(desc_wrap, orient="vertical", style="ML.Vertical.TScrollbar", command=desc.yview)
        desc.configure(yscrollcommand=desc_scroll.set, state="disabled")
        desc_scroll.pack(side="right", fill="y")
        desc.pack(side="left", fill="both", expand=True)

        status = self._label(dialog, i18n.t("sr.idle"), font=FONT_SM,
                             fg=MUTED, bg=PANEL, wraplength=760 if embedded else 1020,
                             justify="left")
        if embedded:
            # 先占住底边，表格再吃剩下的高度，否则 760 高的窗口里状态行会被挤出面板
            status.pack(side="bottom", anchor="w", padx=12, before=body)
        else:
            status.pack(anchor="w", padx=18)

        page_size = 20
        state = {"offset": 0, "total": 0, "hits": {}, "busy": False, "show_zh": True,
                 "big_for": "", "type": initial_type if initial_type in type_titles else "mod",
                 "pack_entries": [], "pack_pick": None, "versions_for": "", "seq": 0}
        photos: dict[str, tk.PhotoImage] = {}
        icon_dir = os.path.join(APP_DIR, "cache", "icons")

        def placeholder() -> tk.PhotoImage:
            photo = photos.get("blank")
            if photo is None:
                photo = tk.PhotoImage(width=32, height=32)
                photo.put(PANEL_SOFT, to=(0, 0, 32, 32))
                photo.put(ACCENT, to=(0, 0, 32, 4))
                photo.put(ACCENT, to=(0, 28, 32, 32))
                photos["blank"] = photo
            return photo

        def set_desc_text(value: str) -> None:
            desc.configure(state="normal")
            desc.delete("1.0", "end")
            desc.insert("1.0", value)
            desc.configure(state="disabled")

        def elide(text: str) -> str:
            """列表里只放一行，按当前列宽量一遍，超了就用省略号，别让 Treeview 把字切一半。"""
            one = " ".join((text or "").split())
            if len(one) > 400:
                one = one[:400]
            total = tree.winfo_width()
            if total > 200:
                # 用表格当前真实宽度算，列宽被窗口改过也不会算出过长的一行
                px = max(80, total - tree.column("title", "width") - 88)
            else:
                px = max(80, tree.column("desc", "width") - 20)
            if measure_font.measure(one) <= px:
                return one
            while one and measure_font.measure(one + "…") > px:
                one = one[:-1]
            return (one + "…") if one else "…"

        measure_font = tkfont.Font(root=dialog, font=FONT_SM)

        def apply_icon(iid: str, path: str | None) -> None:
            if not alive():
                return
            if not path or not tree.exists(iid):
                return
            try:
                photo = tk.PhotoImage(file=path)
            except tk.TclError:
                return
            if photo.width() > 32 or photo.height() > 32:
                scale = max(photo.width(), photo.height())
                factor = max(1, (scale + 31) // 32)
                photo = photo.subsample(factor)
            photos[iid] = photo
            tree.item(iid, image=photo)

        def apply_big_icon(iid: str, path: str | None) -> None:
            if not alive():
                return
            if iid not in tree.selection():
                return
            if not path:
                return
            try:
                photo = tk.PhotoImage(file=path)
            except tk.TclError:
                return
            if embedded and (photo.width() > 56 or photo.height() > 56):
                scale = max(photo.width(), photo.height())
                factor = max(1, (scale + 55) // 56)
                photo = photo.subsample(factor)
            photos["big"] = photo
            big_icon.configure(image=photo)

        def load_big_icon(iid: str) -> None:
            hit = state["hits"].get(iid) or {}
            if state["big_for"] == iid:
                return
            state["big_for"] = iid
            icon_url = hit.get("icon") or ""
            project_id = hit.get("project_id") or ""
            if not icon_url:
                big_icon.configure(image="")
                return

            def worker() -> None:
                try:
                    path = thumbs.fetch_icon(icon_url, icon_dir, project_id, size=96)
                except Exception:  # noqa: BLE001
                    path = None
                self.post(apply_big_icon, iid, path)

            threading.Thread(target=worker, daemon=True).start()

        def render_desc(iid: str) -> None:
            hit = state["hits"].get(iid)
            if not hit:
                return
            text = (hit.get("zh") or hit["description"]) if state["show_zh"] \
                else hit["description"]
            tree.set(iid, "desc", elide(text))

        def localized_title(hit: dict) -> str:
            """列表/实例名用：有中文就用中文，没有就保留英文。"""
            english = (hit.get("title") or "").strip()
            chinese = (hit.get("title_zh") or "").strip()
            return chinese or english

        def display_title(hit: dict) -> str:
            """界面展示用：中文名（英文原名），只翻到一半也能看出对应哪个项目。"""
            english = (hit.get("title") or "").strip()
            chinese = (hit.get("title_zh") or "").strip()
            if chinese and english and chinese.casefold() != english.casefold():
                return f"{chinese}（{english}）"
            return chinese or english

        def apply_title_zh(iid: str, zh: str) -> None:
            if not alive():
                return
            hit = state["hits"].get(iid)
            if not hit or not zh:
                return
            hit["title_zh"] = zh
            if tree.exists(iid):
                tree.set(iid, "title", localized_title(hit))
            if iid in tree.selection():
                big_title.configure(text=cap_title(display_title(hit)))

        def apply_zh(iid: str, zh: str) -> None:
            if not alive():
                return
            hit = state["hits"].get(iid)
            if not hit:
                return
            hit["zh"] = zh
            render_desc(iid)
            if iid in tree.selection():
                show_detail()

        def version_label(entry: dict) -> str:
            name = entry.get("version_name") or entry.get("version_number") or "未命名"
            bits = [name]
            if entry.get("mc_versions"):
                bits.append("/".join(entry["mc_versions"][:3]))
            if entry.get("loaders"):
                bits.append("/".join(entry["loaders"]))
            if entry.get("date"):
                bits.append(entry["date"])
            channel = entry.get("channel") or ""
            if channel and channel != "release":
                bits.append("测试版" if channel == "beta" else channel)
            return "  ·  ".join(bits)

        def fill_pack_versions(iid: str, entries: list[dict], error: str) -> None:
            if not alive():
                return
            hit = state["hits"].get(iid)
            if not hit or state["type"] != "modpack":
                return
            if error:
                version_hint.configure(text=f"版本列表读取失败：{error}", fg=WARN)
                version_combo.configure(values=[], state="disabled")
                return
            state["pack_entries"] = entries
            labels = [version_label(entry) for entry in entries]
            version_combo.configure(values=labels, state="readonly")
            if labels:
                version_var.set(labels[0])
                version_combo.current(0)
                state["pack_pick"] = entries[0]
                hint = f"共 {len(entries)} 个版本 · 默认选最新；点下拉可以挑别的版本"
            else:
                version_var.set("")
                state["pack_pick"] = None
                hint = "作者没有放出可用的包文件"
            version_hint.configure(text=hint, fg=MUTED)

        def pick_pack_version(_event=None) -> None:
            index = version_combo.current()
            entries = state["pack_entries"]
            state["pack_pick"] = entries[index] if 0 <= index < len(entries) else None
            if state["pack_pick"]:
                entry = state["pack_pick"]
                version_hint.configure(
                    text=f"已选 {entry.get('version_name')} · "
                         f"{modpack.human_size(int(entry.get('size') or 0))}"
                         f" · {len(entry.get('mc_versions') or [])} 个游戏版本",
                    fg=MUTED)

        def load_pack_versions(iid: str, project_id: str) -> None:
            if state["versions_for"] == project_id and state["pack_entries"]:
                return
            state["versions_for"] = project_id
            state["pack_entries"] = []
            state["pack_pick"] = None
            version_combo.configure(values=[], state="disabled")
            version_var.set("正在读取版本…")
            version_hint.configure(text="", fg=MUTED)
            mc_version = mc_var.get().strip()

            def worker() -> None:
                try:
                    entries = modsearch.pack_versions(project_id, mc_version or None)
                except Exception as error:  # noqa: BLE001
                    self.post(fill_pack_versions, iid, [], str(error))
                    return
                self.post(fill_pack_versions, iid, entries, "")

            threading.Thread(target=worker, daemon=True).start()

        version_combo.bind("<<ComboboxSelected>>", pick_pack_version)

        def show_detail(_event=None) -> None:
            selection = tree.selection()
            pack_mode = state["type"] == "modpack"
            if not selection:
                big_title.configure(
                    text=cap_title(pick_text_by_type.get(state["type"], i18n.t("sr.pick_mod"))))
                big_meta.configure(text="")
                version_box.grid_remove()
                set_desc_text(i18n.t("sr.pick_hint"))
                return
            if pack_mode:
                version_box.grid(row=1, column=0, sticky="ew", padx=14, pady=(10, 0))
            else:
                version_box.grid_remove()
            iid = selection[0]
            hit = state["hits"].get(iid) or {}
            english = hit.get("description", "")
            zh = hit.get("zh") or ""
            loaders = "、".join(hit.get("loaders") or []) or i18n.t("sr.unspecified")
            body_text = zh if (zh and state["show_zh"]) else english
            if zh and state["show_zh"] and english:
                body_text += "\n\n" + i18n.t("sr.original") + english
            set_desc_text(body_text or i18n.t("sr.no_desc"))
            big_title.configure(text=cap_title(display_title(hit)))
            meta = []
            if hit.get("author"):
                meta.append(hit["author"])
            meta.append(i18n.t("sr.downloads_num", n=f"{hit.get('downloads', 0):,}"))
            big_meta.configure(text=cap_meta(
                " · ".join(meta)
                + "\n" + i18n.t("sr.updated_at", d=hit.get("updated", ""))
                + " · " + i18n.t("sr.supports", l=loaders)))
            load_big_icon(iid)
            if pack_mode:
                load_pack_versions(iid, hit.get("project_id") or "")

        def prepare_assets(items: list[tuple[str, dict]], generation: int) -> None:
            def worker() -> None:
                for iid, hit in items:
                    # 用户已经翻页/重新搜索时，旧批次不要再往新列表里写结果
                    if state["seq"] != generation:
                        return
                    name_zh = translate.name_to_zh(hit["title"])
                    if name_zh:
                        self.post(apply_title_zh, iid, name_zh)
                    try:
                        path = thumbs.fetch_icon(hit.get("icon") or "", icon_dir,
                                                 hit["project_id"])
                    except Exception:  # noqa: BLE001 - 封面失败不影响列表
                        path = None
                    if state["seq"] != generation:
                        return
                    self.post(apply_icon, iid, path)
                    zh = translate.to_zh(hit["description"])
                    if zh and state["seq"] == generation:
                        self.post(apply_zh, iid, zh)
                self.post(translate.save_cache)

            threading.Thread(target=worker, daemon=True).start()

        def alive() -> bool:
            """内嵌模式下，用户切走类别时这块 Frame 已经销毁了，
            后台下载/搜索回来的回调不能再往里写。"""
            try:
                return bool(dialog.winfo_exists())
            except tk.TclError:
                return False

        def set_busy(value: bool) -> None:
            if not alive():
                return
            state["busy"] = value
            for widget in (search_button, prev_button, next_button, download_button):
                widget.configure(state="disabled" if value else "normal")

        def fill(data: dict, offset: int) -> None:
            if not alive():
                return
            tree.delete(*tree.get_children())
            state["hits"].clear()
            photos.clear()
            state["big_for"] = ""
            state["seq"] += 1
            generation = state["seq"]
            state["offset"] = offset
            state["total"] = data["total"]
            state["pack_entries"] = []
            state["pack_pick"] = None
            state["versions_for"] = ""
            version_var.set("")
            version_combo.configure(values=[], state="disabled")
            pack_mode = state["type"] == "modpack"
            asset_mode = state["type"] in ("resourcepack", "shader")
            tree.heading("title", text=type_titles.get(state["type"], "模组"))
            batch: list[tuple[str, dict]] = []
            for index, hit in enumerate(data["hits"]):
                # 每批用独立 iid：旧批次的后台回调找不到行，不会把新列表刷成旧结果
                iid = tree.insert("", "end", iid=f"r{generation}_{index}", image=placeholder(),
                                  values=(
                                      localized_title(hit),
                                      elide(hit["description"]),
                                      f"{hit['downloads']:,}",
                                      hit["updated"]))
                state["hits"][iid] = hit
                batch.append((iid, hit))
            children = tree.get_children()
            if children:
                tree.selection_set(children[0])
                tree.focus(children[0])
            pages = max(1, (data["total"] + page_size - 1) // page_size)
            page = offset // page_size + 1
            if children:
                text = i18n.t("sr.results", n=f"{data['total']:,}", p=page, q=pages,
                              k=offset + len(children))
            else:
                if pack_mode or asset_mode:
                    text = i18n.t("sr.empty_asset")
                else:
                    text = i18n.t("sr.empty")
            status.configure(text=text)
            set_busy(False)
            show_detail()
            if batch:
                prepare_assets(batch, generation)

        def toggle_language() -> None:
            state["show_zh"] = not state["show_zh"]
            lang_button.configure(text=i18n.t("sr.lang_to_en" if state["show_zh"]
                                              else "sr.lang_to_zh"))
            for iid in tree.get_children():
                render_desc(iid)
            show_detail()

        def do_search(offset: int = 0) -> None:
            if state["busy"]:
                return
            set_busy(True)
            query = query_var.get().strip()
            mc_version = mc_var.get().strip()
            kind = state["type"]
            pack_mode = kind == "modpack"
            asset_mode = kind in ("resourcepack", "shader")
            loader = None if (pack_mode or asset_mode) else (loader_var.get().strip() or None)
            sort = sort_labels.get(sort_var.get(), "downloads")
            if asset_mode:
                table = shader_categories if kind == "shader" else resource_categories
                category = table.get(category_var.get(), "") or None
            else:
                category = None if pack_mode else (
                    category_labels.get(category_var.get(), "") or None)
            hot = i18n.t("sr.hot", t=type_titles.get(kind, "模组")).strip()
            status.configure(text=i18n.t("sr.searching", what=query or hot))

            def still_waiting() -> None:
                """八秒还没回来，多半是代理挂着但没开，给人一句准话。"""
                if not state["busy"] or not alive():
                    return
                status.configure(text=i18n.t("sr.slow", what=query or hot))

            try:
                dialog.after(8000, still_waiting)
            except tk.TclError:
                pass

            def worker() -> None:
                try:
                    if pack_mode:
                        data = modsearch.search_packs(query, mc_version or None,
                                                      limit=page_size, offset=offset,
                                                      sort=sort)
                    elif asset_mode:
                        data = modsearch.search_assets(query, mc_version or None,
                                                       limit=page_size, offset=offset,
                                                       sort=sort, category=category,
                                                       project_type=kind)
                    else:
                        data = modsearch.search(query, mc_version or None, loader,
                                                limit=page_size, offset=offset,
                                                sort=sort, category=category)
                except Exception as error:  # noqa: BLE001
                    self.post(after_search_fail, error)
                    return
                self.post(fill, data, offset)

            threading.Thread(target=worker, daemon=True).start()

        def after_search_fail(error: Exception) -> None:
            if not alive():
                return
            set_busy(False)
            text = str(error)
            proxy = str((self.config_data.data.get("proxy") or "")).strip()
            if "10061" in text or "refused" in text or "拒绝" in text:
                # 代理挂着但没开是最常见的一种：报错里那串 URL 就别往界面上糊了
                status.configure(text=i18n.t("sr.fail_proxy", p=proxy) if proxy
                                 else i18n.t("sr.fail_offline"))
                return
            if len(text) > 160:
                text = text[:160] + "…"
            status.configure(text=i18n.t("sr.failed", err=text))

        def download_selected() -> None:
            if state["busy"]:
                return
            selection = tree.selection()
            if not selection:
                messagebox.showinfo(
                    pick_text_by_type.get(state["type"], i18n.t("sr.pick_mod")),
                    i18n.t("sr.need_pick"), parent=dialog)
                return
            hit = state["hits"].get(selection[0])
            if not hit:
                return
            if state["type"] == "modpack":
                install_pack_selected(hit)
                return
            if state["type"] in ("resourcepack", "shader"):
                download_asset_selected(hit)
                return
            set_busy(True)
            status.configure(text=f"正在准备下载 {display_title(hit)}…")
            mc_version = mc_var.get().strip()
            loader = loader_var.get().strip() or None

            def worker() -> None:
                try:
                    items = modsearch.plan(hit["project_id"], mc_version or None, loader)
                    added, replaced, removed = modsearch.download(
                        items, self.active_game_dir(),
                        on_progress=lambda done, total, name: self.post(
                            update_progress, done, total, name))
                except Exception as error:  # noqa: BLE001
                    self.post(after_download_fail, error)
                    return
                self.post(after_download_done, hit, items, added, replaced, removed)

            threading.Thread(target=worker, daemon=True).start()

        def download_asset_selected(hit: dict) -> None:
            """资源包 / 光影：下完直接放进当前版本的 resourcepacks / shaderpacks。"""
            kind = state["type"]
            label = "光影" if kind == "shader" else "资源包"
            folder = os.path.join(self.active_game_dir(), modsearch.ASSET_DIRS.get(kind, ""))
            set_busy(True)
            status.configure(text=f"正在准备下载{label} {display_title(hit)}…")
            mc_version = mc_var.get().strip()

            def worker() -> None:
                try:
                    items = modsearch.plan_asset(hit["project_id"], mc_version or None,
                                                 project_type=kind)
                    added, replaced = modsearch.download_assets(
                        items, self.active_game_dir(), kind,
                        on_progress=lambda done, total, name: self.post(
                            update_progress, done, total, name))
                except Exception as error:  # noqa: BLE001
                    self.post(after_asset_fail, label, error)
                    return
                self.post(after_asset_done, hit, label, folder, added, replaced)

            threading.Thread(target=worker, daemon=True).start()

        def after_asset_fail(label: str, error: Exception) -> None:
            set_busy(False)
            status.configure(text=f"{label}下载失败：{error}")
            self.log(f"{label}下载失败：{error}", "error")
            messagebox.showerror("下载失败", str(error), parent=dialog)

        def after_asset_done(hit: dict, label: str, folder: str, added: list[str],
                             replaced: list[str]) -> None:
            set_busy(False)
            names = added + replaced
            status.configure(text=f"{label}已放进 {os.path.basename(folder)}\\："
                             + "、".join(names))
            self.log(f"{label}下载：{display_title(hit)} → " + "、".join(names), "ok")
            if on_installed is not None:
                on_installed()
            body = (f"{display_title(hit)} 已放进：\n{folder}\n\n"
                    + "\n".join(f"· {name}" for name in names))
            if replaced:
                body += "\n\n同名文件已被覆盖。"
            messagebox.showinfo(f"{label}下载完成", body + "\n\n回游戏里在选项里选中它即可。",
                                parent=dialog)

        def install_pack_selected(hit: dict) -> None:
            """整合包：按详情页选中的版本（没选就用最新）下载 .mrpack，再装成独立实例。"""
            set_busy(True)
            mc_version = mc_var.get().strip()
            pick = state.get("pack_pick")
            status.configure(text=f"正在查询 {display_title(hit)} 的整合包文件…")

            def worker() -> None:
                try:
                    plan = modsearch.plan_pack(hit["project_id"], mc_version or None,
                                               version=pick)
                except Exception as error:  # noqa: BLE001
                    self.post(after_search_fail, error)
                    return
                self.post(download_pack, hit, plan)

            threading.Thread(target=worker, daemon=True).start()

        def download_pack(hit: dict, plan: dict) -> None:
            cache = os.path.join(APP_DIR, "cache", "packs")
            # 接口返回的文件名只当作名字用，不能让它把文件写到 packs 目录外
            filename = os.path.basename(str(plan.get("filename") or "").replace("\\", "/"))
            if not filename or filename in (".", ".."):
                filename = "pack.mrpack"
            folder = os.path.join(cache, filename)
            size_text = modpack.human_size(int(plan["size"] or 0))
            status.configure(text=f"正在下载整合包 {filename}…")
            self.log(f"整合包文件：{filename}（{size_text}）", "muted")

            def worker() -> None:
                try:
                    os.makedirs(cache, exist_ok=True)
                    net.download_file(plan["url"], folder, sha1=plan["sha1"] or None,
                                      size=plan["size"] or None, source="official")
                except Exception as error:  # noqa: BLE001
                    self.post(after_download_fail, error)
                    return
                self.post(hand_off_pack, hit, plan, folder)

            threading.Thread(target=worker, daemon=True).start()

        def hand_off_pack(hit: dict, plan: dict, path: str) -> None:
            set_busy(False)
            status.configure(text="整合包已下载，正在安装…")
            ok = self.install_pack_from_file(
                path, name=localized_title(hit), summary=hit.get("description", ""),
                project_id=hit["project_id"], pack_version=plan.get("version_number", ""),
                icon=hit.get("icon", ""), parent=dialog,
                on_done=lambda: status.configure(text="整合包装好了，左边列表最上面就是它"))
            if not ok:
                status.configure(text="已取消安装整合包")

        def update_progress(done: int, total: int, name: str) -> None:
            status.configure(text=f"下载中 {done}/{total}：{name}")

        def after_download_fail(error: Exception) -> None:
            set_busy(False)
            status.configure(text=f"下载失败：{error}")
            self.log(f"模组下载失败：{error}", "error")
            messagebox.showerror("下载失败", str(error), parent=dialog)

        def after_download_done(hit: dict, items: list[dict], added: list[str],
                                replaced: list[str], removed: list[str] | None = None) -> None:
            set_busy(False)
            removed = removed or []
            names = added + replaced
            status.configure(text=f"已装好 {len(names)} 个文件"
                             + (f"，顶掉旧版 {len(removed)} 个" if removed else ""))
            self.log(f"模组下载：{display_title(hit)} → " + "、".join(names), "ok")
            if removed:
                self.log("同一个模组的旧版本已删掉：" + "、".join(removed), "muted")
            if len(items) > 1:
                self.log("同时装上了前置：" + "、".join(item["filename"] for item in items[1:]),
                         "muted")
            if on_installed is not None:
                on_installed()
            body = (f"{display_title(hit)} 已装进 mods 文件夹：\n\n"
                    + "\n".join(f"· {name}" for name in names))
            if removed:
                body += ("\n\n为免重复模组导致启动失败，删掉了同模组的旧文件：\n"
                         + "\n".join(f"· {name}" for name in removed))
            messagebox.showinfo("下载完成", body + "\n\n重启游戏生效。", parent=dialog)

        def open_project() -> None:
            selection = tree.selection()
            if not selection:
                messagebox.showinfo("提示", "先在列表里选一个。", parent=dialog)
                return
            hit = state["hits"].get(selection[0]) or {}
            slug = hit.get("slug") or hit.get("project_id") or ""
            if not slug:
                return
            import webbrowser
            kind = state["type"] if state["type"] in type_titles else "mod"
            webbrowser.open(f"https://modrinth.com/{kind}/{slug}")

        def on_drop(paths) -> None:
            """拖进来的 jar 直接进 mods；.mrpack 或 CurseForge 的 .zip 就装成一个新实例。"""
            files = [path for path in (paths or []) if os.path.isfile(path)]
            if not files:
                return
            packs = [path for path in files
                     if modpack.looks_like_pack(path) or modpack.is_zip_pack(path)]
            jars = [path for path in files if path not in packs]
            if packs:
                for path in packs:
                    self.install_pack_from_file(path, parent=dialog)
            if not jars:
                return
            try:
                added, replaced, skipped = self.install_mod_files(jars, parent=dialog)
            except Exception as error:  # noqa: BLE001
                status.configure(text=f"添加失败：{error}")
                self.log(f"拖放添加失败：{error}", "error")
                return
            if not added and not replaced:
                status.configure(text="拖进来的文件里没有可用的 .jar，已跳过")
                return
            words = []
            if added:
                words.append(f"新装 {len(added)} 个")
            if replaced:
                words.append(f"覆盖 {len(replaced)} 个")
            if skipped:
                words.append(f"跳过 {skipped} 个非 jar")
            text = "、".join(words)
            self.log("模组添加（拖放）：" + text, "ok")
            status.configure(text="已把本地 jar 加进 mods：" + text + " · 重启游戏生效")
            if on_installed is not None:
                on_installed()

        # 内嵌在下载页时主窗口已经全局接住拖放，这层不用再挂
        if not embedded and dropfiles.accept(dialog, on_drop):
            dialog.bind("<Destroy>",
                        lambda e: dropfiles.release(dialog) if e.widget is dialog else None,
                        add="+")

        pager = tk.Frame(dialog, bg=PANEL)
        if embedded:
            pager.pack(side="bottom", fill="x", padx=12, pady=(2, 4), before=status)
        else:
            pager.pack(fill="x", padx=18, pady=(6, 14))
        next_button = self._button(pager, i18n.t("sr.next"),
                                   lambda: do_search(state["offset"] + page_size),
                                   kind="ghost")
        next_button.pack(side="right")
        prev_button = self._button(pager, i18n.t("sr.prev"),
                                   lambda: do_search(max(0, state["offset"] - page_size)),
                                   kind="ghost")
        prev_button.pack(side="right", padx=8)
        pager_hint = i18n.t("sr.pager_hint" if embedded else "sr.pager_hint_window")
        self._label(pager, pager_hint, font=FONT_SM, fg=MUTED, bg=PANEL).pack(side="left")

        def apply_type(*_args, fetch: bool = True) -> None:
            kind = search_types.get(type_var.get(), "mod")
            state["type"] = kind
            pack_mode = kind == "modpack"
            asset_mode = kind in ("resourcepack", "shader")
            label = type_titles[kind]
            loader_combo.configure(state="disabled" if (pack_mode or asset_mode) else "readonly")
            if kind == "mod":
                category_combo.configure(values=list(category_labels.keys()))
                category_combo.configure(state="readonly")
                category_var.set(list(category_labels)[0])
            elif kind == "shader":
                category_combo.configure(values=list(shader_categories.keys()))
                category_combo.configure(state="readonly")
                category_var.set("全部")
            elif kind == "resourcepack":
                category_combo.configure(values=list(resource_categories.keys()))
                category_combo.configure(state="readonly")
                category_var.set("全部")
            else:
                category_combo.configure(values=[list(category_labels)[0]])
                category_combo.configure(state="disabled")
                category_var.set("全部")
            tree.heading("title", text=label)
            download_button.configure(text=i18n.t("sr.install_pack") if pack_mode
                                      else i18n.t("sr.install"))
            version_box.grid_remove()
            state["pack_entries"] = []
            state["pack_pick"] = None
            state["versions_for"] = ""
            if pack_mode:
                if embedded:
                    hint_label.configure(
                        text="整合包装成独立实例，mods/配置/存档互不影响，装好后出现在左侧列表顶部。",
                        fg=MUTED)
                else:
                    hint_label.configure(
                        text="整合包会装成一个独立实例：自己的 mods、配置、存档，"
                             "不会和原版或其它版本互相影响；装好后左侧列表最上面会出现它。",
                        fg=MUTED)
            elif asset_mode:
                target = "resourcepacks" if kind == "resourcepack" else "shaderpacks"
                if embedded:
                    hint_label.configure(
                        text=f"与加载器无关，直接进当前版本 {target}；光影需 Iris/OptiFine 才生效。",
                        fg=MUTED)
                else:
                    hint_label.configure(
                        text=f"资源包 / 光影与加载器无关，下载后直接进当前版本的 {target} 文件夹；"
                             "光影还要装 Iris 或 OptiFine 才看得到效果。", fg=MUTED)
            elif vanilla:
                if embedded:
                    hint_label.configure(
                        text="原版版本装模组不会生效，请先装 Fabric/Forge 版本。", fg=WARN)
                else:
                    hint_label.configure(
                        text="注意：当前选中的是原版版本，模组装进去不会生效——"
                             "先装一个 Fabric / Forge 版本，再按那个版本搜索。", fg=WARN)
            else:
                hint_label.configure(text="", fg=MUTED)
            if not embedded:
                dialog.title("搜索下载" + label)
            if fetch:
                do_search(0)

        type_combo.bind("<<ComboboxSelected>>", apply_type)

        entry.bind("<Return>", lambda _e: do_search(0))
        tree.bind("<Double-1>", lambda _e: download_selected())
        tree.bind("<Return>", lambda _e: download_selected())
        tree.bind("<KP_Enter>", lambda _e: download_selected())
        tree.bind("<Control-o>", lambda _e: open_project())
        tree.bind("<<TreeviewSelect>>", show_detail)

        def focus_search(_event=None) -> str:
            entry.focus_set()
            entry.select_range(0, "end")
            return "break"

        def close_panel(_event=None) -> str:
            if embedded:
                return "break"
            dialog.destroy()
            return "break"

        dialog.bind("<Control-f>", focus_search)
        for widget in (dialog, entry, tree, desc):
            widget.bind("<Escape>", close_panel)

        # 这个绑定必须用 add="+"：上面 dropfiles 也挂了 <Destroy>，直接 bind 会把它覆盖掉，
        # 拖放钩子就永远撤不掉了
        dialog.bind("<Destroy>", lambda _e: translate.save_cache(), add="+")
        dialog.after(120, apply_type)
        return dialog

    # ------------------------------------------------------------------ 删除
    def delete_version(self) -> None:
        if self.busy:
            messagebox.showinfo("提示", "有任务正在运行，请等它结束。")
            return
        if self.game is not None and self.game.is_running():
            messagebox.showwarning("提示", "游戏正在运行，先点「结束游戏」再删版本。")
            return
        version_id = self.selected_version()
        if not version_id:
            messagebox.showwarning("提示", "先在左侧选一个要删的版本。")
            return
        meta = self.version_meta.get(version_id) or {}
        if meta.get("pcl"):
            path = mojang.version_dir(self.config_data.game_dir, version_id)
            messagebox.showinfo(
                "这是 PCL 的实例",
                f"「{version_id}」是 PCL 建的，MineLight 不动它。\n\n"
                f"目录：{path}\n\n"
                "要删请回 PCL：版本设置 → 删除版本。在这里删会连存档和 mods 一起没，"
                "PCL 那边的卡片还会留成空壳。",
                parent=self)
            self.log(f"跳过删除：「{version_id}」是 PCL 的实例", "warn")
            return
        inst = self.selected_instance()
        if inst:
            self._delete_instance(inst)
            return
        path = mojang.version_dir(self.config_data.game_dir, version_id)
        if not os.path.isdir(path):
            messagebox.showwarning("提示", f"没找到这个版本的目录：\n{path}")
            return
        size = mojang.dir_size(path)
        kids = mojang.dependents(self.config_data.game_dir, version_id)
        try:
            mod_files = [name for name in os.listdir(os.path.join(path, "mods"))
                         if name.lower().endswith((".jar", ".jar.disabled"))]
        except OSError:
            mod_files = []
        try:
            worlds = [name for name in os.listdir(os.path.join(path, "saves"))
                      if os.path.isdir(os.path.join(path, "saves", name))]
        except OSError:
            worlds = []
        question = (f"确认删除版本「{version_id}」吗？\n\n"
                    f"目录：{path}\n占用约 {size / 1024 / 1024:.0f} MB\n\n"
                    f"会一起删掉：版本文件、这个版本的 mods（{len(mod_files)} 个 jar）、"
                    f"存档（{len(worlds)} 个世界）、配置和日志。\n"
                    "它们都只属于这个版本，删掉不可恢复；别的版本和整合包不受影响。")
        if kids:
            question += ("\n\n注意：下面这些版本基于它，删完会启动不了，需要重装：\n  "
                         + "\n  ".join(kids))
        if not messagebox.askyesno("删除版本", question, icon="warning",
                                   default="no", parent=self):
            return

        self.busy = True
        self.delete_button.configure(state="disabled")
        self.install_button.configure(state="disabled")
        self.launch_button.configure(state="disabled")
        self.set_progress(0, "正在删除")
        self.log(f"删除版本：{version_id}（约 {size / 1024 / 1024:.0f} MB）", "warn")

        def worker():
            try:
                removed_path, freed = mojang.remove_version(self.config_data.game_dir, version_id)
                self.post(self.log,
                          f"已删除 {version_id}，释放 {freed / 1024 / 1024:.0f} MB", "ok")
                if self.config_data.data.get("version_id") == version_id:
                    self.config_data.data["version_id"] = ""
                    self.config_data.save()
                self.post(self.set_progress, 1.0, "已删除")
                self.post(self.refresh_versions)
            except Exception as error:  # noqa: BLE001
                self.post(self.log, f"删除失败：{error}", "error")
                self.post(messagebox.showerror, "删除失败", str(error))
            finally:
                self.busy = False
                self.post(self._reset_buttons)

        threading.Thread(target=worker, daemon=True).start()

    def _delete_instance(self, inst: dict) -> None:
        """删整合包：整包目录一起删（mods / 配置 / 存档都在里面）。"""
        slug = inst.get("slug") or ""
        path = instances.instance_dir(self.config_data.game_dir, slug)
        size = instances.dir_size(path)
        count = instances.mod_count(self.config_data.game_dir, slug)
        question = (f"确认删除整合包「{inst.get('name')}」吗？\n\n"
                    f"目录：{path}\n占用约 {modpack.human_size(size)} · {count} 个模组\n\n"
                    "会删掉这个整合包自己的 mods、配置和存档（不可恢复）。\n"
                    "原版和加载器版本仍然留着，别的整合包也不受影响。")
        if not messagebox.askyesno("删除整合包", question, icon="warning",
                                   default="no", parent=self):
            return
        self.busy = True
        self.delete_button.configure(state="disabled")
        self.install_button.configure(state="disabled")
        self.launch_button.configure(state="disabled")
        self.set_progress(0, "正在删除整合包")
        self.log(f"删除整合包：{inst.get('name')}（约 {modpack.human_size(size)}）", "warn")

        def worker():
            try:
                freed = instances.remove(self.config_data.game_dir, slug)
                self.post(self.log, f"已删除整合包 {inst.get('name')}，"
                                    f"释放 {modpack.human_size(freed)}", "ok")
                if self.config_data.data.get("version_id") == "@pack:" + slug:
                    self.config_data.data["version_id"] = ""
                    self.config_data.save()
                self.post(self.set_progress, 1.0, "已删除")
                self.post(self.refresh_versions)
            except Exception as error:  # noqa: BLE001
                self.post(self.log, f"删除失败：{error}", "error")
                self.post(messagebox.showerror, "删除失败", str(error))
            finally:
                self.busy = False
                self.post(self._reset_buttons)

        threading.Thread(target=worker, daemon=True).start()

    # ------------------------------------------------------------------ 设置
    def _save_proxy(self) -> None:
        """代理改了立刻生效，不用重启。"""
        address = self.proxy_var.get().strip()
        if address and not address.lower().startswith(("http://", "https://")):
            address = "http://" + address
        try:
            applied = net.set_proxy(address)
        except Exception as error:  # noqa: BLE001 - 代理写错不能让界面崩
            self.log(f"代理设置失败：{error}", "warn")
            return
        self.proxy_var.set(applied)
        self.config_data.data["proxy"] = applied
        net.reset_auto_pick()
        self.config_data.data["source_bench"] = {}
        self.config_data.save()
        if hasattr(self, "bench_result"):
            self._refresh_bench_label()
        if applied:
            self.log(f"下载代理已设为 {applied}")
        else:
            self.log("下载代理已清空，走系统默认网络")

    def _save_source(self) -> None:
        label = self.source_var.get()
        for key, text in source_labels().items():
            if text == label:
                self.config_data.data["source"] = key
                break
        self.config_data.save()

    def _refresh_bench_label(self) -> None:
        """设置页那行测速结果；没测过就空着。"""
        if not hasattr(self, "bench_result"):
            return
        cache = net.bench_cache()
        if not cache:
            self.bench_result.configure(text="")
            return
        pick = cache.get("pick")
        results = cache.get("results") or {}
        official = (results.get("official") or {}).get("speed")
        mirror = (results.get("mirror") or {}).get("speed")
        pick_text = (i18n.t("pick.mirror") if pick == "mirror"
                     else i18n.t("pick.official"))
        if official is not None and mirror is not None:
            text = i18n.t("set.bench_result", pick=pick_text, m=mirror, o=official)
        elif official is not None:
            text = i18n.t("set.bench_one", pick=pick_text,
                          ok=i18n.t("pick.official"), s=official)
        elif mirror is not None:
            text = i18n.t("set.bench_one", pick=pick_text,
                          ok=i18n.t("pick.mirror"), s=mirror)
        else:
            text = pick_text
        self.bench_result.configure(text=text)

    def _benchmark_sources(self) -> None:
        """后台并发测官方 / 镜像，完了回主线程刷新；不卡界面。"""
        if getattr(self, "_bench_running", False):
            return
        self._bench_running = True
        self.bench_button.configure(state="disabled", text=i18n.t("set.bench_running"))
        self.bench_result.configure(text="")

        def work() -> None:
            # 后台线程不能直接碰 Tk：日志和完成回调都走事件队列
            pick = net.auto_pick(
                force=True,
                log=lambda message, tag="info": self.post(self.log, message, tag))
            self.post(self._benchmark_done, pick)

        threading.Thread(target=work, daemon=True).start()

    def _benchmark_done(self, pick: str) -> None:
        self._bench_running = False
        self.bench_button.configure(state="normal", text=i18n.t("set.bench"))
        cache = net.bench_cache()
        if cache:
            self.config_data.data["source_bench"] = cache
            self.config_data.save()
        if pick:
            self._refresh_bench_label()
        else:
            self.bench_result.configure(text=i18n.t("set.bench_fail"))

    def pick_java(self) -> None:
        path = filedialog.askopenfilename(title="选择 java.exe",
                                          filetypes=[("Java 可执行文件", "java*.exe"), ("所有文件", "*.*")])
        if path:
            self.java_var.set(path)

    def collect_settings(self) -> None:
        try:
            self.config_data.data["memory_mb"] = max(512, int(self.memory_var.get() or 2048))
        except ValueError:
            self.config_data.data["memory_mb"] = 4096
        self.config_data.data["java_path"] = self.java_var.get().strip()
        try:
            self.config_data.data["width"] = max(0, int(self.width_var.get() or 0))
            self.config_data.data["height"] = max(0, int(self.height_var.get() or 0))
        except ValueError:
            self.config_data.data["width"] = 0
            self.config_data.data["height"] = 0
        self._save_source()
        self._save_proxy()
        self.config_data.save()

    def open_game_folder(self) -> None:
        path = self.active_game_dir()
        try:
            os.makedirs(path, exist_ok=True)
            os.startfile(path)  # noqa: S606 - Windows 打开资源管理器
        except OSError as error:
            messagebox.showwarning("打不开目录", f"{path}\n\n{error}")

    # ------------------------------------------------------------------ 账号
    def _apply_account_label(self) -> None:
        account = self.config_data.account
        kind = i18n.t("account.msa") if account.get("type") == "msa" else i18n.t("account.offline")
        name = account.get("name") or i18n.t("account.none")
        self.account_label.configure(text=f"{name}   ·   {kind}")

    def open_account_dialog(self) -> None:
        dialog = tk.Toplevel(self)
        dialog.title("账号")
        dialog.configure(bg=PANEL)
        dialog.geometry("520x420")
        dialog.transient(self)
        dialog.grab_set()
        dialog.update_idletasks()
        x = self.winfo_rootx() + (self.winfo_width() - 520) // 2
        y = self.winfo_rooty() + (self.winfo_height() - 420) // 2
        dialog.geometry(f"+{max(0, x)}+{max(0, y)}")

        self._label(dialog, "离线模式", font=FONT_BOLD, bg=PANEL).pack(anchor="w", padx=20, pady=(18, 2))
        self._label(dialog, "填一个用户名直接进游戏。注意：本启动器不提供盗版，使用离线模式仍需你本机拥有正版游戏。",
                    font=FONT_SM, fg=MUTED, bg=PANEL, wraplength=470, justify="left").pack(
            anchor="w", padx=20)
        offline_row = tk.Frame(dialog, bg=PANEL)
        offline_row.pack(fill="x", padx=20, pady=(8, 0))
        name_var = tk.StringVar(value=self.config_data.account.get("name") or "Steve")
        entry = tk.Entry(offline_row, textvariable=name_var, font=FONT, bg=PANEL_SOFT, fg=TEXT,
                         insertbackground=TEXT, relief="flat", bd=0, highlightthickness=1,
                         highlightbackground=LINE, highlightcolor=ACCENT)
        entry.pack(side="left", fill="x", expand=True, ipady=6)

        def save_offline():
            name = name_var.get().strip()
            if not name:
                messagebox.showwarning("提示", "用户名不能为空", parent=dialog)
                return
            if len(name) > 16:
                messagebox.showwarning("提示", "用户名最长 16 个字符", parent=dialog)
                return
            self.config_data.set_account(auth.offline_account(name))
            self._apply_account_label()
            self.log(f"已切换到离线账号：{name}", "ok")
            dialog.destroy()

        self._button(offline_row, "用这个名字", save_offline, kind="ghost").pack(side="left", padx=(8, 0))

        tk.Frame(dialog, bg=LINE, height=1).pack(fill="x", padx=20, pady=16)

        self._label(dialog, "微软正版账号", font=FONT_BOLD, bg=PANEL).pack(anchor="w", padx=20)
        self._label(dialog, "需要先在 Azure 注册一个免费应用拿 Client ID（README 有 3 步教程），然后点“开始登录”。",
                    font=FONT_SM, fg=MUTED, bg=PANEL, wraplength=470, justify="left").pack(
            anchor="w", padx=20, pady=(2, 6))
        id_row = tk.Frame(dialog, bg=PANEL)
        id_row.pack(fill="x", padx=20)
        client_var = tk.StringVar(value=self.config_data.data.get("msa_client_id") or "")
        tk.Entry(id_row, textvariable=client_var, font=FONT_SM, bg=PANEL_SOFT, fg=TEXT,
                 insertbackground=TEXT, relief="flat", bd=0, highlightthickness=1,
                 highlightbackground=LINE, highlightcolor=ACCENT).pack(
            side="left", fill="x", expand=True, ipady=6)

        code_label = self._label(dialog, "", font=FONT_SM, fg=MUTED, bg=PANEL,
                                 wraplength=470, justify="left")
        code_label.pack(anchor="w", padx=20, pady=(10, 0))

        def do_login():
            client_id = client_var.get().strip()
            self.config_data.data["msa_client_id"] = client_id
            self.config_data.save()
            code_label.configure(text="正在向微软申请登录验证码…", fg=MUTED)
            login_button.configure(state="disabled")

            def on_code(payload):
                code = payload.get("user_code", "")
                uri = payload.get("verification_uri", "https://www.microsoft.com/link")
                self.post(code_label.configure,
                          text=f"验证码：{code}\n在浏览器打开 {uri} 并输入上面的验证码。", fg=TEXT)
                self.post(self.log, f"微软登录：请在浏览器输入验证码 {code}", "warn")

            def on_status(message):
                self.post(code_label.configure, text=message + "\n（网页上不要关闭）")

            def worker():
                try:
                    # log 不能直接传 self.log：它在后台线程里，碰 Tk 控件会崩
                    client = auth.MicrosoftLogin(
                        client_id, log=lambda message: self.post(self.log, message, "muted"))
                    account = client.login_with_device_code(on_code=on_code, on_status=on_status)
                    self.post(self.config_data.set_account, dict(account))
                    self.post(self._apply_account_label)
                    self.post(code_label.configure, text=f"登录成功：{account['name']}", fg=ACCENT)
                    self.post(self.log, f"微软账号登录成功：{account['name']}", "ok")
                except Exception as error:  # noqa: BLE001
                    self.post(code_label.configure, text=f"登录失败：{error}", fg=ERROR)
                    self.post(self.log, f"微软登录失败：{error}", "error")
                finally:
                    self.post(login_button.configure, state="normal")

            threading.Thread(target=worker, daemon=True).start()

        login_button = self._button(id_row, "开始登录", do_login, kind="primary")
        login_button.pack(side="left", padx=(8, 0))

        self._button(dialog, "关闭", dialog.destroy, kind="ghost").pack(side="right", padx=20, pady=14)

    # ----------------------------------------------------------------- 安装
    def open_install_dialog(self, embed_into=None) -> None:
        """装游戏版本：单独开窗口，或者长在下载页右边的面板里（和搜索面板同一套）。"""
        if self.busy:
            messagebox.showinfo("提示", i18n.t("ins.busy"))
            return
        embedded = embed_into is not None
        pad = 12 if embedded else 18
        if embedded:
            dialog = tk.Frame(embed_into, bg=PANEL)
            dialog.pack(fill="both", expand=True)
        else:
            dialog = tk.Toplevel(self)
            dialog.title(i18n.t("ins.window"))
            dialog.configure(bg=PANEL)
            width, height = 640, 620
            dialog.geometry(f"{width}x{height}")
            dialog.transient(self)
            dialog.grab_set()
            dialog.update_idletasks()
            x = self.winfo_rootx() + (self.winfo_width() - width) // 2
            y = self.winfo_rooty() + (self.winfo_height() - height) // 2
            dialog.geometry(f"+{max(0, x)}+{max(0, y)}")

            self._label(dialog, i18n.t("ins.title"), font=FONT_BOLD, bg=PANEL).pack(
                anchor="w", padx=pad, pady=(16, 6))
        search_var = tk.StringVar()
        tk.Entry(dialog, textvariable=search_var, font=FONT, bg=PANEL_SOFT, fg=TEXT,
                 insertbackground=TEXT, relief="flat", bd=0, highlightthickness=1,
                 highlightbackground=LINE, highlightcolor=ACCENT).pack(
            fill="x", padx=pad, ipady=6)

        filters = tk.Frame(dialog, bg=PANEL)
        filters.pack(fill="x", padx=pad, pady=(8, 0))
        self._label(filters, i18n.t("ins.type"), font=FONT_SM, fg=MUTED, bg=PANEL).pack(
            side="left")
        filter_labels = [i18n.t("ins.filter_all"), i18n.t("ins.filter_release"),
                         i18n.t("ins.filter_snapshot"), i18n.t("ins.filter_old")]
        type_var = tk.StringVar(value=filter_labels[0])
        type_combo = ttk.Combobox(filters, textvariable=type_var,
                                  values=filter_labels,
                                  state="readonly", style="ML.TCombobox", font=FONT_SM,
                                  width=9)
        type_combo.pack(side="left", padx=(6, 14))
        only_new_var = tk.BooleanVar(value=False)
        only_new = tk.Checkbutton(filters, text=i18n.t("ins.only_new"),
                                  variable=only_new_var,
                                  font=FONT_SM, bg=PANEL, fg=TEXT,
                                  selectcolor=PANEL_SOFT, activebackground=PANEL,
                                  activeforeground=TEXT, bd=0, highlightthickness=0,
                                  cursor="hand2")
        only_new.pack(side="left")
        order_hint = self._label(filters, i18n.t("ins.order"), font=FONT_SM, fg=MUTED,
                                 bg=PANEL)
        order_hint.pack(side="right")

        list_wrap = tk.Frame(dialog, bg=PANEL)
        list_wrap.pack(fill="both", expand=True, padx=pad, pady=(8, 0))
        mono = ("Consolas", 9) if embedded else FONT_SM
        head_text = (f"{i18n.t('ins.col_version'):<18}{i18n.t('ins.col_type'):<10}"
                     f"{i18n.t('ins.col_time'):<12}{i18n.t('ins.col_state')}")
        self._label(list_wrap, head_text,
                    font=("Consolas", 8) if embedded else FONT_SM, fg=MUTED, bg=PANEL).pack(
            side="top", anchor="w", padx=(2, 0), pady=(0, 2))
        version_box = tk.Listbox(list_wrap, bg=PANEL_SOFT, fg=TEXT, font=mono,
                                 selectbackground=ACCENT, selectforeground="#0a140e",
                                 borderwidth=0, highlightthickness=0, activestyle="none",
                                 exportselection=False)
        version_box.pack(side="left", fill="both", expand=True)
        box_scroll = ttk.Scrollbar(list_wrap, orient="vertical", style="ML.Vertical.TScrollbar", command=version_box.yview)
        box_scroll.pack(side="right", fill="y")
        version_box.configure(yscrollcommand=box_scroll.set)

        kind_row = tk.Frame(dialog, bg=PANEL)
        kind_row.pack(fill="x", padx=pad, pady=(12, 0))
        kind_var = tk.StringVar(value="vanilla")
        kind_buttons: dict[str, tk.Button] = {}

        def choose_kind(value: str) -> None:
            kind_var.set(value)
            for key, button in kind_buttons.items():
                if key == value:
                    button.configure(bg=ACCENT, fg="#08130c", activebackground=ACCENT_DARK)
                else:
                    button.configure(bg=PANEL_SOFT, fg=TEXT, activebackground="#2b313c")

        for value, text in (("vanilla", i18n.t("ins.kind_vanilla")), ("fabric", "Fabric"),
                            ("forge", "Forge"), ("neoforge", "NeoForge"),
                            ("quilt", "Quilt")):
            button = self._button(kind_row, text, lambda v=value: choose_kind(v), padx=14, pady=6)
            kind_buttons[value] = button
            button.pack(side="left", padx=(0, 8))
        choose_kind("vanilla")

        loader_row = tk.Frame(dialog, bg=PANEL)
        loader_row.pack(fill="x", padx=pad, pady=(10, 0))
        self._label(loader_row, i18n.t("ins.loader_version"), font=FONT_SM, fg=MUTED,
                    bg=PANEL).pack(side="left")
        loader_var = tk.StringVar()
        tk.Entry(loader_row, textvariable=loader_var, width=18, font=FONT_SM, bg=PANEL_SOFT,
                 fg=TEXT, insertbackground=TEXT, relief="flat", bd=0, highlightthickness=1,
                 highlightbackground=LINE, highlightcolor=ACCENT).pack(
            side="left", padx=(10, 0), ipady=5)
        self._label(loader_row, i18n.t("ins.loader_note"), font=FONT_SM,
                    fg=MUTED, bg=PANEL).pack(side="left", padx=(10, 0))

        status_var = tk.StringVar(value=i18n.t("ins.loading"))
        status_line = self._label(dialog, "", textvariable=status_var, font=FONT_SM,
                                  fg=MUTED, bg=PANEL)
        status_line.pack(anchor="w", padx=pad, pady=(8, 0))
        pick_hint = self._label(dialog, "", font=FONT_SM, fg=MUTED, bg=PANEL, wraplength=600,
                                justify="left")
        pick_hint.pack(anchor="w", padx=pad, pady=(4, 0))

        def alive() -> bool:
            try:
                return bool(dialog.winfo_exists())
            except Exception:  # noqa: BLE001 - 窗口销毁后 winfo 会抛
                return False

        def set_status(text: str) -> None:
            if not alive():
                return
            status_var.set(text)

        raw_versions: list[dict] = []
        filtered: list[dict] = []
        type_filter = {filter_labels[0]: "", filter_labels[1]: "release",
                       filter_labels[2]: "snapshot", filter_labels[3]: "old"}

        def type_label(kind: str) -> str:
            return {"release": i18n.t("ins.kind_release"),
                    "snapshot": i18n.t("ins.kind_snapshot"),
                    "old_beta": i18n.t("ins.kind_old_beta"),
                    "old_alpha": i18n.t("ins.kind_old_alpha")}.get(
                        kind, kind or i18n.t("ins.kind_unknown"))

        def redraw(*_args):
            nonlocal filtered
            if not alive():
                return
            keyword = search_var.get().strip().lower()
            wanted = type_filter.get(type_var.get(), "")
            only_new = only_new_var.get()
            # 已装集合每次重绘都从最新的 self.version_ids 实时取：
            # 启动时本面板先于版本扫描构建，不能在后台线程里捕获一次旧集合
            installed_ids = set(self.version_ids)

            def is_installed(item: dict) -> bool:
                return item["id"] in installed_ids

            rows = []
            for item in raw_versions:
                if keyword and keyword not in item["id"].lower():
                    continue
                kind = item.get("type", "")
                if wanted == "old":
                    if kind not in ("old_beta", "old_alpha"):
                        continue
                elif wanted and kind != wanted:
                    continue
                if only_new and is_installed(item):
                    continue
                rows.append(item)
            filtered = rows
            version_box.delete(0, "end")
            for item in filtered:
                mark = i18n.t("ins.installed_mark") if is_installed(item) else ""
                version_box.insert(
                    "end", f"{item['id']:<18}{type_label(item.get('type', '')):<10}"
                           f"{item.get('time', ''):<12}{mark}")
                if is_installed(item):
                    version_box.itemconfigure("end", foreground=MUTED)
            if filtered:
                version_box.selection_set(0)
                show_pick()
            else:
                pick_hint.configure(text=i18n.t("ins.none"))
            installed_count = sum(1 for item in raw_versions if is_installed(item))
            status_var.set(i18n.t("ins.count", total=len(raw_versions),
                                  installed=installed_count, shown=len(filtered)))

        def show_pick(_event=None) -> None:
            if not alive():
                return
            selection = version_box.curselection()
            if not selection or not filtered:
                return
            item = filtered[selection[0]]
            version_box.see(selection[0])
            if item["id"] in set(self.version_ids):
                pick_hint.configure(text=i18n.t("ins.already", id=item["id"]), fg=WARN)
            else:
                pick_hint.configure(
                    text=i18n.t("ins.picked", id=item["id"],
                                type=type_label(item.get("type", "")),
                                time=item.get("time", "")), fg=MUTED)

        search_var.trace_add("write", redraw)
        type_var.trace_add("write", redraw)
        only_new_var.trace_add("write", redraw)
        version_box.bind("<<ListboxSelect>>", show_pick)
        version_box.bind("<Double-1>", lambda _e: start_install())
        version_box.bind("<Return>", lambda _e: start_install())

        # 注册到全局刷新钩子：版本扫描 / 安装完成后实时重算已装数量
        self._install_redraws.append(redraw)

        def _drop_install_hook(_event=None) -> None:
            try:
                self._install_redraws.remove(redraw)
            except ValueError:
                pass

        dialog.bind("<Destroy>", _drop_install_hook)

        def load_manifest():
            try:
                items = self.make_installer().list_versions()
                rows = []
                for item in items:
                    version_id = item.get("id", "")
                    if not version_id:
                        continue
                    rows.append({
                        "id": version_id,
                        "type": item.get("type", ""),
                        "time": (item.get("releaseTime") or "")[:10],
                    })
                # 按发布时间从新到旧；时间一样时正式版优先
                rows.sort(key=lambda one: (one["time"], one["type"] == "release"),
                          reverse=True)
                raw_versions.clear()
                raw_versions.extend(rows)
                self.post(redraw)
            except Exception as error:  # noqa: BLE001
                self.post(set_status, i18n.t("ins.fail", err=error))

        threading.Thread(target=load_manifest, daemon=True).start()

        def start_install():
            selection = version_box.curselection()
            if not selection or not filtered:
                messagebox.showwarning("提示", i18n.t("ins.pick_first"), parent=dialog)
                return
            chosen = filtered[selection[0]]["id"]
            kind = kind_var.get()
            loader = loader_var.get().strip() or None
            if embedded:
                set_status(i18n.t("ins.started", id=chosen))
            else:
                dialog.destroy()
            self.run_install(chosen, kind, loader)

        buttons = tk.Frame(dialog, bg=PANEL)
        buttons.pack(fill="x", padx=pad, pady=(10, 10))
        if embedded:
            self._button(buttons, i18n.t("ins.clear"),
                         lambda: (search_var.set(""), type_var.set(filter_labels[0]),
                                  only_new_var.set(False)),
                         kind="ghost").pack(side="left")
            self._button(buttons, i18n.t("ins.start"), start_install,
                         kind="primary").pack(side="right")

        if embedded:
            # 从下往上摞：状态行 → 按钮 → 加载器行 → 挑版本提示 → 加载器按钮行
            for widget in (status_line, buttons, loader_row, pick_hint, kind_row):
                widget.pack_forget()
            status_line.pack(side="bottom", anchor="w", padx=pad, pady=(4, 8),
                             before=list_wrap)
            buttons.pack(side="bottom", fill="x", padx=pad, pady=(10, 2),
                         before=list_wrap)
            loader_row.pack(side="bottom", fill="x", padx=pad, pady=(8, 0),
                            before=list_wrap)
            pick_hint.pack(side="bottom", anchor="w", padx=pad, pady=(2, 0),
                           before=list_wrap)
            kind_row.pack(side="bottom", fill="x", padx=pad, pady=(10, 0),
                          before=list_wrap)
        else:
            self._button(buttons, i18n.t("ins.cancel"), dialog.destroy,
                         kind="ghost").pack(side="right")
            self._button(buttons, i18n.t("ins.start"), start_install,
                         kind="primary").pack(side="right", padx=(0, 10))

    def run_install(self, mc_version: str, kind: str, loader: str | None) -> None:
        if self.busy:
            return
        self.busy = True
        self.cancel_event.clear()
        self.install_button.configure(state="disabled")
        self.launch_button.configure(state="disabled")
        self.delete_button.configure(state="disabled")
        self.set_progress(0, "准备安装")

        def worker():
            installer = self.make_installer(with_progress=True, cancel=self.cancel_event)
            try:
                self.post(self.log, f"开始安装：Minecraft {mc_version} / {kind}", "warn")
                if kind == "vanilla":
                    installer.install(mc_version)
                    result = mc_version
                elif kind == "fabric":
                    result = fabric.install(installer, mc_version, loader,
                                            on_stage=lambda stage, frac, detail="": self.post(
                                                self.set_progress, frac, f"{stage} {detail}".strip()))
                elif kind == "quilt":
                    result = quilt.install(installer, mc_version, loader,
                                            on_stage=lambda stage, frac, detail="": self.post(
                                                self.set_progress, frac, f"{stage} {detail}".strip()))
                else:
                    java = installer.ensure_java(
                        installer.java_component(installer.get_version_json(mc_version)),
                        progress=lambda done, total, got, need, name="": self.post(
                            self.set_progress, (got / need) if need else 0.0, "准备 Java 运行时"))
                    install_loader = (forge.install_neoforge if kind == "neoforge"
                                       else forge.install)
                    result = install_loader(
                        installer, mc_version, loader, java_path=java,
                        on_stage=lambda stage, frac, detail="": self.post(
                            self.set_progress, frac, f"{stage} {detail}".strip()))
                self.post(self.set_progress, 1.0, "安装完成")
                self.post(self.log, f"安装完成：{result}", "ok")
                self.post(self.sound, "ok")
                self.config_data.data["version_id"] = result
                self.post(self.refresh_versions)
            except net.Cancelled:
                self.post(self.log, "安装已取消", "warn")
            except Exception as error:  # noqa: BLE001
                self.post(self.log, f"安装失败：{error}", "error")
                self.post(self.sound, "error")
                self.post(messagebox.showerror, "安装失败", str(error))
                # 失败也刷新版本列表：新版本的 json/jar 可能已落盘，刷新后可直接重试或启动
                self.post(self.refresh_versions)
            finally:
                self.busy = False
                self.post(self._reset_buttons)

        threading.Thread(target=worker, daemon=True).start()

    def _reset_buttons(self) -> None:
        self.install_button.configure(state="normal")
        self.launch_button.configure(state="normal")
        self.delete_button.configure(state="normal" if self.version_ids else "disabled")

    # ----------------------------------------------------------------- 启动
    def start_game(self, server: str | None = None) -> None:
        if self.busy:
            messagebox.showinfo("提示", "有任务正在运行，请等它结束。")
            return
        version_id = self.selected_version()
        if not version_id:
            messagebox.showwarning("提示", "先在左侧选一个版本。")
            return
        self.play_version = version_id
        launch_version = self.active_launch_version()
        game_root = self.active_game_dir()
        inst = self.selected_instance()
        if inst and not launch_version:
            messagebox.showwarning("提示", "这个整合包没有记录可启动的版本，"
                                            "删掉重装一次试试。")
            return
        if not inst:
            # 版本隔离：这个版本自己的 mods / saves 目录，删版本时一起删
            game_root = self.prepare_version_dir(version_id)
        account = dict(self.config_data.account)
        if account.get("type") != "msa" or not account.get("access_token"):
            if not account.get("name"):
                messagebox.showwarning("提示", "先设置一个用户名（点右上角“切换账号”）。")
                return
            account = auth.offline_account(account.get("name"))
        self.collect_settings()

        self.busy = True
        self._launch_active = True
        self._launch_failed = False
        self.launch_button.configure(state="disabled", text="正在启动…")
        self.install_button.configure(state="disabled")
        self.delete_button.configure(state="disabled")
        self.set_progress(0, "准备启动")

        # PCL 式独立启动窗：分步状态 + 旋转动画 + 实时日志；旧的失败窗先关掉
        old_dialog = self.launch_dialog
        if old_dialog is not None:
            try:
                old_dialog.close()
            except Exception:  # noqa: BLE001
                pass
        display_name = version_id
        try:
            title_text = self.version_name.cget("text")
            if title_text and title_text != "未选择版本":
                display_name = title_text
        except tk.TclError:
            pass
        if inst and inst.get("name"):
            display_name = inst.get("name")
        self.launch_dialog = LaunchProgressWindow(
            self, title=f"正在启动 {display_name}",
            subtitle=f"Minecraft {launch_version}",
            on_stop=self.stop_game,
            on_closed=self._on_launch_dialog_closed)

        def worker():
            installer = self.make_installer(with_progress=True)
            t_start = time.perf_counter()
            t_java_end = 0.0
            try:
                self.post(self._launch_report, "env",
                          "解析版本与 Java 运行时…", 0.0)
                merged, _jar, _root = launch.resolve_version(
                    self.config_data.game_dir, launch_version)
                component = installer.java_component(merged)
                java = self.config_data.java_options_for(version_id).get("java_path") or ""
                if java and not os.path.exists(java):
                    java = ""
                if not java:
                    def _java_progress(done, total, got, need, name=""):
                        frac = (got / need) if need else (done / max(total, 1))
                        self.post(self._launch_report, "env",
                                  f"准备 Java 运行时 {name}", frac)

                    java = installer.ensure_java(
                        component, progress=_java_progress)
                t_java_end = time.perf_counter()
                self.post(self._launch_stage, "env", "done")

                options = self.config_data.java_options_for(version_id)
                options["java_path"] = java
                if server:
                    options["server"] = server

                active_account = account
                if active_account.get("type") == "msa":
                    expires_at = _safe_int(active_account.get("expires_at"))
                    if expires_at < int(time.time()) + 300:
                        self.post(self._launch_report, "env", "刷新微软账号令牌…")
                        self.post(self.log, "微软令牌过期，正在自动续期…", "muted")
                        client = auth.MicrosoftLogin(
                            self.config_data.data.get("msa_client_id") or "",
                            log=lambda message: self.post(self.log, message, "muted"))
                        active_account = client.refresh(active_account)
                        # 配置的读写都放回主线程，避免和界面上的账号操作抢同一个 dict
                        self.post(self.config_data.set_account, dict(active_account))
                        self.post(self._launch_stage, "env", "done")

                self.post(self._launch_report, "deps", "检查本地依赖库…")

                def _build_stage(key, detail="", fraction=None):
                    self.post(self._launch_report, key, detail, fraction)

                t_build_start = time.perf_counter()
                command, meta = launch.build_command(
                    installer, launch_version, active_account, options,
                    game_directory=game_root,
                    resolved=(merged, _jar, _root),
                    on_stage=_build_stage)
                t_build_end = time.perf_counter()
                self.post(self._launch_stage, "args", "done")

                self.post(self.log, f"启动：{meta['java']}", "muted")
                if inst:
                    self.post(self.log, f"整合包「{inst.get('name')}」游戏目录："
                                        f"{meta['game_directory']}", "muted")
                else:
                    self.post(self.log, f"版本游戏目录：{meta['game_directory']}", "muted")

                self.post(self._launch_report, "spawn", "创建 Java 进程…")
                os.makedirs(os.path.join(game_root, "logs"), exist_ok=True)
                self.game = launch.GameProcess(
                    command, game_root,
                    on_line=lambda line: self.post(self._on_game_line, line),
                    on_exit=lambda code: self.post(self._on_game_exit, code),
                    log_file=os.path.join(game_root, "logs", "latest.log"))
                self.game.start()
                self.post(self._launch_stage, "spawn", "done")
                self.post(self._launch_running)
                self.post(self.set_progress, 1.0, "游戏已启动")
                self.post(self.log, f"Minecraft {launch_version} 已启动，稍等加载。", "ok")
                # 分段耗时：定位「启动慢」是在 Java/账号、依赖校验还是参数组装
                java_cost = max(0.0, t_java_end - t_start)
                build_cost = max(0.0, t_build_end - t_build_start)
                total_cost = time.perf_counter() - t_start
                self.post(self.log,
                          f"启动准备耗时 {total_cost:.1f} 秒"
                          f"（Java/环境 {java_cost:.1f}s，依赖与参数 {build_cost:.1f}s），"
                          f"游戏正在加载。", "muted")
                self.post(self.sound, "start")
                self.post(self._record_play_start, version_id)
                if self.config_data.data.get("close_log_on_launch", True):
                    self.post(self.toggle_log, False)
                    self.post(lambda: self.after(
                        1200, self._maybe_minimize_launch_dialog))
            except Exception as error:  # noqa: BLE001
                self._launch_failed = True
                self.post(self.log, f"启动失败：{error}", "error")
                self.post(self._launch_fail, str(error))
                self.post(self.sound, "error")
            finally:
                self._launch_active = False
                self.busy = False
                self.post(self._after_launch)

        threading.Thread(target=worker, daemon=True).start()

    def _offer_crash_analysis(self) -> None:
        """异常退出后按 PCL 的做法给一条结论，愿意看细节再开对话框。"""
        if self.busy:
            return
        game_dir = self.active_game_dir()

        def worker() -> None:
            result = crash.diagnose(game_dir)
            self.post(report, result)

        def report(result: dict) -> None:
            findings = result.get("findings") or []
            if findings:
                title = i18n.t("crash.rule." + findings[0]["rule"])
                hint = i18n.t("crash.rule.%s.hint" % findings[0]["rule"])
                self.log(i18n.t("crash.log_head", title=title), "error")
                self.log("· " + hint, "warn")
            else:
                self.log(i18n.t("crash.unknown"), "warn")
            if messagebox.askyesno(i18n.t("crash.title"), i18n.t("crash.ask")):
                self.open_crash_dialog()

        threading.Thread(target=worker, daemon=True).start()

    def _on_game_line(self, line: str) -> None:
        # 只要 Java 有输出，就说明进程已经跑起来了（即使这行被折叠），
        # 用来把启动窗的「等待加载」从启动中切换到正在输出日志。
        self._launch_output()
        # 良性堆栈（离线鉴权 401 / 老核显 Vulkan 回退）折叠成友好提示，避免整段红堆栈吓人；
        # 原始输出仍在 latest.log 与 game.raw_lines，崩溃诊断不受影响。
        flt = self._game_log_filter
        if flt is None:
            # 正常启动流程会在首次收到游戏日志时懒建；这里兜底保证任何路径都不丢日志
            flt = launch.GameLogFilter(self.config_data.account.get("type") != "msa")
            self._game_log_filter = flt
        for text, tag in flt.feed(line):
            self.log(text, tag)
            self._launch_log(text, tag)

    def _on_game_exit(self, code: int) -> None:
        raw = list(self.game.raw_lines[-25:]) if self.game else []
        dlg = self._launch_dialog()
        manual_stop = getattr(self, "_stopping_game", False)
        if code == 0 or manual_stop:
            self.log("游戏已退出。", "ok")
            self.set_status("游戏已退出")
            if dlg is not None:
                dlg.succeed("游戏已结束" if manual_stop else "游戏已正常退出")
                try:
                    self.after(2500, dlg.close)
                except tk.TclError:
                    pass
        else:
            self.log(f"游戏异常退出（代码 {code}），下面是 Java 输出，看上面的日志找原因。", "error")
            for line in raw:
                if line.strip():
                    self.log(line, "error")
                    self._launch_log(line, "error")
            self.set_status(f"异常退出 {code}")
            if dlg is not None:
                dlg.restore()
                dlg.fail(f"游戏异常退出（代码 {code}）。"
                         f"可在下方查看/复制日志，或点「崩溃分析」。")
            self.after(600, self._offer_crash_analysis)
        played_version = getattr(self, "play_version", "") or ""
        if played_version:
            self._record_play_end(played_version)
            self.play_version = ""
        self.game = None
        self._game_log_filter = None
        self._stopping_game = False
        self._after_launch()

    def _after_launch(self) -> None:
        self.launch_button.configure(state="normal", text="▶  启动游戏")
        self.install_button.configure(state="normal")
        self.delete_button.configure(state="normal" if self.version_ids else "disabled")
        if self.game and self.game.is_running():
            self.set_status("游戏运行中")
        elif getattr(self, "_launch_failed", False):
            self._launch_failed = False
            self.set_status("启动失败")
        else:
            self.set_progress(0, "就绪")

    def stop_game(self) -> None:
        if self.game and self.game.is_running():
            self._stopping_game = True
            self.log("正在结束游戏进程…", "warn")
            self.game.stop()
        else:
            self.set_status("当前没有运行中的游戏")

    # ------------------------------------------------------------------ 关闭
    def on_close(self) -> None:
        if self.launcher_options().get("confirm_close") and not self.game:
            if not messagebox.askyesno("关闭 MineLight", "确定要关闭启动器吗？"):
                return
        self.collect_settings()
        if self.game and self.game.is_running():
            keep = messagebox.askyesno("游戏还在运行", "要一起结束游戏吗？\n选“否”则只关启动器，游戏继续运行。")
            if keep:
                self.game.stop()
        dropfiles.release(self)
        self.destroy()


def _write_crash(text: str) -> None:
    """把没接住的异常写到 exe 旁边的 crash.log，打包版报错时才查得到原因。"""
    try:
        path = os.path.join(APP_DIR, "crash.log")
        with open(path, "a", encoding="utf-8") as handle:
            handle.write(time.strftime("[%Y-%m-%d %H:%M:%S] ") + text + "\n")
    except OSError:
        pass


def main() -> None:
    def hook(kind, value, tb):
        _write_crash("".join(traceback.format_exception(kind, value, tb)))

    sys.excepthook = hook
    try:
        enable_dpi_awareness()
        app = Launcher()
        app.mainloop()
    except Exception:
        _write_crash(traceback.format_exc())
        raise


if __name__ == "__main__":
    main()
