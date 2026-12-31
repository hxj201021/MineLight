# -*- coding: utf-8 -*-
"""版本自检：缺件能不能查出来、能不能补回去。

用一份手搭的最小 .minecraft（一个版本、两条库、两个资源文件、一份日志配置）
配合本地 HTTP 服务，全程不碰真实游戏目录、不联网。
"""
import hashlib
import json
import os
import shutil
import sys
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

SRC = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, SRC)
WORK = os.path.join(tempfile.gettempdir(), "selfcheck_test")
shutil.rmtree(WORK, ignore_errors=True)
os.makedirs(WORK, exist_ok=True)
os.environ.setdefault("MINELIGHT_CONFIG", os.path.join(WORK, "config.json"))

from minelight import mojang, selfcheck  # noqa: E402

res = []


def check(name, cond, detail=""):
    res.append({"case": name, "pass": bool(cond), "detail": str(detail)[:300]})


# ---------------------------------------------------------------- 本地下载源
BLOBS = {}
HITS = []


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        HITS.append(self.path)
        raw = BLOBS.get(self.path)
        if raw is None:
            self.send_response(404)
            self.end_headers()
            return
        self.send_response(200)
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def log_message(self, *args):
        pass


srv = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
BASE = "http://127.0.0.1:%d" % srv.server_address[1]
threading.Thread(target=srv.serve_forever, daemon=True).start()


def blob(path, raw: bytes) -> dict:
    BLOBS[path] = raw
    return {"url": BASE + path, "sha1": hashlib.sha1(raw).hexdigest(), "size": len(raw)}


# ---------------------------------------------------------------- 手搭一个 .minecraft
GD = os.path.join(WORK, ".minecraft")
VER = "1.20.1"
VDIR = os.path.join(GD, "versions", VER)
LIBDIR = os.path.join(GD, "libraries")
OBJDIR = os.path.join(GD, "assets", "objects")
for path in (VDIR, LIBDIR, OBJDIR, os.path.join(GD, "assets", "indexes"),
             os.path.join(GD, "assets", "log_configs")):
    os.makedirs(path, exist_ok=True)

CLIENT = b"PK\x03\x04 fake client jar" + b"x" * 64
A_JAR = b"PK\x03\x04 library a" + b"a" * 32
B_JAR = b"PK\x03\x04 library b" + b"b" * 32
B_NATIVES = b"PK\x03\x04 natives jar" + b"n" * 32
LOG_CONF = b"<Configuration/>"
OBJ1 = b"asset one bytes"
OBJ2 = b"asset two bytes"

client_info = blob("/client.jar", CLIENT)
a_info = blob("/a.jar", A_JAR)
b_info = blob("/b.jar", B_JAR)
natives_info = blob("/b-natives.jar", B_NATIVES)
log_info = blob("/client-1.12.xml", LOG_CONF)
# 官方资源 CDN 的路径就是 /<hash 前两位>/<hash>，没有 /objects 这一段
o1 = blob("/%s/%s" % (hashlib.sha1(OBJ1).hexdigest()[:2],
                      hashlib.sha1(OBJ1).hexdigest()), OBJ1)
o2 = blob("/%s/%s" % (hashlib.sha1(OBJ2).hexdigest()[:2],
                      hashlib.sha1(OBJ2).hexdigest()), OBJ2)
INDEX_BYTES = json.dumps({"objects": {
    "minecraft/sounds/a.ogg": {"hash": hashlib.sha1(OBJ1).hexdigest(), "size": len(OBJ1)},
    "minecraft/textures/b.png": {"hash": hashlib.sha1(OBJ2).hexdigest(), "size": len(OBJ2)},
}}).encode("utf-8")
index_info = blob("/index5.json", INDEX_BYTES)

A_PATH = "org/example/a/1.0/a-1.0.jar"
B_PATH = "org/example/b/2.0/b-2.0-natives.jar"
version_json = {
    "id": VER,
    "clientVersion": VER,
    "type": "release",
    "assets": "5",
    "assetIndex": {"id": "5", "url": index_info["url"],
                   "sha1": index_info["sha1"], "size": index_info["size"]},
    "downloads": {"client": {"url": client_info["url"], "sha1": client_info["sha1"],
                             "size": client_info["size"]}},
    "logging": {"client": {"file": {"id": "client-1.12.xml", "url": log_info["url"],
                                    "sha1": log_info["sha1"], "size": log_info["size"]}}},
    "libraries": [
        {"name": "org.example:a:1.0",
         "downloads": {"artifact": {"path": A_PATH, "url": a_info["url"],
                                    "sha1": a_info["sha1"], "size": a_info["size"]}}},
        {"name": "org.example:b:2.0",
         "natives": {"windows": "natives-windows-${arch}"},
         "downloads": {
             "artifact": {"path": "org/example/b/2.0/b-2.0.jar", "url": b_info["url"],
                          "sha1": b_info["sha1"], "size": b_info["size"]},
             "classifiers": {"natives-windows-64": {
                 "path": B_PATH, "url": natives_info["url"],
                 "sha1": natives_info["sha1"], "size": natives_info["size"]}}}},
        # 这条只在 macOS 上生效，Windows 下不该被算进「应有文件」
        {"name": "org.example:mac-only:1.0",
         "rules": [{"action": "allow", "os": {"name": "osx"}}],
         "downloads": {"artifact": {"path": "org/example/mac/m.jar",
                                    "url": BASE + "/nope.jar", "size": 1}}},
    ],
    "javaVersion": {"component": "java-runtime-gamma"},
}
json_path = os.path.join(VDIR, VER + ".json")


def write_json(path, payload):
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(payload, handle, ensure_ascii=False, indent=1)


write_json(json_path, version_json)
with open(os.path.join(VDIR, VER + ".jar"), "wb") as handle:
    handle.write(CLIENT)
os.makedirs(os.path.join(LIBDIR, "org", "example", "a", "1.0"), exist_ok=True)
with open(os.path.join(LIBDIR, A_PATH.replace("/", os.sep)), "wb") as handle:
    handle.write(A_JAR)
os.makedirs(os.path.join(LIBDIR, "org", "example", "b", "2.0"), exist_ok=True)
with open(os.path.join(LIBDIR, "org", "example", "b", "2.0", "b-2.0.jar"), "wb") as handle:
    handle.write(B_JAR)
with open(os.path.join(GD, "assets", "indexes", "5.json"), "wb") as handle:
    handle.write(INDEX_BYTES)
os.makedirs(os.path.join(OBJDIR, hashlib.sha1(OBJ1).hexdigest()[:2]), exist_ok=True)
with open(os.path.join(OBJDIR, hashlib.sha1(OBJ1).hexdigest()[:2],
                       hashlib.sha1(OBJ1).hexdigest()), "wb") as handle:
    handle.write(OBJ1)
# 假一份 Java 运行时，别让「没装 Java」这条警告搅乱用例
runtime = os.path.join(GD, "runtime", "java-runtime-gamma", mojang.runtime_platform_key(),
                       "bin")
os.makedirs(runtime, exist_ok=True)
open(os.path.join(runtime, "java.exe"), "wb").close()

selfcheck.ASSET_BASE = BASE   # 资源文件本该走官方 CDN，测试里指到本地假源，别真去下
installer = mojang.Installer(GD, source="official", log=lambda message: None,
                             cancel=threading.Event(), on_progress=None)

# ---------------------------------------------------------------- 只读检查
first = selfcheck.check(installer, VER)
kinds = [item["kind"] for item in first["issues"]]
check("自检能跑完不抛异常", isinstance(first, dict) and first["version"] == VER, first.keys())
check("mac-only 的库不算缺件", "library" not in kinds, kinds)
check("客户端 jar 认出来了", first["stats"]["jar"] == len(CLIENT), first["stats"]["jar"])
check("依赖库总数按 rules 过滤后是 2", first["stats"]["libraries"] == 2,
      first["stats"]["libraries"])
check("缺 natives 包能被发现", "natives" in kinds, kinds)
check("缺资源文件能被发现", "asset" in kinds, kinds)
check("资源文件只缺 1 个", first["stats"]["assets_missing"] == 1,
      first["stats"]["assets_missing"])
check("缺日志配置也能报", "log_conf" in kinds, kinds)
check("Java 找到了（假 runtime）", bool(first["stats"]["java"]), first["stats"]["java"])
check("缺 natives 判为不能启动", first["blocking"] is True, kinds)
check("check 全程不下载", not HITS, HITS[:3])
check("修复清单里带齐 url/dest",
      all(task.get("url") and task.get("dest") for task in first["repairs"]),
      len(first["repairs"]))
check("摘要里说了资源文件", any("资源文件" in line for line in
                              selfcheck.summary_lines(first)), None)
check("摘要里提示可修复", any("修复缺失" in line for line in
                            selfcheck.summary_lines(first)), None)

# ---------------------------------------------------------------- 真修复
outcome = selfcheck.repair(first["repairs"], source="official", log=lambda message: None)
check("修复返回成功", outcome.get("ok") is True, outcome)
check("修复确实去下载了", bool(HITS), len(HITS))
second = selfcheck.check(installer, VER)
check("修完资源文件不缺了", second["stats"]["assets_missing"] == 0,
      second["stats"]["assets_missing"])
check("修完 natives 不缺了", second["stats"]["libraries_missing"] == 0,
      second["stats"]["libraries_missing"])
check("修完自检全绿", second["ok"] is True, second["issues"])
check("全绿时摘要说可以直接开",
      any("可以直接开" in line for line in selfcheck.summary_lines(second)), None)

check("空任务清单直接返回成功", selfcheck.repair([]) == {"ok": True, "count": 0}, None)

# ---------------------------------------------------------------- 缺 jar / 坏描述
os.remove(os.path.join(VDIR, VER + ".jar"))
third = selfcheck.check(installer, VER)
check("缺客户端 jar 判为不能启动", third["blocking"] is True,
      [item["kind"] for item in third["issues"]])
check("缺 jar 也给了下载任务",
      any(task["dest"].endswith(VER + ".jar") for task in third["repairs"]), None)
selfcheck.repair([task for task in third["repairs"] if task["dest"].endswith(".jar")],
                 source="official", log=lambda message: None)
check("jar 补回来了", selfcheck.check(installer, VER)["stats"].get("jar") == len(CLIENT), None)

with open(json_path, "w", encoding="utf-8") as handle:
    handle.write("{坏掉的 json")
broken = selfcheck.check(installer, VER)
check("坏版本描述不崩、报 json 错误",
      broken["blocking"] is True and broken["issues"][0]["kind"] == "json",
      broken["issues"][:1])
check("不存在的版本也报得出来", selfcheck.check(installer, "没有这个版本")["blocking"] is True,
      None)
# 把描述写回去，后面的用例还得靠它
with open(json_path, "w", encoding="utf-8") as handle:
    json.dump(version_json, handle, ensure_ascii=False, indent=1)

# ---------------------------------------------------------------- 小工具
check("clientVersion 优先于中文 id",
      selfcheck._mc_of({"clientVersion": "1.21.1", "id": "咒术回战"}, "咒术回战") == "1.21.1",
      None)
check("natives 分类器的 ${arch} 会替换",
      selfcheck._classifier({"natives": {"windows": "natives-windows-${arch}"}})
      in ("natives-windows-64", "natives-windows-32"), None)
iso_dir = os.path.join(GD, "versions", "隔离测试")
os.makedirs(os.path.join(iso_dir, "mods"), exist_ok=True)
check("版本目录里有 mods 就当隔离目录",
      selfcheck._guess_active_dir(GD, "隔离测试") == iso_dir, None)
check("没隔离标记就用根目录",
      selfcheck._guess_active_dir(GD, VER) == GD, None)
check("版本类型认得出 NeoForge",
      selfcheck._loader_of({"id": "x", "mainClass": "cpw.mods.bootstraplauncher.BootstrapLauncher",
                            "inheritsFrom": "neoforge-21.1.0"}, "1.21.1") == "NeoForge", None)
check("版本类型认得出 Fabric",
      selfcheck._loader_of({"id": "fabric-loader-0.16", "mainClass": "net.fabricmc.loader.impl.launch.knot.KnotClient"},
                           "1.20.1") == "Fabric", None)

# 设置里指定了 java 就不该再报「本机没有运行时」
_mine = sys.executable
_by_java = selfcheck.check(installer, VER, java_exe=_mine)
check("指定 java 时认下这个路径",
      _by_java["stats"]["java"] == _mine, _by_java["stats"]["java"])
check("指定 java 时不再报 java 缺件",
      not [x for x in _by_java["issues"] if x["kind"] == "java"],
      [x["text"] for x in _by_java["issues"] if x["kind"] == "java"])
check("指定路径无效时回退去 runtime 里找",
      selfcheck.check(installer, VER, java_exe=os.path.join(GD, "no-such-java.exe"))["stats"]["java"]
      == os.path.join(runtime, "java.exe"), None)

srv.shutdown()
passed = sum(1 for row in res if row["pass"])
print(json.dumps(res, ensure_ascii=False, indent=1))
print("\n=== 汇总 ===")
print("用例", len(res), "失败", len(res) - passed)
sys.exit(0 if passed == len(res) else 1)


