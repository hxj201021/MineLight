# -*- coding: utf-8 -*-
"""联网功能冒烟：版本清单、模组/整合包/资源包/光影四类搜索 + 翻译补料、
整合包本地安装入口、联机页读取与连接失败路径、设置页测速。全部只读，不下载不安装。"""
import importlib.util
import json
import os
import sys
import time
import traceback

SRC = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TMP = os.environ["TEMP"]
sys.path.insert(0, SRC)

cfg = {
    "game_dir": r"D:\V1.5\.minecraft", "version_id": "26.4.1", "theme": "light",
    "ui_scale": 1.25, "memory_mb": 4096, "proxy": "", "source": "official",
    "game_language": "zh_cn", "wallpaper": {"path": "", "dim": 38, "blur": 6},
}
cfg_path = os.path.join(TMP, "ui_all_net_cfg.json")
json.dump(cfg, open(cfg_path, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
os.environ["MINELIGHT_CONFIG"] = cfg_path

spec = importlib.util.spec_from_file_location("mlqt", os.path.join(SRC, "qt", "main.py"))
mlqt = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mlqt)

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication, QDialog, QFileDialog, QInputDialog, QMessageBox

app = QApplication([])
_no_block = lambda self, *a, **k: 0
mlqt.GlassDialog.exec = _no_block
QDialog.exec = _no_block
QFileDialog.getOpenFileName = staticmethod(lambda *a, **k: ("", ""))
QFileDialog.getOpenFileNames = staticmethod(lambda *a, **k: ([], ""))
QInputDialog.getText = staticmethod(lambda *a, **k: ("", False))


class FakeMB:
    Yes, No = QMessageBox.Yes, QMessageBox.No
    infos, warns = [], []

    @staticmethod
    def information(parent, title, text, *a, **k):
        FakeMB.infos.append((title, text))

    @staticmethod
    def warning(parent, title, text, *a, **k):
        FakeMB.warns.append((title, text))

    @staticmethod
    def question(parent, title, text, *a, **k):
        return QMessageBox.No


mlqt.QMessageBox = FakeMB
mlqt.MainWindow._ask_delete = lambda self, t, x: False

errors = []
sys.excepthook = lambda t, v, tb: errors.append(
    "".join(traceback.format_exception(t, v, tb)).strip()[-1200:])

QTimer.singleShot(300000, lambda: os._exit(3))

win = mlqt.MainWindow()
win.show()
app.processEvents()
out = {"errors": errors}


def pump(seconds: float) -> None:
    end = time.time() + seconds
    while time.time() < end:
        app.processEvents()
        time.sleep(0.05)


def wait_until(cond, seconds: float, label: str) -> bool:
    end = time.time() + seconds
    while time.time() < end:
        app.processEvents()
        try:
            if cond():
                return True
        except Exception:  # noqa: BLE001
            pass
        time.sleep(0.1)
    return False


def labels_of(widget) -> list:
    from PySide6.QtWidgets import QLabel
    return [x.text() for x in widget.findChildren(QLabel) if x.text()]


win.switch_page("download")
dl = win.stack.widget(2)

# 1) 版本清单
dl.show_tab("install")
tab = dl.tabs["install"]
ok = wait_until(lambda: bool(tab.rows), 60, "install rows")
out["install"] = {"ok": ok, "rows": len(tab.rows),
                  "head": [r["id"] for r in tab.rows[:5]],
                  "labels": labels_of(tab)[-4:]}
tab.search.setText("26.4")
pump(0.3)
out["install_filter"] = {"visible": tab.list.count(), "count_label": tab.count_label.text()}
tab.search.setText("")

# 2) 四类搜索
for key, word in (("mods", "clumps"), ("pack", "optimized"),
                  ("packs", "faithful"), ("shaders", "complementary")):
    dl.show_tab(key)
    sub = dl.tabs[key]
    sub.search.setText(word)
    sub.go_btn.click()
    got = wait_until(lambda s=sub: bool(getattr(s, "hits", None)), 90, key)
    pump(1.2)          # 给补中文名/图标一点时间
    out[key] = {
        "ok": got,
        "hits": len(getattr(sub, "hits", []) or []),
        "first": [str((getattr(sub, "hits", []) or [{"title": ""}])[0].get("title"))],
        "first_row": sub.list.item(0).text()[:80] if sub.list.count() else "",
        "count_label": sub.count_label.text() if hasattr(sub, "count_label") else "",
        "labels": labels_of(sub)[-3:],
    }

# 3) 联机页：读取 + 一次连接失败路径
win.switch_page("online")
online = win.stack.widget(3)
try:
    online.refresh()
    pump(1.0)
    out["online"] = {"ok": True, "rows": getattr(online, "rows", "?"),
                     "labels": labels_of(online)[-6:]}
except Exception as exc:  # noqa: BLE001
    out["online"] = {"ok": False, "error": str(exc)}

# 用一个肯定不通的地址走一遍 ping（只验证错误处理不崩）
try:
    from minelight import servers
    res = servers.ping("127.0.0.1", "25599", timeout=0.8)
    out["ping_dead"] = res
except Exception as exc:  # noqa: BLE001
    out["ping_dead"] = {"error": "%s: %s" % (type(exc).__name__, exc)}

# 4) 设置页测速
sp = win.stack.widget(4)
win.switch_page("settings")
try:
    sp._speed_test()
    wait_until(lambda: bool(getattr(sp, "speed_result", None)), 40, "speed")
    pump(1.0)
    out["speed"] = labels_of(sp)[-6:]
except Exception as exc:  # noqa: BLE001
    out["speed"] = {"error": str(exc)}

out["log_tail"] = win.logview.toPlainText().splitlines()[-30:]
out["errors"] = errors
out["warn_dialogs"] = FakeMB.warns[-8:]
json.dump(out, open(os.path.join(TMP, "ui_all_net.json"), "w", encoding="utf-8"),
          ensure_ascii=False, indent=2)
print(json.dumps(out, ensure_ascii=False, indent=2)[:6000])
