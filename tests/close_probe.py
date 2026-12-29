import os, sys, json, tempfile, shutil
SRC = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, SRC)
sys.path.insert(0, os.path.join(SRC, "qt"))
W = os.path.join(tempfile.gettempdir(), "close_probe")
shutil.rmtree(W, ignore_errors=True); os.makedirs(W)
os.environ["MINELIGHT_CONFIG"] = os.path.join(W, "config.json")
os.chdir(os.path.dirname(os.path.join(SRC, "qt", "main.py")))

from PySide6.QtWidgets import QApplication, QMessageBox, QPushButton
from PySide6.QtCore import QTimer
app = QApplication.instance() or QApplication([])

import main as M

# 让确认框自动点「先不退出」
boxes = []
def fake_exec(self):
    boxes.append(self.text())
    for b in self.buttons():
        if "先不退出" in b.text():
            self.setResult(0)
            # 关键：让 clickedButton 指向它
            self._fake = b
            return 0
    return 0
M.QMessageBox.exec = fake_exec

win = M.MainWindow()
win.show()
app.processEvents()

out = {}
# 1) 空闲时关闭
win.close()
app.processEvents()
out["空闲关闭_窗口已关"] = not win.isVisible()
out["空闲关闭_没弹框"] = len(boxes) == 0

# 2) 假装在安装，再关
win2 = M.MainWindow()
win2.show()
app.processEvents()
win2._dl_installing = True
before = len(boxes)
win2.close()
app.processEvents()
out["安装中_弹了框"] = len(boxes) > before
out["安装中_文本"] = boxes[-1].replace("\n", " ") if boxes else ""
out["安装中_被拦下"] = win2.isVisible()

win2._dl_installing = False
win.close(); win2.close()
app.processEvents()
print(json.dumps(out, ensure_ascii=False, indent=1))
