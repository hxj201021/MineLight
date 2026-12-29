# -*- coding: utf-8 -*-
"""MineLight 后端对抗性冒烟 v2：喂畸形输入，抓真实异常。
真实游戏目录只读；所有写操作都在 %TEMP%\bug_smoke 里。
"""
import os, sys, json, shutil, tempfile, traceback, zipfile

SRC = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, SRC)
WORK = os.path.join(tempfile.gettempdir(), "bug_smoke")
shutil.rmtree(WORK, ignore_errors=True)
os.makedirs(WORK, exist_ok=True)
os.environ["MINELIGHT_CONFIG"] = os.path.join(WORK, "config.json")

from minelight import (auth, config, crash, curseforge, dropfiles, i18n, instances,
                       launch, modpack, mods, modupdate, mojang, net, packs, servers,
                       shaders, translate, wallpaper, worlds)

REAL = r"D:\V1.5\.minecraft"
FAKE = os.path.join(WORK, ".minecraft")
for sub in ("versions", "saves", "mods", "resourcepacks", "shaderpacks"):
    os.makedirs(os.path.join(FAKE, sub), exist_ok=True)

rows = []

def case(name, fn):
    try:
        out = fn()
        rows.append({"case": name, "ok": True, "ret": repr(out)[:150]})
    except Exception as e:
        rows.append({"case": name, "ok": False,
                     "err": f"{type(e).__name__}: {e}",
                     "where": (traceback.format_exc().strip().splitlines() or [""])[-3]})

def case_raises(name, fn, exc=ValueError):
    """期望被拦下：抛对指定异常才算通过。安全校验类的用例必须用它，
    否则「成功拦截」会被 case() 记成失败，久了就分不清真问题。"""
    try:
        out = fn()
    except exc:
        rows.append({"case": name, "ok": True, "blocked": True})
        return
    except Exception as e:
        rows.append({"case": name, "ok": False,
                     "err": f"抛了别的异常 {type(e).__name__}: {e}"})
        return
    rows.append({"case": name, "ok": False, "err": f"没拦下来，返回 {repr(out)[:150]}"})

# ---------- 辅助构造 ----------
def badlevel():
    p = os.path.join(FAKE, "saves", "BadWorld", "level.dat")
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "wb") as h:
        h.write(b"\x00\x01garbage")
    return worlds.read_level_info(p)

def badservers():
    p = servers.servers_path(FAKE)
    with open(p, "wb") as h:
        h.write(b"\x0a\x00\x00garbage")
    return servers.load(FAKE)

def badzip():
    p = os.path.join(WORK, "notazip.zip")
    with open(p, "w", encoding="utf-8") as h:
        h.write("hello")
    return modpack.detect_format(p)

def badjson():
    p = os.path.join(WORK, "bad.json")
    with open(p, "w", encoding="utf-8") as h:
        h.write("{oops")
    return mojang.read_json(p)

def badjar():
    p = os.path.join(WORK, "broken.jar")
    with open(p, "wb") as h:
        h.write(b"not a jar")
    return p

def savefromzip():
    p = os.path.join(WORK, "plain.zip")
    with zipfile.ZipFile(p, "w") as z:
        z.writestr("readme.txt", "hi")
    return modpack.save_from_zip(p, os.path.join(WORK, "packcache"))

def traversal_modpack():
    p = os.path.join(WORK, "evil.zip")
    with zipfile.ZipFile(p, "w") as z:
        z.writestr("overrides/ok.txt", "ok")
        z.writestr("overrides/..\\..\\..\\evil_bs.txt", "BAD")   # 反斜杠越界
        z.writestr("C:/evil_abs.txt", "BAD2")                     # 绝对/盘符
    target = os.path.join(WORK, "extract_me")
    os.makedirs(target, exist_ok=True)
    with zipfile.ZipFile(p) as z:
        modpack._safe_extract(z, "overrides/", target)
    escaped = [x for x in (os.path.join(WORK, "evil_bs.txt"),
                           os.path.join(target, "evil_bs.txt"),
                           "C:/evil_abs.txt") if os.path.exists(x)]
    return {"escaped": escaped, "inside": os.listdir(target)}

def traversal_worlds():
    p = os.path.join(WORK, "evil2.zip")
    with zipfile.ZipFile(p, "w") as z:
        z.writestr("W/ok.txt", "ok")
        z.writestr("W/..\\..\\evil_w.txt", "BAD")
    target = os.path.join(WORK, "extract_w")
    os.makedirs(target, exist_ok=True)
    with zipfile.ZipFile(p) as z:
        worlds._safe_extract(z, target, strip="W")
    return {"files": os.listdir(target),
            "escaped": os.path.exists(os.path.join(WORK, "evil_w.txt"))}

def backup_fake():
    d = os.path.join(FAKE, "saves", "W1")
    os.makedirs(d, exist_ok=True)
    with open(os.path.join(d, "level.dat"), "w", encoding="utf-8") as h:
        h.write("x")
    item = [r for r in worlds.scan(FAKE) if r["folder"] == "W1"]
    if not item:
        return "scan 未列出 W1"
    return worlds.backup(item[0])

def analyze_real():
    p = os.path.join(REAL, "logs", "latest.log")
    if not os.path.exists(p):
        return "无日志"
    with open(p, "r", encoding="utf-8", errors="replace") as h:
        text = h.read()
    return f"{len(crash.analyze(text))} 条"

def inst_roundtrip():
    slug = instances.slugify(FAKE, "测试实例")
    instances.save(FAKE, slug, {"name": "测试实例", "mc_version": "1.20.1"})
    got = instances.read(FAKE, slug)
    return (slug, got.get("name"))

# ---------- A. 纯函数 / 对抗输入 ----------
case("config._as_int('abc')", lambda: config._as_int("abc", 1))
case("config._as_int(None)", lambda: config._as_int(None, 1))
case("config._as_int('')", lambda: config._as_int("", 1))
case("config._as_int(3.9)", lambda: config._as_int(3.9, 1))
case("config._as_int('  12 ')", lambda: config._as_int("  12 ", 1))
case("config._as_int([1,2])", lambda: config._as_int([1, 2], 1))

case("instances.slugify 中文/空格/emoji", lambda: instances.slugify(FAKE, "我的 整合包 🎮 / x"))
case("instances.slugify 全符号", lambda: instances.slugify(FAKE, "///"))
case("instances.slugify 超长", lambda: len(instances.slugify(FAKE, "a" * 400)))
case("instances.slugify 全是点", lambda: instances.slugify(FAKE, "...."))
case_raises("instances._safe_instance_dir 拦住穿越", lambda: instances._safe_instance_dir(FAKE, "../.."))

case("mojang.valid_version_id 恶意名", lambda: mojang.valid_version_id("../../etc"))
case("mojang.valid_version_id 空", lambda: mojang.valid_version_id(""))
case("mojang.rules_allow 缺键", lambda: mojang.rules_allow([{"action": "allow"}], {}))
case_raises("mojang.read_json 坏 JSON 抛错不吞", badjson, json.JSONDecodeError)

case("net.encode_url 中文空格", lambda: net.encode_url("https://x.com/a b/中文.jar"))
case("net.encode_url 已编码", lambda: net.encode_url("https://x.com/a%20b.jar"))
case("net.encode_url 非法", lambda: net.encode_url("not a url ::"))
case("net._is_mirror", lambda: net._is_mirror("https://bmclapi2.bangbang93.com/x"))

case("modupdate.parse_version 垃圾", lambda: modupdate.parse_version("not-a-version"))
case("modupdate.parse_version '1.20.1-forge'", lambda: modupdate.parse_version("1.20.1-forge"))
case("modupdate.compare_versions 空", lambda: modupdate.compare_versions("", "1.0"))
case("modupdate.clean_version 复合", lambda: modupdate.clean_version("[1.2.3] beta+2"))

case("translate._tidy 标签", lambda: translate._tidy('<g id="1070">★</g>Foo'))
case("translate._tidy None", lambda: translate._tidy(None))
case("translate._looks_english 中文", lambda: translate._looks_english("中文模组"))
case("translate._looks_english 混合", lambda: translate._looks_english("Sodium 优化"))

case("i18n.t 未知 key", lambda: i18n.t("no_such_key_xyz"))
case("i18n.set_language 乱值", lambda: i18n.set_language("klingon"))
case("i18n.label_of 未知", lambda: i18n.label_of("weird-kind"))

case("dropfiles 公开 API 齐全", lambda: callable(dropfiles.accept) and callable(dropfiles.release))

case("worlds.read_level_info 坏文件", badlevel)
case("worlds.read_level_info 不存在", lambda: worlds.read_level_info(os.path.join(FAKE, "saves", "nope", "level.dat")))
case("worlds.scan 非存档目录", lambda: len(worlds.scan(os.path.join(WORK, "nodir"))))

case("servers.load 坏 NBT", badservers)
case("servers.parse_address 无端口", lambda: servers.parse_address("mc.example.com"))
case("servers.parse_address 带颜色符", lambda: servers.parse_address("§aHost§r:25565"))
case("servers.parse_address 垃圾", lambda: servers.parse_address(""))

case("packs.scan 空目录", lambda: len(packs.scan(FAKE)))
case("shaders.list_shaders 空", lambda: len(shaders.list_shaders(FAKE)))
case_raises("shaders._safe_name 拦住穿越", lambda: shaders._safe_name("../../evil"))

case("modpack.detect_format 非 zip", badzip)
case("modpack.looks_like_pack 非 zip", lambda: modpack.looks_like_pack(os.path.join(WORK, "notazip.zip")))
case("modpack.human_size 0/负数", lambda: (modpack.human_size(0), modpack.human_size(-1)))
case("modpack.save_from_zip 非包", savefromzip)
case("modpack._safe_extract 反斜杠穿越", traversal_modpack)
case_raises("worlds._safe_extract 拦住反斜杠穿越", traversal_worlds)

case("launch._substitute None 值", lambda: launch._substitute("${a}", {"a": None}))
case("launch._substitute 含 $ 反斜杠", lambda: launch._substitute("${a}", {"a": "x$1\\2"}))
case("launch._supports_language_arg 空 json", lambda: launch._supports_language_arg({}, "1.20.1"))

# ---------- B. 真实目录只读 ----------
if os.path.isdir(REAL):
    case("[真机] instances.list_all", lambda: [r.get("folder") for r in instances.list_all(REAL)])
    case("[真机] worlds.scan", lambda: len(worlds.scan(REAL)))
    case("[真机] packs.scan", lambda: len(packs.scan(REAL)))
    case("[真机] shaders.list_shaders", lambda: len(shaders.list_shaders(REAL)))
    case("[真机] mojang.is_installed 26.3", lambda: mojang.Installer(REAL, log=lambda *a, **k: None).is_installed("26.3"))
    case("[真机] servers.load", lambda: len(servers.load(REAL)))
    case("[真机] crash.latest_report", lambda: bool(crash.latest_report(REAL)))
    case("[真机] crash.analyze 真实日志", analyze_real)
    case("[真机] mods.scan 全部版本", lambda: len(mods.scan(os.path.join(REAL, "versions"))))

# ---------- C. 临时目录写操作 ----------
case("instances.save/read 往返", inst_roundtrip)
case("instances.create 中文名", lambda: instances.create(FAKE, "中文 名字", mc_version="1.20.1"))
case("instances.create 重名", lambda: instances.create(FAKE, "中文 名字", mc_version="1.20.1"))
case("instances.create 空名", lambda: instances.create(FAKE, "", mc_version="1.20.1"))
case("instances.remove 刚建的", lambda: instances.remove(FAKE, instances.slugify(FAKE, "中文 名字")))

case("worlds.backup 假存档", backup_fake)
case("mods.install 坏 jar", lambda: mods.install(badjar(), FAKE))
case("mods.read_meta 坏 jar", lambda: mods.read_meta(badjar()))

print(json.dumps(rows, ensure_ascii=False, indent=1))
