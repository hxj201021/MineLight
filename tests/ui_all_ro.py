# -*- coding: utf-8 -*-
"""全功能冒烟（只读）：六页全切 + 每页按钮遍历 + 控件遍历 + 下载六 tab。
关键补丁：所有模态对话框（GlassDialog/QDialog/QFileDialog/QMessageBox）一律不阻塞、直接返回，
每一步实时写进度，跑完/卡住都能知道走到哪。"""
import importlib.util
import json
import os
import sys
import traceback

SRC = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TMP = os.environ["TEMP"]
sys.path.insert(0, SRC)

cfg = {
    "game_dir": r"D:\V1.5\.minecraft", "version_id": "26.4.1", "theme": "light",
    "ui_scale": 1.25, "memory_mb": 4096, "proxy": "", "close_confirm": False,
    "launch_anim": True, "game_language": "zh_cn", "wallpaper": "", "lang": "zh",
    "source": "official", "close_log": False, "sound": False,
}
cfg_path = os.path.join(TMP, "ui_all_ro_cfg.json")
json.dump(cfg, open(cfg_path, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
os.environ["MINELIGHT_CONFIG"] = cfg_path

spec = importlib.util.spec_from_file_location("mlqt", os.path.join(SRC, "qt", "main.py"))
mlqt = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mlqt)

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import (QApplication, QCheckBox, QComboBox, QDialog,
                               QDoubleSpinBox, QFileDialog, QInputDialog, QLineEdit,
                               QMessageBox, QPushButton, QRadioButton, QSlider,
                               QSpinBox)

app = QApplication([])

# ---------- 补丁：任何模态都不许阻塞 ----------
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
    "".join(traceback.format_exception(t, v, tb)).strip()[-1200:])

prog = open(os.path.join(TMP, "ui_all_ro_progress.jsonl"), "w", encoding="utf-8")
BLACK = ("启动", "安装", "下载", "删除", "清空", "清除", "卸载", "移除", "结束游戏",
         "测速", "测试", "添加服务器", "扫描", "刷新状态", "换一个", "重装", "更新")
steps = []


def step(name, fn):
    entry = {"step": name}
    try:
        fn()
        entry["ok"] = True
    except Exception as exc:  # noqa: BLE001
        entry["ok"] = False
        entry["error"] = "%s: %s" % (type(exc).__name__, exc)
        entry["trace"] = traceback.format_exc()[-1200:]
    try:
        app.processEvents()
    except Exception:  # noqa: BLE001
        pass
    steps.append(entry)
    prog.write(json.dumps(entry, ensure_ascii=False) + "\n")
    prog.flush()
    print(("OK   " if entry["ok"] else "FAIL ") + name
          + ("" if entry["ok"] else "   <" + entry["error"] + ">"))


QTimer.singleShot(240000, lambda: (prog.close(), os._exit(3)))

win = mlqt.MainWindow()
win.show()
app.processEvents()

pages = ["launch", "versions", "download", "online", "settings", "about"]
out = {"page_names": [win.stack.widget(i).__class__.__name__ for i in range(win.stack.count())],
       "clicked": {}}

for page in pages:
    step("switch:" + page, lambda p=page: win.switch_page(p))
    page_widget = win.stack.currentWidget()
    out[page] = page_widget.__class__.__name__

    clicked = []
    for btn in page_widget.findChildren(QPushButton):
        text = btn.text().replace("\n", " / ").strip() or "<空>"
        if any(word in text for word in BLACK) or btn.isHidden() or not btn.isEnabled():
            continue
        clicked.append(text)
        step("click %s: %s" % (page, text), (lambda b=btn: b.click()))

    for box in page_widget.findChildren(QComboBox):
        if box.count() > 1:
            step("combo %s:→1" % page, lambda b=box: b.setCurrentIndex(1 % b.count()))
    for cb in page_widget.findChildren(QCheckBox):
        step("check %s:%s" % (page, cb.text()[:14]),
             lambda c=cb: c.setChecked(not c.isChecked()))
    for rb in page_widget.findChildren(QRadioButton):
        step("radio %s:%s" % (page, rb.text()[:14]), lambda c=rb: c.setChecked(True))
    for ed in page_widget.findChildren(QLineEdit):
        if ed.isReadOnly() or ed.isHidden():
            continue
        step("edit %s" % page, lambda e=ed: e.setFocus())
    for sp in page_widget.findChildren(QSpinBox) + page_widget.findChildren(QDoubleSpinBox):
        step("spin %s:+1" % page, lambda s=sp: s.setValue(s.value() + 1))
    for sl in page_widget.findChildren(QSlider):
        step("slider %s:mid" % page, lambda s=sl: s.setValue((s.minimum() + s.maximum()) // 2))
    out["clicked"][page] = clicked

dl = win.stack.widget(2)
for key in ("install", "mods", "pack", "packs", "shaders", "manage"):
    step("download tab " + key, lambda k=key: dl.show_tab(k))
    tab = getattr(dl, "tabs", {}).get(key)
    names = []
    if tab is not None:
        for btn in tab.findChildren(QPushButton):
            text = btn.text().replace("\n", " / ").strip()
            if not text or any(word in text for word in BLACK):
                continue
            if btn.isHidden() or not btn.isEnabled():
                continue
            names.append(text)
            step("click dl/%s: %s" % (key, text), (lambda b=btn: b.click()))
    out["clicked"]["download/" + key] = names

step("launch.filter 咒", lambda: win._apply_filter("咒"))
step("launch.filter ''", lambda: win._apply_filter(""))
step("launch.refresh_versions", win.refresh_versions)
step("launch._goto_install", win._goto_install)
step("launch._toggle_log", win._toggle_log)
step("launch._toggle_log 2", win._toggle_log)
step("launch.stop_game", win.stop_game)
step("win._selftest", win._selftest)
step("window maximize", win._toggle_max)
step("window restore", win._toggle_max)

out["steps"] = steps
out["exceptions"] = errors
out["log_tail"] = win.logview.toPlainText().splitlines()[-30:]
out["dialogs"] = {"info": FakeMB.infos[-15:], "warn": FakeMB.warns[-15:],
                  "ask": FakeMB.questions[-10:]}
json.dump(out, open(os.path.join(TMP, "ui_all_ro.json"), "w", encoding="utf-8"),
          ensure_ascii=False, indent=2)
print("\n=== 汇总 ===")
print("steps", len(steps), "failed", sum(1 for s in steps if not s["ok"]),
      "exceptions", len(errors))
prog.close()
