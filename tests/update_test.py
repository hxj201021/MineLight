# -*- coding: utf-8 -*-
"""远程更新：版本比较、manifest 解析、真实 HTTP 拉取、弹窗触发。

纯逻辑部分不依赖界面；集成部分在 offscreen 下起一个本地 HTTP 服务，
把更新源指过去，验证「有新版本会弹」「同版本不弹」「坏数据不崩」
「跳过这个版本生效」「24 小时节流生效」。弹窗本身被替换成记录函数，
不真的开窗口。

版本号不写死：比对用的「新版本」是当前 APP_VERSION 主号 +1，
所以以后升版本（3.1.0 → 3.2.0、4.0.0…）这份测试不用跟着改。
"""
import importlib.util
import json
import os
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

SRC = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TMP = tempfile.mkdtemp(prefix="mlupd_")
sys.path.insert(0, SRC)
os.environ["MINELIGHT_CONFIG"] = os.path.join(TMP, "cfg.json")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

res = []


def check(name, cond, detail=""):
    res.append({"case": name, "pass": bool(cond), "detail": str(detail)[:300]})


# ---------------------------------------------------------------- 本地更新源
MANIFESTS = {}


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        body = MANIFESTS.get(self.path)
        if body is None:
            self.send_response(404)
            self.end_headers()
            return
        raw = body.encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def log_message(self, *args):
        pass


srv = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
PORT = srv.server_address[1]
threading.Thread(target=srv.serve_forever, daemon=True).start()
BASE = "http://127.0.0.1:%d" % PORT

# ---------------------------------------------------------------- 加载主程序
spec = importlib.util.spec_from_file_location("mlqt", os.path.join(SRC, "qt", "main.py"))
ML = importlib.util.module_from_spec(spec)
sys.modules["mlqt"] = ML
spec.loader.exec_module(ML)

CUR = ML.APP_VERSION
MAJOR = int(str(CUR).split(".")[0] or 0)
NEW = "%d.0.0" % (MAJOR + 1)        # 一定比 CUR 新
OLD = "0.0.1"                        # 一定比 CUR 旧

MANIFESTS["/new.json"] = json.dumps({
    "version": NEW, "url": "https://example.com/MineLight-Setup-%s.exe" % NEW,
    "notes": "修了三个 bug", "date": "2026-01-05T10:00:00", "size": 22904567})
MANIFESTS["/same.json"] = json.dumps({"version": CUR, "url": "https://x/a.exe"})
MANIFESTS["/old.json"] = json.dumps({"version": OLD, "url": "https://x/b.exe"})
MANIFESTS["/bad.json"] = "{oops not json"
MANIFESTS["/nourl.json"] = json.dumps({"version": NEW})
MANIFESTS["/gh.json"] = json.dumps({
    "tag_name": "v" + NEW, "html_url": "https://github.com/x/y/releases/tag/v" + NEW,
    "body": "GitHub 风格", "published_at": "2026-02-01T00:00:00Z"})

# ---------------------------------------------------------------- 纯逻辑
check("_ver_tuple('3.1.0')", ML._ver_tuple("3.1.0") == (3, 1, 0), ML._ver_tuple("3.1.0"))
check("_ver_tuple('v3.1')", ML._ver_tuple("v3.1") == (3, 1, 0), ML._ver_tuple("v3.1"))
check("_ver_tuple('3.1.0-beta2')", ML._ver_tuple("3.1.0-beta2") == (3, 1, 0),
      ML._ver_tuple("3.1.0-beta2"))
check("_ver_tuple('')", ML._ver_tuple("") == (0, 0, 0), ML._ver_tuple(""))
check("newer_than 3.0.0→3.1.0", ML.newer_than("3.0.0", "3.1.0") is True)
check("newer_than 同版本", ML.newer_than("3.0.0", "3.0.0") is False)
check("newer_than 降级", ML.newer_than("3.0.0", "2.9.9") is False)
check("newer_than 四段进位", ML.newer_than("3.0.0", "3.0.0.1") is True)

info = ML.parse_manifest(json.loads(MANIFESTS["/new.json"]))
check("parse_manifest 正常字段",
      info and info["version"] == NEW and info["size"] == 22904567, info)
check("parse_manifest 日期格式化", info and info["date"] == "2026-01-05 10:00:00",
      info and info["date"])
gh = ML.parse_manifest(json.loads(MANIFESTS["/gh.json"]))
check("parse_manifest GitHub 风格",
      gh and gh["version"] == NEW and gh["url"].startswith("https://github.com"), gh)
check("parse_manifest 缺 url → None", ML.parse_manifest({"version": "9.9.9"}) is None)
check("parse_manifest 非 dict → None", ML.parse_manifest("字符串") is None)
check("parse_manifest size 乱值 → 0",
      (ML.parse_manifest({"version": "1", "url": "http://x", "size": "很大"}) or {}).get("size") == 0)

# ---------------------------------------------------------------- 集成（offscreen）
from PySide6.QtWidgets import QApplication

app = QApplication.instance() or QApplication(sys.argv)
win = ML.MainWindow()
win.update_cfg()["enabled"] = False     # 先关掉自动检查，避免 3.5 秒后自己跑
DEFAULT_URLS = list(ML.UPDATE_DEFAULT_URLS)
ML.UPDATE_DEFAULT_URLS = []             # 单源行为先测干净，多源另开几例（见文件末尾）
got = []
win.show_update_dialog = lambda item: got.append(item)


def wait_idle(timeout=10.0):
    end = time.time() + timeout
    while time.time() < end:
        app.processEvents()
        if not win._upd_busy:
            return True
        time.sleep(0.03)
    return False


def logs():
    return win.logview.toPlainText()


def run(path, manual=True):
    """发一次检查。偶发连接被拒就重试，别让一次抖动算成功能坏。"""
    for _ in range(3):
        got.clear()
        win._upd_busy = False
        win.update_cfg()["url"] = BASE + path
        before = len(logs())
        win.check_update(manual=manual)
        time.sleep(0.05)
        wait_idle()
        if "检查更新失败" not in logs()[before:]:
            return
        time.sleep(0.2)


# 服务线程起来和端口开始监听之间有几百毫秒，先探通再测，免得第一次请求撞上 ConnectionRefused
def wait_server(timeout=6.0):
    import urllib.request
    end = time.time() + timeout
    while time.time() < end:
        try:
            with urllib.request.urlopen(BASE + "/new.json", timeout=1) as resp:
                if resp.status == 200:
                    return True
        except Exception:
            time.sleep(0.1)
    return False


check("本地更新源就绪", wait_server(), BASE)

run("/new.json")
check("HTTP 有新版本会弹窗", len(got) == 1 and got[0]["version"] == NEW, got[:1])
check("弹窗带上说明", got and "修了三个 bug" in got[0]["notes"], got[:1])
check("日志记了发现新版本", ("发现新版本 %s" % NEW) in logs())

run("/same.json")
check("同版本不弹", not got)
check("同版本日志提示已是最新", "已是最新版本" in logs())

run("/old.json")
check("更旧的版本不弹", not got)

run("/bad.json")
check("坏 JSON 不崩不弹", not got)
check("坏 JSON 日志有失败原因", "检查更新失败" in logs())

run("/nourl.json")
check("manifest 缺 url 不弹", not got)
check("manifest 缺 url 日志提示看不懂", "看不懂" in logs())

# 跳过这个版本：自动检查不弹，手动仍然弹
win.update_cfg()["skip"] = NEW
win.update_cfg()["last_check"] = 0
run("/new.json", manual=False)
check("自动检查尊重跳过", not got)
run("/new.json", manual=True)
check("手动检查无视跳过", len(got) == 1)

# 24 小时节流：刚查过就别再发请求
win.update_cfg()["skip"] = ""
win.update_cfg()["enabled"] = True
win.update_cfg()["last_check"] = int(time.time())
got.clear()
win._upd_busy = False
win._auto_check_update()
time.sleep(0.3)
app.processEvents()
check("24 小时内自动检查不再发起", not got and not win._upd_busy)

# ---------------------------------------------------------------- 多源兜底
# 真机上配了 CDN + GitHub 两个源：一个连不上不能把另一个拖死，CDN 缓存旧了也要能取到新的。
from minelight import net as MLNET
real_fetch = MLNET.fetch_json


def fake_fetch(mapping):
    def _f(url, retries=1, timeout=8):
        if url not in mapping:
            raise OSError("模拟连不上：%s" % url)
        return json.loads(mapping[url])
    return _f


def run_multi(cfg_url, defaults, mapping):
    got.clear()
    win._upd_busy = False
    ML.UPDATE_DEFAULT_URLS = list(defaults)
    win.update_cfg()["url"] = cfg_url
    win.update_cfg()["skip"] = ""
    MLNET.fetch_json = fake_fetch(mapping)
    try:
        win.check_update(manual=True)
        time.sleep(0.05)
        wait_idle(6.0)
    finally:
        MLNET.fetch_json = real_fetch
    return list(got)


# 配的源连不上 → 用默认源，照样发现新版
r = run_multi("http://bad.example/latest.json",
              [BASE + "/new.json"],
              {BASE + "/new.json": MANIFESTS["/new.json"]})
check("配置源连不上会退到默认源", len(r) == 1 and r[0]["version"] == NEW, r[:1])

# CDN 缓存还是旧版，GitHub 上已经新版 → 取版本号更大的那个
r = run_multi("http://cdn.example/latest.json",
              [BASE + "/new.json"],
              {"http://cdn.example/latest.json": MANIFESTS["/same.json"],
               BASE + "/new.json": MANIFESTS["/new.json"]})
check("CDN 缓存旧版也能取到新版", len(r) == 1 and r[0]["version"] == NEW, r[:1])

# 两个源都坏 → 不弹窗、日志里写明每个源各自的失败原因
got.clear()
win._upd_busy = False
ML.UPDATE_DEFAULT_URLS = ["http://a.example/x.json", "http://b.example/x.json"]
win.update_cfg()["url"] = "http://c.example/x.json"
MLNET.fetch_json = fake_fetch({})
try:
    win.check_update(manual=True)
    time.sleep(0.05)
    wait_idle(6.0)
finally:
    MLNET.fetch_json = real_fetch
check("多源全失败不弹窗", not got)
check("多源全失败日志逐个列原因",
      "检查更新失败" in logs() and "a.example" in logs() and "c.example" in logs())

ML.UPDATE_DEFAULT_URLS = DEFAULT_URLS
win.update_cfg()["url"] = ""

win.close()
srv.shutdown()

passed = sum(1 for r in res if r["pass"])
print(json.dumps(res, ensure_ascii=False, indent=1))
print("\n=== 汇总 ===")
print("当前版本", CUR, "· 测试用的新版本", NEW)
print("用例", len(res), "失败", len(res) - passed)
