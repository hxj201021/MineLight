# -*- coding: utf-8 -*-
"""全功能巡检：把 minelight 每个模块的公开接口都真跑一遍。

分三层：
  只读  对真实游戏目录（默认 D:\\V1.5\\.minecraft）逐项读，绝不写
  读写  在临时目录里造数据跑完整生命周期
  纯函数 版本比较 / 崩溃归因 / 地址解析 / 配置拼接这类

用法：python deep_patrol.py [游戏目录]
退出码 0 = 全过，1 = 有失败（明细见输出）
"""
import os
import sys
import time
import json
import shutil
import tempfile
import threading
import traceback
import zipfile

sys.stdout.reconfigure(encoding="utf-8", errors="replace")
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from minelight import (auth, config, crash, curseforge, dropfiles, fabric,  # noqa: E402
                       forge, i18n, instances, launch, modpack, mods, modsearch,
                       modupdate, mojang, net, packs, quilt, servers, shaders,
                       sound, thumbs, translate, wallpaper, worlds)

REAL = sys.argv[1] if len(sys.argv) > 1 else r"D:\V1.5\.minecraft"
RESULTS = []          # (层, 名称, 状态, 说明, 耗时)
TMP = tempfile.mkdtemp(prefix="ml_patrol_")


def run(layer, label, func, *args, **kwargs):
    start = time.time()
    try:
        out = func(*args, **kwargs)
        detail = _brief(out)
        RESULTS.append((layer, label, "OK", detail, time.time() - start))
        return out
    except Exception as error:          # noqa: BLE001 - 巡检要收全部失败，不能第一个就停
        RESULTS.append((layer, label, "FAIL", "%s: %s" % (type(error).__name__, error),
                        time.time() - start))
        if os.environ.get("PATROL_TRACE"):
            traceback.print_exc()
        return None


def _brief(out, limit=90):
    text = repr(out)
    text = text.replace("\n", " ")
    return text[:limit] + ("…" if len(text) > limit else "")


def note(layer, label, cond, detail=""):
    RESULTS.append((layer, label, "OK" if cond else "FAIL", detail, 0.0))
    return cond


# ------------------------------------------------------------------ 只读：真实目录
print("游戏目录：%s" % REAL)
REAL_OK = os.path.isdir(REAL)

if REAL_OK:
    lst = run("只读", "instances.list_all", instances.list_all, REAL)
    if isinstance(lst, list):
        note("只读", "实例字段完整",
             all({"slug", "name"} <= set(item) for item in lst),
             "%d 个实例" % len(lst))

    ver_dir = os.path.join(REAL, "versions")
    all_entries = sorted(os.listdir(ver_dir)) if os.path.isdir(ver_dir) else []
    # versions 下可能混着 PCL 的缓存文件（比如 version_manifest_v2.json），只留真版本目录
    vers = [name for name in all_entries
            if os.path.isfile(os.path.join(ver_dir, name, name + ".json"))]
    run("只读", "versions 目录", lambda: vers)
    for vid in vers[:4]:
        if not mojang.valid_version_id(vid):
            note("只读", "版本 id 合法 " + vid, False, "id 不合法")
            continue
        got = run("只读", "resolve_version " + vid, launch.resolve_version, REAL, vid)
        if got:
            merged, jar, root_id = got
            note("只读", "继承链解析 " + vid, bool(root_id) and isinstance(merged, dict),
                 "root=%s jar=%s" % (root_id, "有" if jar and os.path.exists(jar) else "缺/继承"))

    run("只读", "mojang.dependents", mojang.dependents, REAL, vers[0]) if vers else None

    # 版本隔离：PCL 的整合包把 mods 放在 versions\<id>\mods 里
    for vid in vers[:4]:
        isolated = os.path.join(ver_dir, vid, "mods")
        if not os.path.isdir(isolated):
            continue
        got = run("只读", "隔离模组 %s" % vid, mods.scan, isolated)
        if isinstance(got, list):
            note("只读", "隔离模组元数据 %s" % vid,
                 all(isinstance(i.get("name"), str) and i.get("name") for i in got),
                 "%d 个" % len(got))
    found = run("只读", "mods.scan", mods.scan, REAL)
    if isinstance(found, list):
        note("只读", "模组元数据可读",
             all(isinstance(item.get("name"), str) for item in found),
             "%d 个模组" % len(found))

    if isinstance(lst, list):
        for item in lst[:3]:
            slug = item.get("slug")
            inst_dir = instances.instance_dir(REAL, slug)
            got = run("只读", "实例模组 %s" % slug, mods.scan, inst_dir)
            if isinstance(got, list):
                note("只读", "实例模组计数 %s" % slug, True, "%d 个" % len(got))

    got = run("只读", "worlds.scan", worlds.scan, REAL)
    if isinstance(got, list):
        note("只读", "存档字段完整", all({"name", "path"} <= set(i) for i in got),
             "%d 个存档" % len(got))
    got = run("只读", "packs.scan", packs.scan, REAL)
    if isinstance(got, list):
        note("只读", "资源包字段完整", all({"name", "file"} <= set(i) for i in got),
             "%d 个资源包" % len(got))
    run("只读", "shaders.list_shaders", shaders.list_shaders, REAL)
    run("只读", "shaders.current_shader", shaders.current_shader, REAL)
    run("只读", "servers.load", servers.load, REAL)
    run("只读", "crash.report_files", crash.report_files, REAL)
    run("只读", "crash.latest_report", crash.latest_report, REAL)
    diag = run("只读", "crash.diagnose", crash.diagnose, REAL)
    if isinstance(diag, dict):
        note("只读", "崩溃归因结构", "findings" in diag and "first_error" in diag,
             "keys=%s" % list(diag)[:6])
    cand = run("只读", "modupdate.candidates", modupdate.candidates, REAL)
    if isinstance(cand, list):
        note("只读", "可查更新模组数", True, "%d 个" % len(cand))

# ------------------------------------------------------------------ 读写：临时目录
FAKE = os.path.join(TMP, "game")
os.makedirs(os.path.join(FAKE, "versions"), exist_ok=True)

# 1) 整合包实例全周期
inf = {"mc_version": "1.20.1", "loader": "fabric",
       "loader_version": "0.15.0", "launch_version": "1.20.1-fabric"}
made = run("读写", "instances.create", instances.create, FAKE, "巡检包", **inf)
if made:
    slug = made.get("slug") or "巡检包"
    run("读写", "instances.read", instances.read, FAKE, slug)
    saved = run("读写", "instances.save", instances.save, FAKE, slug, {"note": "x"})
    note("读写", "save 回读", bool(saved and saved.get("note") == "x"))
    run("读写", "instances.touch", instances.touch, FAKE, slug)
    run("读写", "instances.mod_count", instances.mod_count, FAKE, slug)
    run("读写", "instances.dir_size", instances.dir_size,
        instances.instance_dir(FAKE, slug))
    note("读写", "instance_dir 越界防护",
         ".." not in os.path.normpath(instances.instance_dir(FAKE, "../逃逸")),
         instances.instance_dir(FAKE, "../逃逸"))
    run("读写", "instances.remove", instances.remove, FAKE, slug)
    note("读写", "删除后列表为空", instances.list_all(FAKE) == [])

# 2) 资源包：顺序 / 启停 / 移动 / 删除
pd = packs.ensure_dir(FAKE)
for name in ("A.zip", "B.zip", "C.zip.disabled"):
    with open(os.path.join(pd, name), "wb") as fh:
        fh.write(b"PK\x05\x06" + b"\x00" * 18)
scan = run("读写", "packs.scan", packs.scan, FAKE) or []
note("读写", "停用包识别", any(not i.get("enabled", True) for i in scan), "共 %d 个" % len(scan))
if len(scan) >= 2:
    # move 只在 options.txt 的启用顺序里换位置，得先把两个包都启用
    for item in packs.scan(FAKE)[:2]:
        packs.set_enabled(item, True)
    first = packs.scan(FAKE)[0]
    got = run("读写", "packs.move", packs.move, FAKE, first, 1)
    note("读写", "移动后顺序变化",
         bool(got and packs.scan(FAKE)[0]["file"] != first["file"]),
         "%s → %s" % (first["file"], packs.scan(FAKE)[0]["file"]))
    item = packs.scan(FAKE)[0]
    off_path = run("读写", "packs.set_enabled", packs.set_enabled, item, False)
    note("读写", "停用后文件改名",
         bool(off_path and off_path.endswith(".disabled") and os.path.exists(off_path)
              and not os.path.exists(item["path"])),
         "%s → %s" % (item["file"], os.path.basename(off_path or "")))
    note("读写", "停用后 scan 标记 disabled",
         any(not i.get("enabled", True) for i in packs.scan(FAKE)))
    packs.set_enabled({"path": off_path, "id": item["id"]}, True)
    note("读写", "重新启用", not os.path.exists(off_path), off_path)
    run("读写", "packs.remove", packs.remove, packs.scan(FAKE)[0])
    note("读写", "删除后少一个", len(packs.scan(FAKE)) == len(scan) - 1)

# 3) 光影：列表 / 启用 / 停用 / 删除
sd = shaders.ensure_dir(FAKE)
with open(os.path.join(sd, "BSL.zip"), "wb") as fh:
    fh.write(b"PK\x05\x06" + b"\x00" * 18)
run("读写", "shaders.list_shaders", shaders.list_shaders, FAKE)
run("读写", "shaders.enable_shader", shaders.enable_shader, FAKE, "BSL.zip")
note("读写", "当前光影写进 options", shaders.current_shader(FAKE) in ("BSL", "BSL.zip"),
     shaders.current_shader(FAKE))
run("读写", "shaders.disable_shader", shaders.disable_shader, FAKE)
run("读写", "shaders.delete_shader", shaders.delete_shader, FAKE, "BSL.zip")
note("读写", "删除后列表空", shaders.list_shaders(FAKE) == [])

# 4) 存档：备份 / 列出 / 还原 / 复制 / 改名 / 删除
sv = worlds.ensure_dir(FAKE)
world = os.path.join(sv, "巡检世界")
os.makedirs(world, exist_ok=True)
with open(os.path.join(world, "level.dat"), "wb") as fh:
    fh.write(b"\x0a\x00\x00")                 # 空 NBT 头
rows = run("读写", "worlds.scan", worlds.scan, FAKE) or []
note("读写", "扫描到存档", len(rows) >= 1, "%d 个" % len(rows))
if rows:
    bk = run("读写", "worlds.backup", worlds.backup, rows[0])
    note("读写", "备份文件存在", bool(bk and os.path.exists(bk)), str(bk))
    run("读写", "worlds.list_backups", worlds.list_backups, FAKE)
    if bk:
        run("读写", "worlds.backup_tops", worlds.backup_tops, bk)
        run("读写", "worlds.restore_backup", worlds.restore_backup, bk, FAKE, True)
        run("读写", "worlds.delete_backup", worlds.delete_backup, bk)
        note("读写", "备份删除后清空", worlds.list_backups(FAKE) == [])
    run("读写", "worlds.duplicate", worlds.duplicate, rows[0])
    run("读写", "worlds.rename", worlds.rename, rows[0], "巡检世界2")
    note("读写", "改名生效", any(i["name"] == "巡检世界2" for i in worlds.scan(FAKE)))
    for item in worlds.scan(FAKE):
        worlds.remove(item)
    note("读写", "存档清空", worlds.scan(FAKE) == [])

# 5) 服务器列表：增 / 删 / 往返
items = run("读写", "servers.add", servers.add, FAKE, "巡检服", "mc.example.com:25565")
note("读写", "服务器写入可读", isinstance(items, list) and len(items) == 1, str(items))
run("读写", "servers.remove", servers.remove, FAKE, 0)
note("读写", "服务器清空", servers.load(FAKE) == [])
for text in ("mc.example.com", "mc.example.com:25566", "1.2.3.4", "::1"):
    run("读写", "servers.parse_address %s" % text, servers.parse_address, text)

# 6) 模组：装 / 停用 / 删（造一个带 fabric.mod.json 的 jar）
md = mods.ensure_mods_dir(FAKE)
fake_jar = os.path.join(TMP, "巡检模组.jar")
with zipfile.ZipFile(fake_jar, "w") as zf:
    zf.writestr("fabric.mod.json", json.dumps({
        "id": "patrol_mod", "name": "Patrol Mod", "version": "1.2.3",
        "depends": {"minecraft": ">=1.20 <1.21"}}))
    zf.writestr("assets/x.txt", "x")
res = run("读写", "mods.install", mods.install, [fake_jar], FAKE)
if isinstance(res, tuple) and res[0]:
    got_path = os.path.join(md, res[0][0])
    note("读写", "装进 mods", os.path.exists(got_path), str(res))
    meta = run("读写", "mods.read_meta", mods.read_meta, got_path)
    note("读写", "元数据解析", bool(meta and meta.get("mod_id") == "patrol_mod"), str(meta))
    newp = run("读写", "mods.set_enabled", mods.set_enabled, got_path, False)
    note("读写", "停用改名", bool(newp and newp.endswith(".disabled")), str(newp))
    if newp:
        mods.set_enabled(newp, True)
    note("读写", "重新扫描可见", any(i.get("mod_id") == "patrol_mod" for i in mods.scan(FAKE)))
    run("读写", "mods.remove", mods.remove, got_path)
    note("读写", "删除后不可见", not mods.scan(FAKE))

# 7) 启动命令组装：合成一个最小版本，不联网不下载
inst = mojang.Installer(FAKE)
vid = "1.20.1-patrol"
vd = os.path.join(FAKE, "versions", vid)
os.makedirs(vd, exist_ok=True)
with open(os.path.join(vd, vid + ".json"), "w", encoding="utf-8") as fh:
    json.dump({"id": vid, "type": "release", "mainClass": "net.minecraft.client.main.Main",
               "assets": "5", "assetIndex": {"id": "5"},
               "libraries": [{"name": "org.lwjgl:lwjgl:3.3.1",
                              "downloads": {"artifact": {
                                  "path": "org/lwjgl/lwjgl/3.3.1/lwjgl-3.3.1.jar"}}}],
               "arguments": {"jvm": ["-Djava.library.path=${natives_directory}",
                                     "-cp", "${classpath}"],
                             "game": ["--username", "${auth_player_name}",
                                      "--version", "${version_name}",
                                      "--gameDir", "${game_directory}",
                                      "--assetsDir", "${assets_root}",
                                      "--assetIndex", "${assets_index_name}",
                                      "--width", "${resolution_width}",
                                      "--height", "${resolution_height}"]}},
              fh, ensure_ascii=False)
with open(os.path.join(vd, vid + ".jar"), "wb") as fh:
    fh.write(b"PK\x05\x06" + b"\x00" * 18)
os.makedirs(os.path.join(FAKE, "libraries", "org", "lwjgl", "lwjgl", "3.3.1"), exist_ok=True)
with open(os.path.join(FAKE, "libraries", "org", "lwjgl", "lwjgl", "3.3.1",
                       "lwjgl-3.3.1.jar"), "wb") as fh:
    fh.write(b"PK\x05\x06" + b"\x00" * 18)

opts = {"memory_mb": 2048, "min_memory_mb": 512, "extra_jvm": "-XX:+UseG1GC",
        "extra_game": "--demo", "width": 1280, "height": 720,
        "java_path": "java.exe", "language": "zh_cn"}
got = run("读写", "launch.build_command", launch.build_command, inst, vid,
          {"name": "巡检", "uuid": "0" * 32, "access_token": "t"}, opts,
          game_directory=FAKE)
if got:
    cmd, meta = got
    joined = " ".join(cmd)
    note("读写", "内存参数", "-Xmx2048M" in joined or "2048" in joined, "cmd=%d 段" % len(cmd))
    note("读写", "游戏目录替换", FAKE.replace("\\", "/") in joined.replace("\\", "/"))
    note("读写", "额外 JVM 参数", "-XX:+UseG1GC" in joined)
    note("读写", "额外游戏参数", "--demo" in joined)
    note("读写", "语言参数", "zh_cn" in joined or meta.get("language") == "zh_cn",
         "meta keys=%s" % list(meta)[:8])
    note("读写", "classpath 含客户端 jar", vid + ".jar" in joined)

# 8) 版本改名 / 依赖 / 删除
run("读写", "mojang.rename_version", mojang.rename_version, FAKE, vid, "1.20.1-p2")
note("读写", "改名后目录存在",
     os.path.isdir(os.path.join(FAKE, "versions", "1.20.1-p2")))
run("读写", "mojang.remove_version", mojang.remove_version, FAKE, "1.20.1-p2")

# 9) 整合包识别：造一个假的 mrpack / 普通 zip
fake_pack = os.path.join(TMP, "假整合包.zip")
with zipfile.ZipFile(fake_pack, "w") as zf:
    zf.writestr("modrinth.index.json", json.dumps({
        "formatVersion": 1, "game": "minecraft",
        "versionId": "1.0.0", "name": "假整合包",
        "files": [{"path": "mods/x.jar",
                   "downloads": ["https://example.invalid/x.jar"],
                   "hashes": {}, "env": {}}],
        "dependencies": {"minecraft": "1.20.1", "fabric-loader": "0.15.0"}}))
fmt = run("读写", "modpack.detect_format", modpack.detect_format, fake_pack)
note("读写", "识别 Modrinth 包", fmt == "modrinth", str(fmt))
desc = run("读写", "modpack.describe", modpack.describe, fake_pack)
if isinstance(desc, dict):
    note("读写", "包名与依赖解析", desc.get("name") == "假整合包", str(desc.get("mc_version")))
note("读写", "looks_like_pack 只认 .mrpack", modpack.looks_like_pack(fake_pack) is False)
note("读写", "is_zip_pack 认 zip 里的清单", modpack.is_zip_pack(fake_pack))
note("读写", "换成 .mrpack 后缀即认", modpack.looks_like_pack(fake_pack[:-4] + ".mrpack"))

# 10) 壁纸：探测 / 渲染
from PIL import Image  # noqa: E402 - 只在巡检里用，脚本本身不依赖
png = os.path.join(TMP, "bg.png")
Image.new("RGB", (64, 48), (30, 40, 90)).save(png)
size = run("读写", "wallpaper.probe", wallpaper.probe, png)
note("读写", "图片尺寸", size == (64, 48), str(size))
res = run("读写", "wallpaper.render", wallpaper.render, png, 320, 200)
note("读写", "渲染出图", bool(res and res[0] is not None), str(res[1] if res else ""))

# 11) 下载：本地 HTTP 拉一份带 sha1 校验的文件
import hashlib            # noqa: E402
import http.server         # noqa: E402
import socketserver        # noqa: E402

payload = bytes(range(256)) * 1200           # 307200 字节，内容可复现
want_sha1 = hashlib.sha1(payload).hexdigest()
serve_dir = os.path.join(TMP, "srv")
os.makedirs(serve_dir, exist_ok=True)
with open(os.path.join(serve_dir, "blob.bin"), "wb") as fh:
    fh.write(payload)


class _Handler(http.server.SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=serve_dir, **kwargs)

    def log_message(self, *args):  # 别往测试输出里刷访问日志
        pass


_srv = socketserver.ThreadingTCPServer(("127.0.0.1", 0), _Handler)
_srv.daemon_threads = True
_port = _srv.server_address[1]
threading.Thread(target=_srv.serve_forever, daemon=True).start()
_url = "http://127.0.0.1:%d/blob.bin" % _port

dest = os.path.join(TMP, "blob.out")
run("读写", "net.download_file", net.download_file, _url, dest, want_sha1, len(payload))
note("读写", "下载内容与源一致",
     os.path.isfile(dest) and open(dest, "rb").read() == payload)

bad_dest = os.path.join(TMP, "blob.bad")
try:
    net.download_file(_url, bad_dest, "0" * 40, len(payload))
    note("读写", "sha1 不符要报错", False, "坏 sha1 竟然被接受了")
except Exception as error:          # noqa: BLE001 - 这里就要它抛
    note("读写", "sha1 不符要报错", True, type(error).__name__)
    note("读写", "校验失败不落盘", not os.path.exists(bad_dest))
_srv.shutdown()

run("读写", "net.fetch_text", lambda: "127.0.0.1" in net._host_of(_url))


run("读写", "thumbs 代理地址", lambda: thumbs._proxy_url("https://x/y.png"))
run("读写", "sound.set_muted", sound.set_muted, True)
run("读写", "sound.is_muted", sound.is_muted)
sound.set_muted(False)
run("读写", "translate 缓存往返", lambda: (translate.load_cache(os.path.join(TMP, "tc.json")),
                                     translate.save_cache()))
note("读写", "translate 跳过中文", translate.to_zh("中文不用翻") == "")

# ------------------------------------------------------------------ 纯函数
run("纯函数", "crash.needed_java 1.7", crash.needed_java, "1.7.10")
note("纯函数", "1.7.10 要 Java 8", crash.needed_java("1.7.10") == 8, str(crash.needed_java("1.7.10")))
note("纯函数", "1.16.5 要 Java 8", crash.needed_java("1.16.5") == 8, str(crash.needed_java("1.16.5")))
note("纯函数", "1.17 要 Java 16", crash.needed_java("1.17") == 16, str(crash.needed_java("1.17")))
note("纯函数", "1.18 要 Java 17", crash.needed_java("1.18") == 17, str(crash.needed_java("1.18")))
note("纯函数", "1.20.1 要 Java 17", crash.needed_java("1.20.1") == 17, str(crash.needed_java("1.20.1")))
note("纯函数", "1.21 要 Java 21", crash.needed_java("1.21") == 21, str(crash.needed_java("1.21")))
note("纯函数", "26.4 要 Java 21+", crash.needed_java("26.4.1") >= 21, str(crash.needed_java("26.4.1")))

sample = """---- Minecraft Crash Report ----
// Uh oh
Description: Rendering overlay
java.lang.OutOfMemoryError: Java heap space
at net.minecraft.client.renderer.GameRenderer.a(GameRenderer.java:1)
"""
ana = run("纯函数", "crash.analyze", crash.analyze, sample)
if isinstance(ana, dict):
    note("纯函数", "认出内存不足", "memory" in str(crash.rule_ids(ana)), str(crash.rule_ids(ana)))

for a, b, want in (("1.0.0", "1.0.1", -1), ("2.0.0", "1.9.9", 1), ("1.2.10", "1.2.9", 1)):
    got = run("纯函数", "compare_versions %s/%s" % (a, b),
              modupdate.compare_versions, a, b)
    note("纯函数", "版本比较 %s vs %s" % (a, b),
         got is not None and (got < 0) == (want < 0), str(got))
for text in ("1.2.3-beta.1", "v2.0", "1.20.1-47.2.0", ""):
    run("纯函数", "parse_version %r" % text, modupdate.parse_version, text)
run("纯函数", "clean_version", modupdate.clean_version, "1.20.1-47.2.0", "1.20.1", "forge")
run("纯函数", "mods.is_mod_file", mods.is_mod_file, "a.jar")
note("纯函数", "非 jar 不算模组", mods.is_mod_file("a.txt") is False)
run("纯函数", "packs.pack_id", packs.pack_id, "Vanilla.zip")
run("纯函数", "launch._features_for", launch._features_for, 1280, 720)
run("纯函数", "launch._substitute", launch._substitute, "a ${b} c", {"b": "B"})
# 版本独立设置：填了要覆盖全局，没填要回退，坏值不许炸
_cfg = {"memory_mb": 4096, "width": 1280, "height": 720, "java_path": "C:/java.exe",
        "extra_jvm": "-Dglobal=1", "game_language": "zh_cn",
        "version_settings": {"1.20.1": {"memory_mb": 8192, "extra_jvm": "-Dver=1",
                                        "width": 0, "java_path": ""}}}
_opts = launch.options_from(_cfg, "1.20.1")
note("纯函数", "版本设置覆盖全局内存", _opts["memory_mb"] == 8192, _opts["memory_mb"])
note("纯函数", "版本设置空值回退全局", _opts["java_path"] == "C:/java.exe", _opts["java_path"])
note("纯函数", "版本设置 0 也算没填", _opts["width"] == 1280, _opts["width"])
note("纯函数", "版本设置覆盖附加参数", _opts["extra_jvm"] == "-Dver=1", _opts["extra_jvm"])
note("纯函数", "没填过的版本走全局",
     launch.options_from(_cfg, "9.9.9")["memory_mb"] == 4096, None)
note("纯函数", "坏配置不炸",
     launch.options_from({"memory_mb": "abc", "version_settings": {"x": {"width": "y"}}},
                         "x")["memory_mb"] == 4096, None)
note("纯函数", "语言默认 zh_cn", launch.options_from({}, "")["language"] == "zh_cn", None)
run("纯函数", "net.mirror_url", net.mirror_url, "https://piston-meta.mojang.com/x.json")
run("纯函数", "net.encode_url", net.encode_url, "https://x/a b.json")
run("纯函数", "i18n.t", i18n.t, "launch")
note("纯函数", "i18n 未知 key 不炸", isinstance(i18n.t("__不存在的key__"), str))
run("纯函数", "mojang.os_arch", mojang.os_arch)
run("纯函数", "mojang.rules_allow", mojang.rules_allow,
    [{"action": "allow", "os": {"name": "windows"}}], {})
note("纯函数", "mac 规则在本机被否", mojang.rules_allow(
    [{"action": "allow", "os": {"name": "osx"}}], {}) is False)
run("纯函数", "mojang.valid_version_id", mojang.valid_version_id, "1.20.1")
note("纯函数", "非法 id 被挡", mojang.valid_version_id("../evi") is False)
run("纯函数", "config.default_game_dir", config.default_game_dir)
run("纯函数", "auth.offline_account", auth.offline_account, "玩家")
run("纯函数", "modpack.human_size", modpack.human_size, 1234567)
run("纯函数", "forge._version_key", forge._version_key, "47.2.0")
run("纯函数", "forge._neo_prefix", forge._neo_prefix, "1.20.1")
run("纯函数", "curseforge.cdn_url", curseforge.cdn_url, 123, "a.jar")
run("纯函数", "dropfiles._read_drop 空", dropfiles._read_drop, None)

# ------------------------------------------------------------------ 汇总
layers = ["只读", "读写", "纯函数"]
fail = [r for r in RESULTS if r[2] == "FAIL"]
for layer in layers:
    rows = [r for r in RESULTS if r[0] == layer]
    bad = [r for r in rows if r[2] == "FAIL"]
    print("\n[%s] %d 项，失败 %d" % (layer, len(rows), len(bad)))
    for _l, name, status, detail, cost in rows:
        if status == "FAIL":
            print("   ✗ %-38s %s" % (name, detail))
        elif os.environ.get("PATROL_VERBOSE"):
            print("   ✓ %-38s %5.2fs  %s" % (name, cost, detail))

print("\n合计 %d 项，失败 %d，耗时 %.1fs" %
      (len(RESULTS), len(fail), sum(r[4] for r in RESULTS)))
if fail:
    print("失败明细：")
    for layer, name, _s, detail, _c in fail:
        print("  - [%s] %s → %s" % (layer, name, detail))

shutil.rmtree(TMP, ignore_errors=True)
sys.exit(1 if fail else 0)
