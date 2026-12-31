"""游戏版本自检。

PCL 里叫「检查游戏完整性」，这边的名字是版本自检：把启动这个版本真正要用到的文件
挨个点一遍，缺什么列出来，能补的顺手给下载任务。

    check()   只读：不下载、不改文件，一个版本几百毫秒到两秒（资源文件按存在性算）。
    repair()  才下载：把 check() 给出的任务交给 net.BatchDownloader，复用测速选源、
              断点续传、失败补下那一整套，修完再跑一次 check() 就能看到结果。

查的东西和启动路径一一对应（少了哪个都能对应到具体的报错）：
    版本描述 json → 客户端 jar → 依赖库（含 natives 分类器）→ 资源索引 + 资源文件
    → log4j 配置 → Java 运行时；顺带报一下 mods 数量和版本类型（原版 / Forge / Fabric…）。
"""

from __future__ import annotations

import json
import os
import re
import time

from . import launch, modcheck, net
from .mojang import ASSET_BASE, FEATURES_DEFAULT, os_arch, rules_allow

ERROR = "error"
WARN = "warn"

_KIND_LABEL = {
    "json": "版本描述",
    "jar": "客户端 jar",
    "library": "依赖库",
    "natives": "natives 包",
    "asset_index": "资源索引",
    "asset": "资源文件",
    "log_conf": "日志配置",
    "java": "Java 运行时",
    "mods": "模组",
    "mod_dep": "模组前置",
    "mod_ver": "模组版本",
    "mod_mc": "MC 版本适配",
    "mod_loader": "加载器版本",
    "mod_conflict": "模组冲突",
    "mod_dup": "重复模组",
    "mod_broken": "模组文件",
}


def _size(path: str) -> int | None:
    try:
        return os.stat(path).st_size
    except OSError:
        return None


def _guess_active_dir(game_dir: str, version_id: str) -> str:
    """没给 active_dir 时，按「开了版本隔离就用版本目录」估一个，只为了数 mods。

    和 qt 那边 _active_game_dir 的判定保持一致：有隔离标记，或者版本目录里已经有
    mods / saves / logs 之一，就当它是隔离的；否则 mods 在共享的根目录下。
    """
    path = os.path.join(game_dir, "versions", version_id)
    if not os.path.isdir(path):
        return game_dir
    if os.path.isfile(os.path.join(path, ".minelight-isolated.json")):
        return path
    if any(os.path.isdir(os.path.join(path, folder)) for folder in ("mods", "saves", "logs")):
        return path
    return game_dir


def _mib(count) -> str:
    try:
        return "%.1f MB" % (int(count) / 1048576.0)
    except (TypeError, ValueError):
        return "? MB"


def _classifier(lib: dict) -> str | None:
    """这条库在 Windows 上要的 natives 分类器名，没有就 None。"""
    name = (lib.get("natives") or {}).get("windows")
    if not name:
        return None
    arch = "64" if os_arch().endswith("64") else "32"
    return str(name).replace("${arch}", arch)


def _loader_of(version_json: dict, root_id: str) -> str:
    blob = " ".join(str(version_json.get(key) or "")
                    for key in ("id", "mainClass", "inheritsFrom", "jar")) + " " + str(root_id)
    blob = blob.lower()
    for token, label in (("neoforge", "NeoForge"), ("forge", "Forge"),
                         ("quilt", "Quilt"), ("fabric", "Fabric")):
        if token in blob:
            return label
    return "原版"


def _mc_of(version_json: dict, root_id: str) -> str:
    # PCL / BMCLAPI 建的版本 json 会把真实 MC 版本写在 clientVersion 里，
    # id 是中文名（咒术回战），看 id 会得到一串中文。
    for text in (version_json.get("clientVersion"), root_id,
                 version_json.get("jar"), version_json.get("id")):
        text = str(text or "")
        if text[:1].isdigit() and "." in text:
            return text
    return str(root_id or "?")


def _loader_version(version_json: dict, root_id: str) -> str:
    """从 id / inheritsFrom 里挖加载器版本号：fabric-loader-0.16.5 → 0.16.5。"""
    blob = " ".join(str(version_json.get(key) or "")
                    for key in ("id", "inheritsFrom", "jar")) + " " + str(root_id)
    match = re.search(r"(?:neoforge|forge|fabric[-_]loader|fabric|quilt[-_]loader|quilt)"
                      r"[-_]v?(\d[\w.\-]*)", blob, re.I)
    return match.group(1) if match else ""


def check(installer, version_id: str, active_dir: str | None = None,
          features: dict | None = None, java_exe: str = "") -> dict:
    """自检一个版本，返回结果字典（不下载、不改文件）。

    installer 只用来拿 game_dir、Java 路径和版本目录布局；active_dir 是真正放
    mods / 存档的游戏目录（整合包实例目录或隔离版本目录），不传就按根目录算。
    java_exe 是设置里指定的 Java（启动时优先用它），给了就不必再去 runtime 里翻。
    """
    started = time.time()
    game_dir = installer.game_dir
    features = dict(FEATURES_DEFAULT) if features is None else dict(features)
    issues: list[dict] = []
    repairs: list[dict] = []
    stats: dict = {"libraries": 0, "libraries_missing": 0,
                   "assets": 0, "assets_missing": 0, "mods": 0, "java": ""}

    def note(kind: str, level: str, text: str, fix: dict | None = None) -> None:
        issues.append({"kind": kind, "level": level, "text": text})
        if fix and fix.get("url") and fix.get("dest"):
            repairs.append(fix)

    def done() -> dict:
        stats["seconds"] = round(time.time() - started, 2)
        blocking = any(item["level"] == ERROR for item in issues)
        return {"ok": not issues, "blocking": blocking, "version": version_id,
                "issues": issues, "repairs": repairs, "stats": stats}

    meta_path = os.path.join(game_dir, "versions", version_id, version_id + ".json")
    if not os.path.isfile(meta_path):
        note("json", ERROR, "版本描述不见了：versions\\%s\\%s.json，这个版本得重装"
             % (version_id, version_id))
        return done()
    try:
        merged, jar_path, root_id = launch.resolve_version(game_dir, version_id)
    except Exception as error:      # noqa: BLE001 - 描述坏了也要给人看懂的原因
        note("json", ERROR, "版本描述读不了：%s" % error)
        return done()

    stats["root"] = root_id
    stats["mc"] = _mc_of(merged, root_id)
    stats["loader"] = _loader_of(merged, root_id)

    # ---------------------------------------------------------- 客户端 jar
    client = (merged.get("downloads") or {}).get("client") or {}
    expect_jar = os.path.join(game_dir, "versions", root_id, root_id + ".jar")
    jar = jar_path if jar_path and os.path.isfile(jar_path) else None
    if jar is None and os.path.isfile(expect_jar):
        jar = expect_jar
    jar_fix = {"url": client.get("url"), "dest": expect_jar, "sha1": client.get("sha1"),
               "size": client.get("size"), "name": root_id + ".jar"}
    if jar is None:
        note("jar", ERROR, "缺客户端 jar：versions\\%s\\%s.jar" % (root_id, root_id),
             jar_fix if client.get("url") else None)
        if not client.get("url"):
            note("jar", WARN, "版本描述里也没有 jar 的下载地址，只能重装这个版本")
    else:
        size = _size(jar)
        stats["jar"] = size
        want = client.get("size")
        if want and size and int(size) != int(want):
            note("jar", WARN, "客户端 jar 大小不对（%s，应为 %s），大概是没下完"
                 % (_mib(size), _mib(want)), jar_fix if client.get("url") else None)

    # ---------------------------------------------------------- 依赖库 + natives
    libs_dir = os.path.join(game_dir, "libraries")
    for lib in merged.get("libraries") or []:
        if not rules_allow(lib.get("rules"), features):
            continue
        stats["libraries"] += 1
        info = launch.library_artifact(lib)
        if info:
            relative, url, sha1, size = info
            dest = os.path.join(libs_dir, relative.replace("/", os.sep))
            present = _size(dest)
            fix = {"url": url, "dest": dest, "sha1": sha1, "size": size,
                   "name": os.path.basename(dest)}
            if present is None:
                stats["libraries_missing"] += 1
                note("library", ERROR, "缺库 %s" % os.path.basename(dest), fix if url else None)
            elif size and present != int(size):
                stats["libraries_missing"] += 1
                note("library", WARN, "库没下完整 %s（%s ≠ %s）"
                     % (os.path.basename(dest), _mib(present), _mib(size)), fix if url else None)
        classifier = _classifier(lib)
        if not classifier:
            continue
        entry = ((lib.get("downloads") or {}).get("classifiers") or {}).get(classifier) or {}
        if not entry.get("path"):
            continue
        dest = os.path.join(libs_dir, str(entry["path"]).replace("/", os.sep))
        if _size(dest) is None:
            stats["libraries_missing"] += 1
            note("natives", ERROR, "缺 natives 包 %s（启动时要解压它）" % os.path.basename(dest),
                 {"url": entry.get("url"), "dest": dest, "sha1": entry.get("sha1"),
                  "size": entry.get("size"), "name": os.path.basename(dest)}
                 if entry.get("url") else None)

    # ---------------------------------------------------------- 资源索引 + 资源文件
    index_info = merged.get("assetIndex") or {}
    index_id = str(index_info.get("id") or merged.get("assets") or "")
    if index_id:
        index_path = os.path.join(game_dir, "assets", "indexes", index_id + ".json")
        if not os.path.isfile(index_path):
            note("asset_index", WARN, "缺资源索引 indexes\\%s.json" % index_id,
                 {"url": index_info.get("url"), "dest": index_path, "sha1": index_info.get("sha1"),
                  "size": index_info.get("size"), "name": index_id + ".json"}
                 if index_info.get("url") else None)
        else:
            objects: dict = {}
            try:
                with open(index_path, "r", encoding="utf-8") as handle:
                    objects = json.load(handle).get("objects") or {}
            except (OSError, ValueError):
                note("asset_index", WARN, "资源索引读不了（indexes\\%s.json 坏了）" % index_id,
                     {"url": index_info.get("url"), "dest": index_path,
                      "sha1": index_info.get("sha1"), "size": index_info.get("size"),
                      "name": index_id + ".json"} if index_info.get("url") else None)
            if objects:
                missing = []
                for name, info in objects.items():
                    digest = (info or {}).get("hash")
                    if not digest:
                        continue
                    dest = os.path.join(game_dir, "assets", "objects", digest[:2], digest)
                    if _size(dest) is None:
                        missing.append({"url": "%s/%s/%s" % (ASSET_BASE, digest[:2], digest),
                                        "dest": dest, "sha1": digest, "size": info.get("size"),
                                        "name": name})
                stats["assets"] = len(objects)
                stats["assets_missing"] = len(missing)
                if missing:
                    note("asset", WARN, "资源文件缺 %d 个（共 %d 个），进游戏可能有贴图、音效空白"
                         % (len(missing), len(objects)))
                    repairs.extend(missing)

    # ---------------------------------------------------------- log4j 配置
    log_file = ((merged.get("logging") or {}).get("client") or {}).get("file") or {}
    if log_file.get("id"):
        dest = os.path.join(game_dir, "assets", "log_configs", str(log_file["id"]))
        if _size(dest) is None:
            note("log_conf", WARN, "缺日志配置 %s（启动时启动器会自动补）" % log_file["id"],
                 {"url": log_file.get("url"), "dest": dest, "sha1": log_file.get("sha1"),
                  "size": log_file.get("size"), "name": str(log_file["id"])}
                 if log_file.get("url") else None)

    # ---------------------------------------------------------- Java
    # 启动时优先用设置里指定的 java，所以自检也先认它；没有才去 runtime 里找
    component = installer.java_component(merged)
    java = ""
    if java_exe and os.path.isfile(java_exe):
        java = java_exe
    if not java:
        try:
            java = installer.find_java(component)
        except Exception:           # noqa: BLE001 - 找不到不算崩
            java = ""
    stats["java"] = java or ""
    if not java:
        note("java", WARN, "本机没有 %s 运行时，启动时会自动下载一份；也可以去「设置」里指定 javaw.exe"
             % component)

    # ---------------------------------------------------------- mods（数量 + 依赖）
    if active_dir is None:
        active_dir = _guess_active_dir(game_dir, version_id)
    mods_dir = os.path.join(active_dir, "mods")
    try:
        stats["mods"] = len([name for name in os.listdir(mods_dir)
                             if name.lower().endswith(".jar") and not name.endswith(".disabled")])
    except OSError:
        stats["mods"] = 0
    if stats["mods"]:
        try:
            mod_result = modcheck.scan(mods_dir, mc=stats.get("mc") or "",
                                       loader=stats.get("loader") or "",
                                       loader_version=_loader_version(merged, root_id))
        except Exception as error:      # noqa: BLE001 - 依赖体检炸了也不能连带自检炸
            note("mods", WARN, "模组依赖检查跑不起来：%s" % error)
        else:
            stats["modcheck"] = mod_result.get("stats") or {}
            issues.extend(mod_result.get("issues") or [])
    return done()


def repair(tasks: list[dict], source: str = "auto", log=None, on_progress=None,
           cancel=None) -> dict:
    """按 check() 给的 repairs 下回缺失文件；返回 {ok, count, error}。"""
    tasks = [task for task in tasks or [] if task.get("url") and task.get("dest")]
    if not tasks:
        return {"ok": True, "count": 0}
    batch = net.BatchDownloader("自检修复", workers=16, source=source, log=log,
                                cancel=cancel, verify_existing=True)
    for task in tasks:
        batch.add(url=task["url"], dest=task["dest"], sha1=task.get("sha1"),
                  size=task.get("size"), name=task.get("name"))
    try:
        batch.run(progress=on_progress)
    except Exception as error:      # noqa: BLE001 - 下载失败要回给界面看
        return {"ok": False, "count": len(tasks), "error": str(error)}
    return {"ok": True, "count": len(tasks)}


def summary_lines(result: dict) -> list[str]:
    """把结果排成人看的几行，界面和日志共用一份措辞。"""
    stats = result.get("stats") or {}
    lines = ["版本：%s（%s · %s）"
             % (result.get("version") or "?",
                stats.get("loader") or "原版", stats.get("mc") or "?")]
    jar = stats.get("jar")
    lines.append("客户端 jar：%s" % ("有，%s" % _mib(jar) if jar else "缺"))
    lines.append("依赖库：%d 个%s" % (stats.get("libraries") or 0,
                                   "" if not stats.get("libraries_missing")
                                   else "，其中 %d 个缺失/不完整" % stats["libraries_missing"]))
    if stats.get("assets"):
        lines.append("资源文件：%d 个%s"
                     % (stats["assets"], "" if not stats.get("assets_missing")
                        else "，缺 %d 个" % stats["assets_missing"]))
    lines.append("Java：%s" % (stats.get("java") or "没找到"))
    lines.append("模组：%d 个" % (stats.get("mods") or 0))
    mods_check = stats.get("modcheck") or {}
    if mods_check:
        bits = []
        if mods_check.get("missing"):
            bits.append("%d 个模组缺前置" % mods_check["missing"])
        if mods_check.get("version_mismatch"):
            bits.append("%d 处依赖版本不对" % mods_check["version_mismatch"])
        if mods_check.get("conflicts"):
            bits.append("%d 处声明不兼容" % mods_check["conflicts"])
        if mods_check.get("mc_mismatch"):
            bits.append("%d 个模组和本版本 MC 对不上" % mods_check["mc_mismatch"])
        if mods_check.get("loader_mismatch"):
            bits.append("%d 个模组要求更高加载器" % mods_check["loader_mismatch"])
        if mods_check.get("duplicate"):
            bits.append("%d 个模组装了两份" % mods_check["duplicate"])
        if mods_check.get("unreadable"):
            bits.append("%d 个 jar 读不了" % mods_check["unreadable"])
        body = "；".join(bits) if bits else ("全部对得上（核对 %d 条依赖）"
                                            % (mods_check.get("deps_checked") or 0))
        optional = mods_check.get("optional_missing") or 0
        if optional:
            body += "，另有 %d 个可选建议没装（不影响启动）" % optional
        lines.append("模组依赖：%s" % body)
    if not result.get("issues"):
        lines.append("")
        lines.append("结论：这个版本该有的文件都在，可以直接开。")
        return lines
    lines.append("")
    label = "不能启动" if result.get("blocking") else "能启动，但有问题"
    lines.append("发现 %d 个问题（%s）：" % (len(result["issues"]), label))
    for item in result["issues"][:20]:
        mark = "✗" if item["level"] == ERROR else "!"
        lines.append("  %s %s：%s" % (mark, _KIND_LABEL.get(item["kind"], item["kind"]),
                                     item["text"]))
    if len(result["issues"]) > 20:
        lines.append("  … 还有 %d 条，看「运行日志」" % (len(result["issues"]) - 20))
    if result.get("repairs"):
        lines.append("")
        lines.append("点「修复缺失」可以补回 %d 个文件（%s）"
                     % (len(result["repairs"]),
                        _mib(sum(int(task.get("size") or 0) for task in result["repairs"]))))
    if any(str(item.get("kind") or "").startswith("mod") for item in result["issues"]):
        lines.append("")
        lines.append("模组相关的问题要手动处理：补前置模组、换对应 MC 版本的模组，"
                     "或去掉冲突的那一个；启动器不会自动改你的 mods。")
    return lines
