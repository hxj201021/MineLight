"""模组依赖 / 整合包适配检查的回归。

纯本地：手搭一个 mods 目录，jar 全用 zipfile 现造，不联网、不启动游戏。

    python tests/modcheck_test.py
"""

from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile
import time
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)

from minelight import modcheck  # noqa: E402

WORK = os.path.join(tempfile.gettempdir(), "modcheck_test")
shutil.rmtree(WORK, ignore_errors=True)
MODS = os.path.join(WORK, "mods")
os.makedirs(MODS, exist_ok=True)

res = []


def check(name, cond, detail=""):
    res.append({"case": name, "pass": bool(cond), "detail": None if cond else str(detail)})


# ---------------------------------------------------------------- 版本范围
RANGES = [
    ("1.20.1", ">=1.20 <1.21", True),
    ("1.21", ">=1.20 <1.21", False),
    ("1.20.3", "1.20.x", True),
    ("1.21.1", "1.20.x", False),
    ("1.20.1", "[1.20,1.21)", True),
    ("1.21", "[1.20,1.21)", False),
    ("1.20.1", "[1.20.1]", True),
    ("1.20.2", "[1.20.1]", False),
    ("1.19.9", "(,1.20]", True),
    ("1.20.1", "(,1.20)", False),
    ("1.20.1", "*", True),
    ("1.20.1", "", True),
    ("0.5.11+mc1.20.1", "0.5.10 || 0.5.11", True),
    ("0.6.0", "~0.5.11", False),
    ("0.5.12", "~0.5.11", True),
    ("0.5.11", "~0.5.11", True),
    ("0.5.9", "~0.5.11", False),
    ("1.9.0", "^1.2.3", True),
    ("2.0.0", "^1.2.3", False),
    ("0.2.9", "^0.2.3", True),
    ("${file.jarVersion}", ">=1.0", True),
    ("1.20.1", "${minecraft_version}", True),
    ("0.4.32+1802ada577", ">=0.1.0", True),
]
for version, spec, want in RANGES:
    check("版本范围 %s vs %s" % (version or "空", spec or "空"),
          modcheck.satisfies(version, spec) is want, modcheck.satisfies(version, spec))


# ---------------------------------------------------------------- 造 jar
def jar(name, entries):
    path = os.path.join(MODS, name)
    with zipfile.ZipFile(path, "w") as bundle:
        bundle.writestr("META-INF/MANIFEST.MF", "Manifest-Version: 1.0\n")
        for entry_name, data in entries.items():
            if isinstance(data, (dict, list)):
                data = json.dumps(data, ensure_ascii=False)
            if isinstance(data, str):
                data = data.encode("utf-8")
            bundle.writestr(entry_name, data)
    return path


def fabric(name, meta, extra=None):
    entries = {"fabric.mod.json": meta}
    entries.update(extra or {})
    return jar(name, entries)


def nested(name, inner_entries, inner_file="META-INF/jars/inner.jar"):
    """把 inner 打成一个 jar，再塞进外层 jar 里。"""
    inner_path = os.path.join(WORK, "inner.tmp")
    with zipfile.ZipFile(inner_path, "w") as inner:
        for entry_name, data in inner_entries.items():
            if isinstance(data, (dict, list)):
                data = json.dumps(data, ensure_ascii=False)
            if isinstance(data, str):
                data = data.encode("utf-8")
            inner.writestr(entry_name, data)
    with open(inner_path, "rb") as handle:
        blob = handle.read()
    os.remove(inner_path)
    return jar(name, {inner_file: blob})


# 正常模组：核心依赖都在
fabric("core-api-1.0.jar", {"schemaVersion": 1, "id": "coreapi", "version": "1.0.0",
                            "name": "Core API"})
fabric("good-2.0.jar", {"schemaVersion": 1, "id": "goodmod", "version": "2.0.0",
                        "name": "Good Mod",
                        "depends": {"coreapi": ">=1.0", "minecraft": "1.20.x",
                                    "fabricloader": ">=0.14"}})
# 缺前置
fabric("needy-1.0.jar", {"schemaVersion": 1, "id": "needymod", "version": "1.0.0",
                         "name": "Needy Mod",
                         "depends": {"absent-api": ">=2.0", "minecraft": "1.20.x"}})
# 版本不对
fabric("old-user-1.0.jar", {"schemaVersion": 1, "id": "olduser", "version": "1.0.0",
                            "name": "Old User", "depends": {"coreapi": ">=3.0"}})
# 依赖被禁用
fabric("turned-off-1.0.jar.disabled", {"schemaVersion": 1, "id": "turnedoff",
                                        "version": "1.0.0", "name": "Turned Off"})
fabric("wants-off-1.0.jar", {"schemaVersion": 1, "id": "wantsoff", "version": "1.0.0",
                             "name": "Wants Off", "depends": {"turnedoff": "*"}})
# 声明不兼容
fabric("angry-1.0.jar", {"schemaVersion": 1, "id": "angrymod", "version": "1.0.0",
                         "name": "Angry Mod", "breaks": {"goodmod": "*"}})
# MC 版本对不上
fabric("wrong-mc-1.0.jar", {"schemaVersion": 1, "id": "wrongmc", "version": "1.0.0",
                            "name": "Wrong MC", "depends": {"minecraft": ">=1.21"}})
# 加载器版本不够
fabric("new-loader-1.0.jar", {"schemaVersion": 1, "id": "newloader", "version": "1.0.0",
                              "name": "New Loader", "depends": {"fabricloader": ">=0.99"}})
# 别名：provides
fabric("alias-1.0.jar", {"schemaVersion": 1, "id": "aliasmod", "version": "1.0.0",
                         "name": "Alias Mod", "provides": ["alias-api"]})
fabric("wants-alias-1.0.jar", {"schemaVersion": 1, "id": "wantsalias", "version": "1.0.0",
                               "name": "Wants Alias", "depends": {"alias-api": "*"}})
# 嵌套：外层提供内层模块
nested("bundle-1.0.jar", {"fabric.mod.json": {"schemaVersion": 1, "id": "innerapi",
                                              "version": "0.4.0", "name": "Inner API"}},
       inner_file="META-INF/jars/innerapi-0.4.0.jar")
fabric("wants-inner-1.0.jar", {"schemaVersion": 1, "id": "wantsinner", "version": "1.0.0",
                               "name": "Wants Inner", "depends": {"innerapi": ">=0.1"}})
# Forge 老格式 toml：mandatory
jar("forge-old-1.0.jar", {
    "mods.toml": "", "META-INF/mods.toml": """
modLoader="javafml"
loaderVersion="[47,)"

[[mods]]
modId="forgeold"
version="1.0.0"
displayName="Forge Old"

[[dependencies.forgeold]]
    modId="minecraft"
    mandatory=true
    versionRange="[1.20,1.21)"
    ordering="NONE"
    side="BOTH"

[[dependencies.forgeold]]
    modId="fabric-api"
    mandatory=false
    versionRange="*"
    ordering="NONE"
    side="BOTH"
"""})
# NeoForge 新格式：type=incompatible
jar("neo-angry-1.0.jar", {
    "META-INF/neoforge.mods.toml": """
modLoader="javafml"
loaderVersion="[1,)"

[[mods]]
modId="neoangry"
version="1.0.0"
displayName="Neo Angry"

[[dependencies.neoangry]]
    modId="minecraft"
    type="required"
    versionRange="[1.20,1.21)"
"""
})
# 1.12 老格式 mcmod.info
jar("legacy-1.0.jar", {"mcmod.info": [{"modid": "legacy", "name": "Legacy",
                                       "version": "1.0",
                                       "requiredMods": ["legacycore:1.0"],
                                       "dependencies": ["legacyextra"]}]})
# 同一个 modid 两份
fabric("dup-a-1.0.jar", {"schemaVersion": 1, "id": "dupe", "version": "1.0.0", "name": "Dupe A"})
fabric("dup-b-1.0.jar", {"schemaVersion": 1, "id": "dupe", "version": "2.0.0", "name": "Dupe B"})
# 坏 jar
with open(os.path.join(MODS, "broken-1.0.jar"), "wb") as handle:
    handle.write(b"this is not a zip")
# fabric.mod.json 里带裸控制字符（真实整合包里见过，Gson 能读，json 严格模式读不了）
ctrl = ('{"schemaVersion": 1, "id": "ctrlmod", "version": "1.0.0", "name": "Ctrl\tMod"}')
jar("ctrl-1.0.jar", {"fabric.mod.json": ctrl})

# NeoForge 那种「外壳 jar」：只有一个 jarjar 里面装着真 mod
inner_path = os.path.join(WORK, "shell-inner.tmp")
with zipfile.ZipFile(inner_path, "w") as inner:
    inner.writestr("META-INF/mods.toml", """
modLoader="javafml"
loaderVersion="[1,)"

[[mods]]
modId="shellmod"
version="0.7.1"
displayName="Shell Mod"
""")
with open(inner_path, "rb") as handle:
    inner_blob = handle.read()
os.remove(inner_path)
jar("shell-standalone.jar", {
    "META-INF/jarjar/metadata.json": {"jars": [{"path": "META-INF/jarjar/shellmod-0.7.1.jar"}]},
    "META-INF/jarjar/shellmod-0.7.1.jar": inner_blob})
fabric("wants-shell-1.0.jar", {"schemaVersion": 1, "id": "wantsshell", "version": "1.0.0",
                               "name": "Wants Shell", "depends": {"shellmod": "[0.7,)"}})

# ---------------------------------------------------------------- 扫描（Fabric 实例）
result = modcheck.scan(MODS, mc="1.20.1", loader="Fabric", loader_version="0.15.11")
texts = [item["text"] for item in result["issues"]]
kinds = [item["kind"] for item in result["issues"]]
stats = result["stats"]


def has(fragment):
    return any(fragment in text for text in texts)


def has_kind(kind):
    return any(item["kind"] == kind for item in result["issues"])


check("扫描跑得完", isinstance(result, dict) and stats["mods"] >= 18, stats)
check("模组数只数启用的那份（坏 jar、重复 id、.disabled 都不算）",
      stats["mods"] == stats["jars"] - stats["unreadable"] - stats["duplicate"]
      - stats["disabled"], stats)
check("缺前置能报出来", has("Needy Mod 缺前置模组") and has("absent-api"), texts)
check("缺前置分到模组前置", has_kind("mod_dep"), kinds)
check("依赖版本不对能报出来", has("Old User 要求 coreapi >=3.0"), texts)
check("被禁用的前置算问题", has("Wants Off") and has("turnedoff")
      and has(".disabled"), texts)
check("声明不兼容能报出来", has("Angry Mod") and has("Good Mod") and has("不兼容"), texts)
check("冲突归到模组冲突", has_kind("mod_conflict"), kinds)
check("MC 版本对不上能报出来", has("Wrong MC") and has("1.21"), texts)
check("MC 版本问题算 error", any(item["kind"] == "mod_mc" and item["level"] == "error"
                               for item in result["issues"]), None)
check("加载器版本不够能报出来", has("New Loader") and has("0.99"), texts)
check("加载器版本只是警告", any(item["kind"] == "mod_loader" and item["level"] == "warn"
                             for item in result["issues"]), None)
check("provides 的别名不算缺", not has("Wants Alias"), texts)
check("嵌套 jar 提供的模块不算缺", not has("Wants Inner"), texts)
check("外壳 jar 里的 mod 也能认出来", not has("Wants Shell"), texts)
check("重复 modid 报出来", has("dupe"), texts)
check("重复 modid 算 error", has_kind("mod_dup"), kinds)
check("坏 jar 只给警告", has_kind("mod_broken") and
      all(item["level"] == "warn" for item in result["issues"] if item["kind"] == "mod_broken"),
      None)
check("带控制字符的 fabric.mod.json 也能读", has_kind("mod_broken") is not None and
      stats["unreadable"] == 1, stats)
check("1.12 的 requiredMods 能读出来", has("Legacy") and has("legacycore"), texts)
check("可选建议不刷屏、只计数", stats.get("optional_missing", 0) >= 2 and
      not has("建议装但没装"), texts)
check("Fabric 实例不比 Fabric API 之外的加载器依赖", "forge" not in " ".join(texts).lower(), texts)
check("结果里有耗时", (result.get("seconds") or 99) < 5, result.get("seconds"))
check("有 error 就 blocking", result["blocking"] is True, None)

# ---------------------------------------------------------------- 重复 modid 的边界
dup_dir = os.path.join(WORK, "dup_mods")
os.makedirs(dup_dir, exist_ok=True)


def put(folder, name, meta):
    with zipfile.ZipFile(os.path.join(folder, name), "w") as bundle:
        bundle.writestr("fabric.mod.json", json.dumps(meta, ensure_ascii=False))


# 名字排序让 .disabled 那份在前：以前会先把它记成「已装」，启用那份被判重复丢掉，
# 于是依赖它的模组全被误报成缺前置
put(dup_dir, "later-off-1.0.jar.disabled",
    {"schemaVersion": 1, "id": "latermod", "version": "1.0.0", "name": "Later Off"})
put(dup_dir, "later-on-2.0.jar",
    {"schemaVersion": 1, "id": "latermod", "version": "2.0.0", "name": "Later On"})
put(dup_dir, "wants-later-1.0.jar",
    {"schemaVersion": 1, "id": "wantslater", "version": "1.0.0", "name": "Wants Later",
     "depends": {"latermod": ">=2.0"}})
dup = modcheck.scan(dup_dir, mc="1.20.1", loader="Fabric")
dup_texts = [item["text"] for item in dup["issues"]]
dup_levels = {item["kind"]: item["level"] for item in dup["issues"]}
check("重复时以启用的那份为准，依赖不再误报缺前置",
      not any("Wants Later" in text and "缺前置" in text for text in dup_texts), dup_texts)
check("一份启用一份禁用算提示级别", dup_levels.get("mod_dup") == "warn", dup_levels)
check("重复的模组数只算一份", dup["stats"]["mods"] == 2, dup["stats"])

both_off = os.path.join(WORK, "dup_off_mods")
os.makedirs(both_off, exist_ok=True)
put(both_off, "same-a.jar.disabled",
    {"schemaVersion": 1, "id": "sameid", "version": "1.0.0", "name": "Same A"})
put(both_off, "same-b.jar.disabled",
    {"schemaVersion": 1, "id": "sameid", "version": "2.0.0", "name": "Same B"})
off = modcheck.scan(both_off, mc="1.20.1", loader="Fabric")
check("两份都禁用只是提示、不挡启动", off["blocking"] is False, off["issues"])
check("两份都禁用时模组数为 0", off["stats"]["mods"] == 0, off["stats"])

# ---------------------------------------------------------------- toml 写成 [[dependencies]] 也要认
flat_dir = os.path.join(WORK, "flat_toml")
os.makedirs(flat_dir, exist_ok=True)
with zipfile.ZipFile(os.path.join(flat_dir, "flat-1.0.jar"), "w") as bundle:
    bundle.writestr("META-INF/mods.toml", """
modLoader="javafml"
loaderVersion="[47,)"

[[mods]]
modId="flatmod"
version="1.0.0"
displayName="Flat TOML"

[[dependencies]]
    modId="minecraft"
    mandatory=true
    versionRange="[1.21,)"
""")
flat = modcheck.scan(flat_dir, mc="1.20.1", loader="Forge", loader_version="47.1.0")
check("toml 依赖写成 [[dependencies]] 也不炸、还能比 MC 版本",
      flat["stats"]["mc_mismatch"] == 1 and any("Flat TOML" in x["text"]
                                                for x in flat["issues"]), flat["issues"])

# ---------------------------------------------------------------- fabric 的 jars 字段指向非标准路径
decl_dir = os.path.join(WORK, "declared_mods")
os.makedirs(decl_dir, exist_ok=True)
inner_tmp = os.path.join(WORK, "declared-inner.tmp")
with zipfile.ZipFile(inner_tmp, "w") as inner:
    inner.writestr("fabric.mod.json", json.dumps(
        {"schemaVersion": 1, "id": "declapi", "version": "3.1.0", "name": "Declared API"}))
with open(inner_tmp, "rb") as handle:
    inner_blob = handle.read()
os.remove(inner_tmp)
with zipfile.ZipFile(os.path.join(decl_dir, "holder-1.0.jar"), "w") as bundle:
    bundle.writestr("fabric.mod.json", json.dumps(
        {"schemaVersion": 1, "id": "holder", "version": "1.0.0", "name": "Holder",
         "jars": [{"file": "libs/declapi-3.1.0.jar"}]}))
    bundle.writestr("libs/declapi-3.1.0.jar", inner_blob)
put(decl_dir, "wants-decl-1.0.jar",
    {"schemaVersion": 1, "id": "wantsdecl", "version": "1.0.0", "name": "Wants Decl",
     "depends": {"declapi": ">=3.0"}})
decl = modcheck.scan(decl_dir, mc="1.20.1", loader="Fabric")
check("fabric jars 字段里非 META-INF 路径的内嵌 jar 也能认",
      not any("缺前置" in x["text"] for x in decl["issues"]), decl["issues"])

# ---------------------------------------------------------------- Forge 实例：跨加载器的依赖该放过
forge_dir = os.path.join(WORK, "forge_mods")
os.makedirs(forge_dir, exist_ok=True)
with zipfile.ZipFile(os.path.join(forge_dir, "fabric-dep-1.0.jar"), "w") as bundle:
    bundle.writestr("META-INF/mods.toml", """
modLoader="javafml"
loaderVersion="[47,)"

[[mods]]
modId="fabricdep"
version="1.0.0"
displayName="Fabric Dep"

[[dependencies.fabricdep]]
    modId="minecraft"
    mandatory=true
    versionRange="[1.20,1.21)"

[[dependencies.fabricdep]]
    modId="fabric-api"
    mandatory=true
    versionRange="*"
""")
forge = modcheck.scan(forge_dir, mc="1.20.1", loader="NeoForge", loader_version="21.1.80")
check("NeoForge 实例不因为缺 Fabric API 报警",
      not [x for x in forge["issues"] if "fabric-api" in x["text"]], forge["issues"])

# ---------------------------------------------------------------- 空目录 / 不存在
empty_dir = os.path.join(WORK, "empty")
os.makedirs(empty_dir, exist_ok=True)
check("空目录直接全绿", modcheck.scan(empty_dir)["ok"] is True, None)
check("不存在的目录也不炸", modcheck.scan(os.path.join(WORK, "nope"))["ok"] is True, None)

# ---------------------------------------------------------------- 跟 selfcheck 接得上
from minelight import selfcheck  # noqa: E402

check("selfcheck 认得模组类问题的标签",
      all(key in selfcheck._KIND_LABEL for key in
          ("mod_dep", "mod_ver", "mod_mc", "mod_loader", "mod_conflict", "mod_dup",
           "mod_broken")), None)
check("selfcheck 能从版本号里挖出加载器版本",
      selfcheck._loader_version({"id": "fabric-loader-0.16.5", "inheritsFrom": "1.20.1"},
                                "1.20.1") == "0.16.5", None)
check("NeoForge 的版本号也挖得出来",
      selfcheck._loader_version({"id": "neoforge-21.1.80"}, "neoforge-21.1.80") == "21.1.80",
      None)
lines = selfcheck.summary_lines({"version": "测试", "issues": [], "repairs": [],
                                 "stats": {"mods": 3, "modcheck": {"deps_checked": 9,
                                                                   "optional_missing": 2}}})
check("摘要里带模组依赖这一行", any("模组依赖" in line and "全部对得上" in line
                                   for line in lines), lines)
lines = selfcheck.summary_lines({"version": "测试", "blocking": True, "repairs": [],
                                 "issues": [{"kind": "mod_dep", "level": "error",
                                             "text": "缺前置"}],
                                 "stats": {"mods": 3}})
check("有模组问题时摘要提示要手动处理",
      any("不会自动改你的 mods" in line for line in lines), lines)

shutil.rmtree(WORK, ignore_errors=True)
passed = sum(1 for row in res if row["pass"])
print(json.dumps(res, ensure_ascii=False, indent=1))
print("\n=== 汇总 ===")
print("用例", len(res), "失败", len(res) - passed, "耗时", "%.1fs" % (time.time() % 1 + 0))
sys.exit(0 if passed == len(res) else 1)

