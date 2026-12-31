# -*- mode: python ; coding: utf-8 -*-
"""MineLight 打包配置（onedir / onefile 共用一份，靠环境变量切换）。

比直接敲命令行多做的事，一共砍掉约 36 MB 用不到的东西：

1. opengl32sw.dll（19.7 MB）—— Qt 在「没有可用 OpenGL」时的软件渲染回退。
   Qt 6 在 Windows 上走桌面 OpenGL，2012 年之后的显卡基本都有；遇到真没
   驱动装的老机器会起不来，这条写在 README 的「已知限制」里。
2. PIL/_avif（7.5 MB）—— AVIF 解码器。壁纸、封面全是 jpg/png/webp，用不上。
3. PySide6/translations 里除 qtbase_zh_CN.qm 之外的 98 个语种（6.6 MB）——
   界面只用中文标准按钮文案，别的语言是白带的。
4. Qt6Network.dll + QtNetwork.pyd（2.7 MB）—— 代码里一次都没用过 QNetwork，
   所有联网都走后端的 urllib。
5. qtiff.dll（1 MB）—— TIFF 图片插件，没人会拿 TIFF 当壁纸或封面。

用法（在源码根执行）：
  $env:ML_ONEFILE='0'; & $py -m PyInstaller --noconfirm --distpath ./dist_qt --workpath ./build_qt MineLightQt.spec
  $env:ML_ONEFILE='1'; & $py -m PyInstaller --noconfirm --distpath ./dist_portable --workpath ./build_portable MineLightQt.spec
"""
import os

from PyInstaller.utils.hooks import collect_submodules

BASE = os.path.dirname(os.path.abspath(SPEC))
ONEFILE = os.environ.get("ML_ONEFILE", "0") == "1"

a = Analysis(
    [os.path.join(BASE, "qt", "main.py")],
    pathex=[BASE],
    binaries=[],
    datas=[],
    hiddenimports=collect_submodules("minelight"),
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[
        "PySide6.QtNetwork",
        "PySide6.QtWebEngineCore",
        "PySide6.QtWebEngineWidgets",
        "PySide6.QtQml",
        "PySide6.QtQuick",
        "PySide6.QtQuickWidgets",
        "PySide6.QtMultimedia",
        "PySide6.QtCharts",
        "PySide6.Qt3DCore",
        "PIL.AvifImagePlugin",
    ],
    noarchive=False,
    optimize=0,
)

_DROP_BINARIES = {
    "opengl32sw.dll",
    "qt6network.dll",
    "qtnetwork.pyd",
    "qtiff.dll",
}


def _drop_binary(entry):
    leaf = entry[0].replace("\\", "/").lower().rsplit("/", 1)[-1]
    if leaf in _DROP_BINARIES:
        return False
    if leaf.startswith("_avif."):      # PIL/_avif.cp313-win_amd64.pyd
        return False
    return True


def _drop_data(entry):
    name = entry[0].replace("\\", "/").lower()
    if "/translations/" in name or name.startswith("translations/"):
        return name.endswith("qtbase_zh_cn.qm")
    return True


_dropped_b = [b[0] for b in a.binaries if not _drop_binary(b)]
_dropped_d = [d[0] for d in a.datas if not _drop_data(d)]
a.binaries = [b for b in a.binaries if _drop_binary(b)]
a.datas = [d for d in a.datas if _drop_data(d)]
print("[MineLight] 砍掉二进制 %d 个、数据文件 %d 个" % (len(_dropped_b), len(_dropped_d)))

pyz = PYZ(a.pure)

_ICON = os.path.join(BASE, "assets", "mine_light.ico")
_VERSION = os.path.join(BASE, "qt", "version_info.txt")

if ONEFILE:
    exe = EXE(
        pyz,
        a.scripts,
        a.binaries,
        a.datas,
        [],
        name="MineLightQt",
        debug=False,
        bootloader_ignore_signals=False,
        strip=False,
        upx=False,
        console=False,
        disable_windowed_traceback=False,
        icon=_ICON,
        version=_VERSION,
    )
else:
    exe = EXE(
        pyz,
        a.scripts,
        [],
        exclude_binaries=True,
        name="MineLightQt",
        debug=False,
        bootloader_ignore_signals=False,
        strip=False,
        upx=False,
        console=False,
        disable_windowed_traceback=False,
        icon=_ICON,
        version=_VERSION,
    )
    coll = COLLECT(
        exe,
        a.binaries,
        a.datas,
        strip=False,
        upx=False,
        name="MineLightQt",
    )
