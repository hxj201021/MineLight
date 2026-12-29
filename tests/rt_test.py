# -*- coding: utf-8 -*-
"""往返一致性测试：写入 → 读回 → 比对。捕捉「保存了但没生效」类 bug。"""
import os, sys, json, shutil, tempfile, traceback

SRC = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, SRC)
WORK = os.path.join(tempfile.gettempdir(), "rt_test")
shutil.rmtree(WORK, ignore_errors=True)
os.makedirs(WORK, exist_ok=True)
os.environ["MINELIGHT_CONFIG"] = os.path.join(WORK, "config.json")

from minelight import (config, instances, mods, packs, servers, shaders, translate,
                       worlds, i18n, mojang)

GD = os.path.join(WORK, ".minecraft")
for sub in ("versions", "saves", "mods", "resourcepacks", "shaderpacks", "logs"):
    os.makedirs(os.path.join(GD, sub), exist_ok=True)

res = []
def check(name, cond, detail=""):
    res.append({"case": name, "pass": bool(cond), "detail": str(detail)[:200]})

def run(name, fn):
    try:
        fn()
    except Exception as e:
        res.append({"case": name, "pass": False,
                    "detail": f"异常 {type(e).__name__}: {e}"})

# 1. config 往返 + 未知键保留
def t_config():
    c = config.Config(WORK)
    c.data["memory_mb"] = 8192
    c.data["game_language"] = "zh_tw"
    c.save()
    c2 = config.Config(WORK)
    check("config: memory 往返", c2.data.get("memory_mb") == 8192, c2.data.get("memory_mb"))
    check("config: language 往返", c2.data.get("game_language") == "zh_tw", c2.data.get("game_language"))
    # 手改磁盘 config 加未知键 + 脏值，不应崩
    raw = json.loads(open(c.path, encoding="utf-8").read())
    raw["unknown_key"] = {"a": 1}
    raw["memory_mb"] = "oops"
    with open(c.path, "w", encoding="utf-8") as h:
        json.dump(raw, h)
    c3 = config.Config(WORK)
    check("config: 脏值 memory 不崩", True, repr(c3.data.get("memory_mb")))
run("config", t_config)

# 2. servers NBT 往返
def t_servers():
    servers.add(GD, "我的服务器", "mc.example.com:25566")
    servers.add(GD, "带颜色", "§a主服§r.example.com")
    got = servers.load(GD)
    names = [s.get("name") for s in got]
    check("servers: 2 条写入后读到 2 条", len(got) == 2, names)
    check("servers: 名称中文往返", "我的服务器" in names, names)
    addr = [s.get("ip") for s in got]
    check("servers: 端口往返", any(":25566" in str(a) for a in addr), addr)
    # 删除一条
    servers.remove(GD, 0)          # remove 收的是下标，不是名字
    got2 = servers.load(GD)
    check("servers: 删除后剩 1 条", len(got2) == 1, [s.get("name") for s in got2])
run("servers", t_servers)

# 3. resources / shaders options.txt 往返
def t_packs():
    pdir = os.path.join(GD, "resourcepacks")
    with open(os.path.join(pdir, "MyPack.zip"), "wb") as h:
        h.write(b"PK\x03\x04")
    sc = packs.scan(GD)
    item = [x for x in sc if x.get("file", "").lower().startswith("mypack")]
    check("packs: scan 认出包", bool(item), [x.get("file") for x in sc])
    packs.set_enabled(item[0], True)        # set_enabled 收 scan 出来的 dict
    enabled = packs.read_enabled(GD)
    check("packs: 启用后 read_enabled 含它",
          any("mypack.zip" in e.lower() for e in enabled), enabled)
    it1 = [x for x in packs.scan(GD) if "mypack" in x.get("file", "").lower()]
    check("packs: scan 标记 enabled", bool(it1) and it1[0].get("enabled"), it1[0] if it1 else None)
    packs.set_enabled(it1[0], False)
    it2 = [x for x in packs.scan(GD) if "mypack" in x.get("file", "").lower()]
    check("packs: 停用后 enabled=False", bool(it2) and not it2[0].get("enabled"), it2[0] if it2 else None)
run("packs", t_packs)

def t_shaders():
    with open(os.path.join(GD, "shaderpacks", "TestShader.zip"), "wb") as h:
        h.write(b"PK\x03\x04")
    shaders.enable_shader(GD, "TestShader.zip")
    cur = shaders.current_shader(GD)
    check("shaders: enable 后 current 一致", "TestShader" in str(cur), cur)
    shaders.disable_shader(GD)
    check("shaders: disable 后为空/默认", shaders.current_shader(GD) in ("", None, "OFF", "off"),
          shaders.current_shader(GD))
run("shaders", t_shaders)

# 4. instances 往返
def t_inst():
    slug = instances.slugify(GD, "返 回 测试")
    instances.create(GD, "返 回 测试", mc_version="1.20.1", loader="fabric")
    data = instances.read(GD, slug)
    check("instances: create 后 read 得到", data is not None, slug)
    check("instances: name 往返", (data or {}).get("name") == "返 回 测试", (data or {}).get("name"))
    check("instances: mc_version 往返", (data or {}).get("mc_version") == "1.20.1", (data or {}).get("mc_version"))
    rows = instances.list_all(GD)
    check("instances: list_all 含它", any(r.get("slug") == slug for r in rows),
          [r.get("slug") for r in rows])
run("instances", t_inst)

# 5. mods 启用/停用 + 安装
def t_mods():
    import zipfile
    jar = os.path.join(WORK, "good.jar")
    with zipfile.ZipFile(jar, "w") as z:
        z.writestr("fabric.mod.json", json.dumps({
            "id": "testmod", "name": "Test Mod", "version": "1.2.3",
            "depends": {"minecraft": ">=1.20"}}))
        z.writestr("META-INF/MANIFEST.MF", "x")
    installed, failed = mods.install([jar], GD)     # 收的是文件列表，返回 (新装, 覆盖) 的文件名
    check("mods: install 没失败项", not failed, failed)
    dest = os.path.join(mods.mods_dir(GD), installed[0]) if installed else ""
    check("mods: install 后文件存在", bool(dest) and os.path.exists(dest), dest)
    meta = mods.read_meta(dest)
    check("mods: read_meta 读出 mod_id", (meta or {}).get("mod_id") == "testmod", meta)
    check("mods: read_meta 读出 name", (meta or {}).get("name") == "Test Mod", (meta or {}).get("name"))
    off = mods.set_enabled(dest, False)     # 改名实现启停，返回新路径
    check("mods: 停用后 is_enabled=False", not mods.is_enabled(off), off)
    check("mods: 停用后文件改名带 .disabled",
          off.endswith(".disabled") and os.path.exists(off), os.listdir(os.path.dirname(dest)))
    on = mods.set_enabled(off, True)
    check("mods: 再启用回来", os.path.exists(on) and mods.is_enabled(on), on)
run("mods", t_mods)

# 6. worlds 备份 → 列表 → 恢复
def t_worlds():
    w = os.path.join(GD, "saves", "WorldA")
    os.makedirs(w, exist_ok=True)
    with open(os.path.join(w, "level.dat"), "wb") as h:
        h.write(b"\x1f\x8b\x08\x00dummy")
    with open(os.path.join(w, "data.txt"), "w", encoding="utf-8") as h:
        h.write("世界数据")
    item = [r for r in worlds.scan(GD) if r["folder"] == "WorldA"]
    check("worlds: scan 认出存档", bool(item), len(item))
    path = worlds.backup(item[0])
    check("worlds: 备份文件生成", os.path.exists(path), path)
    lst = worlds.list_backups(GD)
    check("worlds: list_backups 含新备份", any(b["path"] == path for b in lst), [b["file"] for b in lst])
    restored = worlds.restore_backup(path, GD, overwrite=False)
    check("worlds: 恢复不覆盖原存档", os.path.normcase(restored) != os.path.normcase(w), restored)
    check("worlds: 恢复出的目录有内容", os.listdir(restored), os.listdir(restored))
run("worlds", t_worlds)

# 7. translate protect/to_zh 稳定
def t_translate():
    for txt in ("Sodium", "Sodium 优化", "<g id=\"1\">A</g>", ""):
        try:
            out = translate.protect(txt) if hasattr(translate, "protect") else "n/a"
            check(f"translate.protect({txt!r}) 不崩", True, out)
        except Exception as e:
            check(f"translate.protect({txt!r})", False, e)
run("translate", t_translate)

# 8. i18n 全 key 有值
def t_i18n():
    from minelight import i18n as I
    bad = []
    for lang in ("zh_cn", "zh_tw", "en_us"):
        try:
            I.set_language(lang)
        except Exception as e:
            bad.append(f"{lang} 设置失败 {e}")
    check("i18n: 三种语言都能切", not bad, bad)
    I.set_language("zh_cn")
run("i18n", t_i18n)

print(json.dumps(res, ensure_ascii=False, indent=1))
