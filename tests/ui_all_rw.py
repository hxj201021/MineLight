# -*- coding: utf-8 -*-
"""写操作冒烟（临时 .minecraft，不碰真机目录）：版本设置保存/隔离/恢复、
模组启用禁用、设置页保存、主题热切换、壁纸滑块（旧字符串配置也要不崩）、拖入 jar。"""
import importlib.util
import json
import os
import shutil
import sys
import time
import traceback

SRC = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TMP = os.environ["TEMP"]
sys.path.insert(0, SRC)

root = os.path.join(TMP, "ml_all_rw")
if os.path.isdir(root):
    shutil.rmtree(root, ignore_errors=True)
game_dir = os.path.join(root, ".minecraft")
ver = os.path.join(game_dir, "versions")
os.makedirs(ver)


def mkver(name, body=None, dirs=()):
    base = os.path.join(ver, name)
    os.makedirs(base, exist_ok=True)
    json.dump(body or {"id": name, "type": "release"},
              open(os.path.join(base, name + ".json"), "w", encoding="utf-8"))
    for d in dirs:
        os.makedirs(os.path.join(base, d), exist_ok=True)
    return base


mkver("TestA", {"id": "TestA", "type": "release"}, dirs=("mods",))
mkver("TestPCL", {"id": "TestPCL", "type": "release"}, dirs=("PCL",))
with open(os.path.join(ver, "TestA", "mods", "alpha.jar"), "wb") as fh:
    fh.write(b"PK\x03\x04" + b"\0" * 64)
with open(os.path.join(ver, "TestA", "mods", "beta.jar"), "wb") as fh:
    fh.write(b"PK\x03\x04" + b"\0" * 64)

# wallpaper 故意写成字符串：模拟老 config
cfg = {
    "game_dir": game_dir, "version_id": "TestA", "theme": "light", "ui_scale": 1.0,
    "memory_mb": 4096, "proxy": "", "source": "official", "lang": "zh",
    "wallpaper": r"C:\Windows\Web\Wallpaper\Windows\img0.jpg",
    "close_confirm": False, "sound": False, "game_language": "zh_cn",
}
cfg_path = os.path.join(TMP, "ui_all_rw_cfg.json")
json.dump(cfg, open(cfg_path, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
os.environ["MINELIGHT_CONFIG"] = cfg_path

spec = importlib.util.spec_from_file_location("mlqt", os.path.join(SRC, "qt", "main.py"))
mlqt = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mlqt)

from PySide6.QtWidgets import (QApplication, QDialog, QFileDialog, QInputDialog,
                               QMessageBox)

app = QApplication([])
_no_block = lambda self, *a, **k: 0
mlqt.GlassDialog.exec = _no_block
QDialog.exec = _no_block
QFileDialog.getOpenFileName = staticmethod(lambda *a, **k: ("", ""))
QFileDialog.getOpenFileNames = staticmethod(lambda *a, **k: ([], ""))
QFileDialog.getExistingDirectory = staticmethod(lambda *a, **k: "")
QInputDialog.getText = staticmethod(lambda *a, **k: ("", False))


class FakeMB:
    Yes, No = QMessageBox.Yes, QMessageBox.No
    infos, warns, questions = [], [], []

    @staticmethod
    def information(parent, title, text, *a, **k):
        FakeMB.infos.append((title, text))

    @staticmethod
    def warning(parent, title, text, *a, **k):
        FakeMB.warns.append((title, text))

    @staticmethod
    def critical(parent, title, text, *a, **k):
        FakeMB.warns.append((title, text))

    @staticmethod
    def question(parent, title, text, *a, **k):
        FakeMB.questions.append((title, text))
        return QMessageBox.No


mlqt.QMessageBox = FakeMB
mlqt.MainWindow._ask_delete = lambda self, t, x: (FakeMB.questions.append((t, x)), False)[1]

errors = []
sys.excepthook = lambda t, v, tb: errors.append(
    "".join(traceback.format_exception(t, v, tb)).strip()[-1000:])
steps = []


def step(name, fn):
    e = {"step": name}
    try:
        fn()
        e["ok"] = True
    except Exception as exc:  # noqa: BLE001
        e["ok"] = False
        e["error"] = "%s: %s" % (type(exc).__name__, exc)
        e["trace"] = traceback.format_exc()[-1000:]
    app.processEvents()
    steps.append(e)
    print(("OK   " if e["ok"] else "FAIL ") + name + ("" if e["ok"] else "  <" + e["error"] + ">"))


def save() -> dict:
    return json.load(open(cfg_path, encoding="utf-8"))


win = mlqt.MainWindow()
win.show()
app.processEvents()
out = {}

# ---------- 1) 版本设置页
vp = win.stack.widget(1)
step("versions.refresh", lambda: (win.switch_page("versions"), vp.refresh()))
out["version_rows"] = [r["key"] for r in (vp.rows or [])]
out["picked"] = (vp.current or {}).get("key")
out["iso_initial"] = vp.iso_check.isChecked()

step("versions 填参数", lambda: (
    vp.mem_spin.setValue(2048), vp.w_spin.setValue(1280), vp.h_spin.setValue(720),
    vp.jvm_edit.setText("-XX:+UseG1GC"), vp.game_edit.setText("--fullscreen"),
    vp.note_edit.setText("测试备注")))
step("versions 保存", vp._save)
out["saved_entry"] = save().get("version_settings", {}).get((vp.current or {}).get("launch"))

step("versions 隔离关", lambda: (vp.iso_check.setChecked(False), vp._toggle_iso()))
out["iso_off_cfg"] = save().get("version_settings", {}).get((vp.current or {}).get("launch"))
step("versions 隔离开", lambda: (vp.iso_check.setChecked(True), vp._toggle_iso()))
step("versions 恢复全局", vp._reset)
out["after_reset"] = save().get("version_settings", {}).get((vp.current or {}).get("launch"))
out["status_after_reset"] = vp.meta_label.text()

# PCL 版本：隔离复选框应禁用
step("versions 选 PCL 版本", lambda: vp._on_pick(
    [i for i, r in enumerate(vp.rows) if r["key"] == "TestPCL"][0]))
out["pcl_iso_enabled"] = vp.iso_check.isEnabled()
out["pcl_iso_text"] = vp.iso_label.text()

# ---------- 2) 模组管理（启用/禁用/刷）
win.switch_page("download")
dl = win.stack.widget(2)
step("download manage tab", lambda: dl.show_tab("manage"))
man = dl.tabs.get("manage")
step("manage._load", lambda: man._load())
out["manage_rows"] = getattr(man, "rows", None) if isinstance(getattr(man, "rows", None), list) else "?"
step("manage._toggle 第一行", lambda: man.list.setCurrentRow(0) if hasattr(man, "list") else None)
if hasattr(man, "list") and man.list.count():
    step("manage._toggle 真点", man._toggle)
    out["mods_after_toggle"] = sorted(os.listdir(os.path.join(ver, "TestA", "mods")))
step("manage._open_folder", man._open_folder)

# ---------- 3) 设置页：保存 / 主题 / 缩放 / 壁纸滑块（旧字符串配置）
sp = win.stack.widget(4)
step("settings 打开", lambda: win.switch_page("settings"))
step("settings._save_all", sp._save_all)
out["theme_before"] = save().get("theme")
step("settings 切深色", lambda: sp.theme_combo.setCurrentIndex(1))
app.processEvents()
out["theme_after_dark"] = save().get("theme")
out["dark_th_text"] = mlqt.TH["text"]

# 滑块：config 里的 wallpaper 之前是字符串，这里必须不再崩
step("settings 压暗滑块 20", lambda: sp.dim_slider.setValue(20))
step("settings 虚化滑块 8", lambda: sp.blur_slider.setValue(8))
step("settings 等防抖 250ms", lambda: time.sleep(0.25))
out["wall_after_slider"] = save().get("wallpaper")
out["exceptions_after_slider"] = list(errors)

# 深色下六页仍能切
for page in ("launch", "versions", "download", "online", "settings", "about"):
    step("dark switch " + page, lambda p=page: win.switch_page(p))
step("settings 切浅色", lambda: (
    win.switch_page("settings"), sp.theme_combo.setCurrentIndex(0)))
app.processEvents()
out["theme_back"] = save().get("theme")

# ---------- 4) 拖入 jar（Qt dropEvent 走 handle_dropped）
ext_jar = os.path.join(root, "from_drop.jar")
with open(ext_jar, "wb") as fh:
    fh.write(b"PK\x03\x04" + b"\0" * 128)
step("拖入 jar", lambda: win.handle_dropped([ext_jar]))
out["mods_after_drop"] = sorted(os.listdir(os.path.join(ver, "TestA", "mods")))

# ---------- 5) 快捷操作五个按钮（本轮刚接上的）
win.switch_page("launch")
app.processEvents()
btns = {b.text(): b for b in win.findChildren(type(
    win.findChildren(__import__("PySide6.QtWidgets", fromlist=["QPushButton"]).QPushButton)[0]))
    if b.text() in ("版本设置", "模组管理", "整合包", "游戏目录")}
for name, btn in btns.items():
    step("快捷操作 " + name, btn.click)
    out.setdefault("quick_page", {})[name] = win.stack.currentWidget().__class__.__name__

out["steps"] = steps
out["exceptions"] = errors
out["config"] = save()
json.dump(out, open(os.path.join(TMP, "ui_all_rw.json"), "w", encoding="utf-8"),
          ensure_ascii=False, indent=2)
print("\n失败:", [s for s in steps if not s["ok"]])
print("异常:", errors)

