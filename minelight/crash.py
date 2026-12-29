"""崩溃报告分析（对齐 PCL 的「崩溃分析」）。

Minecraft 崩了会在 ``crash-reports/`` 写一份 txt，格式很固定：

    ---- Minecraft Crash Report ----
    // Ooh. Shiny.
    Time: 2026-12-11 18:29:07
    Description: Rendering overlay
    ...
    Minecraft Version: 1.20.1
    Java Version: 17.0.8, Oracle Corporation
    ...
    Suspected Mods: xxx (modid), yyy (modid)

这个模块只做本地规则匹配：从报告 / 日志里摘出崩溃描述、疑似模组、版本信息，
再按规则表给出「最可能的原因」和「怎么办」。不联网、不改任何文件。
"""

from __future__ import annotations

import os
import re

REPORT_DIR = "crash-reports"
MAX_REPORT_BYTES = 512 * 1024
LOG_TAIL_BYTES = 400 * 1024

# 规则表：顺序就是优先级（越靠前越可能是真正原因）
# (规则 id, 命中关键字列表)
RULES = (
    ("java_version", (
        "UnsupportedClassVersionError",
        "class file versions up to",
        "has been compiled by a more recent version",
        "Only supports class file versions up to",
    )),
    ("out_of_memory", (
        "java.lang.OutOfMemoryError",
        "Java heap space",
        "OutOfMemoryError",
        "GC overhead limit exceeded",
    )),
    ("duplicate_mod", (
        "DuplicateModsFoundException",
        "Found a duplicate mod",
        "duplicate mods",
        "duplicated mod file",
    )),
    ("missing_dependency", (
        "Missing or unsupported mandatory dependencies",
        "MissingModsException",
        "which is missing but required",
        "requires any version of",
        "NoSuchElementException: Mod",
    )),
    ("mod_conflict", (
        "Incompatible mod set",
        "Incompatible mods found",
        "ModResolutionException",
        "is not compatible with",
        "requires version",
    )),
    ("mixin", (
        "Mixin apply failed",
        "MixinApplyError",
        "MixinTransformerError",
        "org.spongepowered.asm.mixin.throwables",
        "MixinConfigPlugin",
    )),
    ("corrupt_jar", (
        "ZipException",
        "invalid CEN header",
        "error in opening zip file",
        "invalid LOC header",
    )),
    ("class_not_found", (
        "NoClassDefFoundError",
        "ClassNotFoundException",
        "NoSuchMethodError",
    )),
    ("opengl", (
        "GLFW error",
        "Pixel format not accelerated",
        "Failed to create window",
        "Failed to create GL context",
        "OpenGL Error",
        "does not support OpenGL",
        "GLXBadFBConfig",
        "OpenGL driver does not",
        "Shader compilation failed",
    )),
    ("permission", (
        "AccessDeniedException",
        "Permission denied",
        "Access is denied",
    )),
    ("auth", (
        "Invalid session",
        "Failed to login",
        "InvalidCredentialsException",
        "Authentication servers are down",
        "invalid token",
    )),
    ("world_corrupt", (
        "Chunk file at",
        "corrupted chunk",
        "Attempted to load chunk from wrong region",
        "Region file",
    )),
)

# 每条规则对应的「这是啥 / 怎么办」。键必须和 RULES 里的 id 一致，
# 少了哪条，界面上就只剩规则名（_selfcheck 会盯着这一点）。
ADVICE = {
    "java_version": ("Java 版本太旧",
                     "换更高的 Java：1.20.5 及以上要 Java 21，1.17 要 16，1.18–1.20.4 要 17。"),
    "out_of_memory": ("内存不够",
                      "设置 → 性能里把最大内存调大（整合包一般 4–6 GB），或先少装几个模组。"),
    "duplicate_mod": ("同一个模组装了两份",
                      "mods 里把这个模组的旧版本删掉，只留一个。"),
    "missing_dependency": ("缺前置模组",
                           "按日志里 missing 的模组名去补装前置，注意版本要对得上。"),
    "mod_conflict": ("模组之间打架",
                     "按日志里点名的两个模组，去掉其中一个或换成兼容版本。"),
    "mixin": ("Mixin 注入失败",
              "多半是模组版本和游戏版本对不上：核对支持的游戏版本，或删掉刚加的那个模组。"),
    "corrupt_jar": ("jar 文件坏了",
                    "把日志里点名的那个 jar 删掉重新下载。"),
    "class_not_found": ("缺类 / 版本错位",
                        "通常是模组或加载器版本不匹配，按日志里的类名找对应模组。"),
    "opengl": ("显卡 / OpenGL 问题",
               "先更新显卡驱动；核显太老可以试着降画质或换启动参数。"),
    "permission": ("文件没权限",
                   "把游戏目录移出 Program Files 或只读盘，或者用管理员身份运行。"),
    "auth": ("登录状态失效",
             "重新登录一次正版账号。"),
    "world_corrupt": ("存档区块损坏",
                      "从备份还原存档；没有备份就删掉报错的那个 region 文件。"),
}

_EVIDENCE_LIMIT = 200


def advice(rule_id: str) -> tuple[str, str]:
    """规则 id → (这是什么, 怎么办)。没登记的规则返回 ("", "")。"""
    return ADVICE.get(str(rule_id or ""), ("", ""))


def suggestions(result: dict) -> list[dict]:
    """把 analyze/diagnose 的结果整理成界面直接能用的建议列表。"""
    out: list[dict] = []
    for item in result.get("findings") or []:
        title, tip = advice(item.get("rule"))
        if not title:
            continue
        out.append({"rule": item.get("rule"), "title": title, "tip": tip,
                    "evidence": item.get("evidence") or ""})
    return out


def _selfcheck() -> list[str]:
    """规则表里有、ADVICE 里没写建议的 id。巡检脚本会拿它兜底。"""
    return [rule_id for rule_id, _needles in RULES if rule_id not in ADVICE]


def report_files(game_dir: str) -> list[str]:
    """crash-reports 下的 txt，按修改时间从新到旧。"""
    folder = os.path.join(game_dir, REPORT_DIR)
    if not os.path.isdir(folder):
        return []
    rows = []
    try:
        names = os.listdir(folder)
    except OSError:
        return []
    for name in names:
        if not name.lower().endswith(".txt"):
            continue
        path = os.path.join(folder, name)
        if not os.path.isfile(path):
            continue
        try:
            rows.append((os.path.getmtime(path), path))
        except OSError:
            continue
    rows.sort(reverse=True)
    return [path for _stamp, path in rows]


def latest_report(game_dir: str) -> str:
    rows = report_files(game_dir)
    return rows[0] if rows else ""


def read_report(path: str, tail: int = 0) -> str:
    """读报告文本；tail > 0 时只读末尾这么多字节（日志可能几十 MB）。"""
    if not path or not os.path.isfile(path):
        return ""
    try:
        size = os.path.getsize(path)
        with open(path, "rb") as handle:
            if tail and size > tail:
                handle.seek(size - tail)
            data = handle.read(MAX_REPORT_BYTES if not tail else tail)
    except OSError:
        return ""
    return data.decode("utf-8", "replace")


def _field(text: str, name: str) -> str:
    match = re.search(r"^[ \t]*" + re.escape(name) + r":\s*(.+)$", text, re.M)
    return match.group(1).strip() if match else ""


def _first_line(text: str, needle: str) -> str:
    for line in text.splitlines():
        if needle in line:
            stripped = line.strip()
            return stripped[:_EVIDENCE_LIMIT]
    return ""


def _java_major(version: str) -> int:
    """从 "17.0.8" / "1.8.0_392" / "21" 里取主版本号。"""
    match = re.search(r"(\d+)(?:\.(\d+))?", version or "")
    if not match:
        return 0
    first = int(match.group(1))
    if first == 1 and match.group(2):
        return int(match.group(2))
    return first


def _mc_tuple(mc_version: str) -> tuple[int, ...]:
    """取版本号前三段：1.20.4 和 1.20.5 的要求不一样，只留两段分不开。"""
    parts = re.findall(r"\d+", mc_version or "")
    return tuple(int(one) for one in parts[:3])


def needed_java(mc_version: str) -> int:
    """Minecraft 版本大致要求的 Java 主版本号（用来抓「Java 太低」）。"""
    major = _mc_tuple(mc_version)
    if not major:
        return 0
    # 1.20.5 起（含 1.20.6、1.21、以及 26.x 这类新版本号）都编译到 Java 21
    if major >= (1, 20, 5):
        return 21
    if major >= (1, 18):
        return 17
    if major >= (1, 17):
        return 16
    return 8


def analyze(text: str) -> dict:
    """分析一份崩溃报告 / 日志文本，返回结构化结论。"""
    text = text or ""
    description = _field(text, "Description")
    mc_version = _field(text, "Minecraft Version")
    java_version = _field(text, "Java Version")
    suspected = _field(text, "Suspected Mods")
    findings: list[dict] = []
    seen: set[str] = set()

    for rule_id, needles in RULES:
        if rule_id in seen:
            continue
        for needle in needles:
            line = _first_line(text, needle)
            if line:
                findings.append({"rule": rule_id, "pattern": needle, "evidence": line})
                seen.add(rule_id)
                break

    # 版本号对不上也是常见坑：报告里写了 MC 和 Java，就直接比一比
    want = needed_java(mc_version)
    have = _java_major(java_version)
    if "java_version" not in seen and want and have and have < want:
        findings.insert(0, {
            "rule": "java_version",
            "pattern": "version-check",
            "evidence": f"Minecraft {mc_version} needs Java {want}+, running {java_version}",
        })
        seen.add("java_version")

    first_error = ""
    error_re = re.compile(r"^([A-Za-z_$][\w.$]*(?:Exception|Error))(?:\s*:.*)?$", re.M)
    head = "\n".join(text.splitlines()[:80])
    match = error_re.search(head)
    if match:
        first_error = match.group(0).strip()[:200]

    return {
        "first_error": first_error,
        "description": description,
        "mc_version": mc_version,
        "java_version": java_version,
        "suspected": suspected,
        "findings": findings,
        "crash_report": "Minecraft Crash Report" in text,
        "empty": not text.strip(),
    }


def diagnose(game_dir: str) -> dict:
    """优先看最新崩溃报告，没有就看 latest.log 的末尾。"""
    reports = report_files(game_dir)
    if reports:
        result = analyze(read_report(reports[0]))
        result.update({"source": "crash", "path": reports[0], "count": len(reports)})
        return result
    log_path = os.path.join(game_dir, "logs", "latest.log")
    if os.path.isfile(log_path):
        result = analyze(read_report(log_path, tail=LOG_TAIL_BYTES))
        result.update({"source": "log", "path": log_path, "count": 0})
        return result
    result = analyze("")
    result.update({"source": "", "path": "", "count": 0})
    return result


def rule_ids(result: dict) -> list[str]:
    return [one["rule"] for one in result.get("findings") or []]