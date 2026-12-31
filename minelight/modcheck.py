"""模组依赖与整合包适配检查。

只读 mods 目录里的 jar，不启动 Java、不改文件：把每个模组的元数据（Fabric 的
fabric.mod.json、NeoForge 的 neoforge.mods.toml、Forge 的 mods.toml、1.12 的
mcmod.info）读出来，再对着「装了哪些模组、当前 MC 版本、当前加载器版本」核一遍。

    scan(mods_dir, mc, loader, loader_version) -> {ok, issues, stats, seconds}

查的东西：
    前置模组缺没缺（required / optional / discouraged）
    前置模组版本在不在声明的范围里
    声明的冲突 / 不兼容（Fabric 的 breaks、NeoForge 的 incompatible）
    模组为哪个 MC 版本编译的（depends.minecraft），跟本实例的 MC 版本对不对得上
    模组要求的加载器版本（fabricloader / forge / neoforge）跟本实例的加载器对不对得上
    同一个 modid 出现两份、jar 读不了

两种「不算缺」的情况要专门认，不然后面全是假警报：
    provides —— cloth-config 提供 cloth-config2、balm 提供 balm-fabric、fabric-api 提供 fabric
    嵌套 jar —— fabric.mod.json 的 jars、NeoForge 的 META-INF/jarjar/*.jar，fabric-api 一个
                 jar 里装着几十个 API 子模块，模组依赖的是那些子模块的 id

版本范围两种写法都认：
    Maven 区间  [1.20,1.21)  (1.20.1,)  [1.20.1]
    比较符/通配 >=1.20 <1.21  1.20.x  *  ~1.2.3  1.20.1 || 1.20.2
"""

from __future__ import annotations

import io
import json
import os
import re
import time
import zipfile

ERROR = "error"
WARN = "warn"

# 元数据里这些 id 不是在 mods 目录里找的，单独比
_MC_IDS = {"minecraft"}
_LOADER_IDS = {"forge", "neoforge", "fabricloader", "fabric-loader", "quilt_loader",
               "quilt-loader", "quilt"}
_SKIP_IDS = {"java", "javafml", "lowcodefml", "fml", "mcp",
             "another-mod", "example-mod", "your-mod-id", "modid"}


def _clean(text) -> str:
    """0.5.11+mc1.20.1 → 0.5.11：语义化版本里 + 后面是构建元数据，比大小不看它。"""
    return str(text or "").strip().split("+")[0]


REQUIRED = "required"
OPTIONAL = "optional"
DISCARDED = "discouraged"
INCOMPATIBLE = "incompatible"


# ---------------------------------------------------------------- 版本比较
def _nums(text) -> tuple:
    found = re.findall(r"\d+", _clean(text))
    return tuple(int(item) for item in found[:6]) or (0,)


def _pad(left: tuple, right: tuple) -> tuple:
    width = max(len(left), len(right))
    return (left + (0,) * width, right + (0,) * width)


def _cmp(left, right) -> int:
    a, b = _pad(_nums(left), _nums(right))
    return (a > b) - (a < b)


def _op(version: str, token: str, target: str) -> bool:
    token = token.strip()
    if not target:
        return True
    if token == ">=":
        return _cmp(version, target) >= 0
    if token == ">":
        return _cmp(version, target) > 0
    if token == "<=":
        return _cmp(version, target) <= 0
    if token == "<":
        return _cmp(version, target) < 0
    if token == "=":
        return _cmp(version, target) == 0
    numbers = _nums(target)
    if token == "~":      # ~1.2.3 → >=1.2.3 <1.3.0
        upper = ((numbers[0], numbers[1] + 1) if len(numbers) >= 2
                 else (numbers[0] + 1,))
        return _cmp(version, target) >= 0 and _cmp(version, ".".join(map(str, upper))) < 0
    if token == "^":      # ^1.2.3 → >=1.2.3 <2.0.0；^0.2 → <0.3
        major = numbers[0]
        upper = (major + 1,) if major else (0, (numbers[1] if len(numbers) > 1 else 0) + 1)
        return _cmp(version, target) >= 0 and _cmp(version, ".".join(map(str, upper))) < 0
    return True


def _maven(version: str, spec: str) -> bool:
    match = re.match(r"^([\[(])\s*([^,\])]*)\s*(?:,\s*([^,\])]*)\s*)?([\])])$", spec.strip())
    if not match:
        return True
    open_left, low, high, close_right = match.groups()
    if high is None:
        return _cmp(version, low) == 0
    if low and not (_cmp(version, low) > 0 if open_left == "(" else _cmp(version, low) >= 0):
        return False
    if high and not (_cmp(version, high) < 0 if close_right == ")" else _cmp(version, high) <= 0):
        return False
    return True


def _token(version: str, token: str) -> bool:
    token = token.strip()
    if token in ("", "*", "x", "X"):
        return True
    for sign in (">=", "<=", ">", "<", "=", "~", "^"):
        if token.startswith(sign):
            return _op(version, sign, token[len(sign):].strip())
    lower = token.lower()
    if "x" in lower or "*" in token:
        prefix = re.split(r"[xX*]", token)[0].rstrip(".-")
        text = _clean(version)
        return text == prefix or text.startswith(prefix + ".") or text.startswith(prefix + "-")
    return _cmp(version, token) == 0


def _unknown_version(text) -> bool:
    """${file.jarVersion} 这种没被展开的占位符、或者空串，都当「不知道版本」。"""
    text = str(text or "").strip()
    return not text or "${" in text


def satisfies(version: str, spec: str) -> bool:
    """version 满不满足 spec；spec 空、* 或者带没展开的占位符，一律算满足。"""
    spec = str(spec or "").strip()
    if not spec or spec in ("*", "x", "X") or "${" in spec or _unknown_version(version):
        return True
    for group in re.split(r"\s*\|\|\s*", spec):
        group = group.strip()
        if not group:
            continue
        if group[:1] in "[(":
            if _maven(version, group):
                return True
            continue
        tokens = [item for item in re.split(r"[,\s]+", group) if item]
        if tokens and all(_token(version, item) for item in tokens):
            return True
    return False


# ---------------------------------------------------------------- 元数据
def _dep(entry: dict, level: str) -> dict:
    mod_id = str(entry.get("modId") or entry.get("id") or "").strip()
    return {"id": mod_id,
            "range": str(entry.get("versionRange") or entry.get("version") or ""),
            "level": level}


def _from_fabric(meta: dict, flavour: str = "Fabric") -> dict:
    out = {"id": str(meta.get("id") or ""), "version": str(meta.get("version") or ""),
           "name": str(meta.get("name") or ""), "deps": [], "conflicts": [],
           "provides": [str(item) for item in meta.get("provides") or []],
           "flavour": flavour}
    for key, level in (("depends", REQUIRED), ("recommends", OPTIONAL), ("suggests", OPTIONAL)):
        for mod_id, spec in (meta.get(key) or {}).items():
            if isinstance(spec, list):
                spec = " || ".join(str(item) for item in spec)
            out["deps"].append({"id": str(mod_id), "range": str(spec or ""), "level": level})
    for mod_id, spec in (meta.get("breaks") or {}).items():
        if isinstance(spec, list):
            spec = " || ".join(str(item) for item in spec)
        out["conflicts"].append({"id": str(mod_id), "range": str(spec or "")})
    return out


def _from_toml(meta: dict, flavour: str) -> dict:
    mods = meta.get("mods") or []
    first = mods[0] if mods else {}
    out = {"id": str(first.get("modId") or ""), "version": str(first.get("version") or ""),
           "name": str(first.get("displayName") or first.get("modId") or ""),
           "deps": [], "conflicts": [], "provides": [], "flavour": flavour}
    # 常见写法是 [[dependencies.<modid>]]（解析成 dict of list）；
    # 也兼容写成 [[dependencies]] 的（解析成 list），不然这种 jar 一读就抛异常
    groups = meta.get("dependencies") or {}
    if isinstance(groups, dict):
        rows = list(groups.values())
    elif isinstance(groups, list):
        rows = [groups]
    else:
        rows = []
    for entries in rows:
        for entry in entries or []:
            kind = str(entry.get("type") or "").strip().lower()
            if not kind:
                mandatory = entry.get("mandatory")
                kind = REQUIRED if mandatory is not False else OPTIONAL
            if kind == INCOMPATIBLE:
                out["conflicts"].append({"id": str(entry.get("modId") or ""),
                                         "range": str(entry.get("versionRange") or "")})
            else:
                out["deps"].append(_dep(entry, kind if kind in (OPTIONAL, DISCARDED) else REQUIRED))
    return out


def _from_legacy(info) -> dict:
    rows = info if isinstance(info, list) else [info]
    first = rows[0] if rows and isinstance(rows[0], dict) else {}
    out = {"id": str(first.get("modid") or ""), "version": str(first.get("version") or ""),
           "name": str(first.get("name") or ""), "deps": [], "conflicts": [],
           "provides": [], "flavour": "Forge 1.12"}
    required = [str(item or "") for item in first.get("requiredMods") or []]
    for text in required + [str(item or "") for item in first.get("dependencies") or []]:
        mod_id, _, spec = text.partition(":")
        if mod_id:
            out["deps"].append({"id": mod_id.strip(), "range": spec.strip(),
                                "level": REQUIRED if text in required else OPTIONAL})
    return out


def _parse_jar(jar: zipfile.ZipFile) -> dict | None:
    """从一个已打开的 zip 里认出模组元数据；认不出返回 None。"""
    names = set(jar.namelist())
    if "fabric.mod.json" in names or "quilt.mod.json" in names:
        entry = "fabric.mod.json" if "fabric.mod.json" in names else "quilt.mod.json"
        meta = json.loads(jar.read(entry).decode("utf-8", "replace"), strict=False)
        if entry == "quilt.mod.json":
            loader = meta.get("quilt_loader") or {}
            meta = {"id": loader.get("id"), "version": loader.get("version"),
                    "name": (loader.get("metadata") or {}).get("name"),
                    "depends": {item.get("id"): item.get("versions")
                                for item in loader.get("depends") or [] if isinstance(item, dict)},
                    "breaks": {item.get("id"): item.get("versions")
                               for item in loader.get("breaks") or [] if isinstance(item, dict)}}
            return _from_fabric(meta, "Quilt")
        return _from_fabric(meta)
    if "META-INF/neoforge.mods.toml" in names or "META-INF/mods.toml" in names:
        import tomllib
        entry = ("META-INF/neoforge.mods.toml" if "META-INF/neoforge.mods.toml" in names
                 else "META-INF/mods.toml")
        return _from_toml(tomllib.loads(jar.read(entry).decode("utf-8", "replace")),
                          "NeoForge" if "neoforge" in entry else "Forge")
    if "mcmod.info" in names:
        return _from_legacy(json.loads(jar.read("mcmod.info").decode("utf-8", "replace"), strict=False))
    return None


def _nested(jar: zipfile.ZipFile, depth: int) -> list:
    """读 jar 里套的 jar（fabric 的 jars、NeoForge 的 jarjar），返回它们的元数据。"""
    if depth <= 0:
        return []
    names = jar.namelist()
    declared: list = []
    for entry in ("fabric.mod.json", "quilt.mod.json"):
        if entry not in names:
            continue
        try:
            data = json.loads(jar.read(entry).decode("utf-8", "replace"), strict=False)
        except (KeyError, ValueError):
            continue
        for item in data.get("jars") or []:
            path = item.get("file") if isinstance(item, dict) else item
            path = str(path or "").replace("\\", "/")
            if path and path in names:
                declared.append(path)
    inner = [name for name in names
             if name.lower().endswith(".jar")
             and (name.lower().startswith("meta-inf/jarjar/")
                  or name.lower().startswith("meta-inf/jars/"))]
    for name in declared:
        if name not in inner:
            inner.append(name)
    found = []
    for name in inner[:80]:
        try:
            with zipfile.ZipFile(io.BytesIO(jar.read(name))) as child:
                meta = _parse_jar(child)
                if meta and meta.get("id"):
                    meta["provides"] = list(meta.get("provides") or [])
                    found.append(meta)
                    for deeper in _nested(child, depth - 1):
                        if deeper.get("id"):
                            meta["provides"].append(deeper["id"])
        except (OSError, KeyError, ValueError, zipfile.BadZipFile):
            continue
    return found


def read_meta(jar_path: str) -> dict:
    """读一个模组 jar 的元数据（含它提供的别名与嵌套模块）。"""
    empty = {"id": "", "version": "", "name": "", "deps": [], "conflicts": [],
             "provides": {}, "flavour": "", "file": jar_path}
    try:
        with zipfile.ZipFile(jar_path) as jar:
            meta = _parse_jar(jar)
            children = _nested(jar, 2)
    except (OSError, KeyError, ValueError, zipfile.BadZipFile) as error:
        empty["error"] = str(error)
        return empty
    if not meta or not meta.get("id"):
        # 空壳 jar：NeoForge 的 jarjar「standalone」包、只有 metadata.json 的包装
        if not children:
            return empty
        meta = dict(children[0])
        children = children[1:]
    provides = {}
    for alias in meta.get("provides") or []:
        alias = str(alias or "").strip()
        if alias:
            provides[alias] = str(meta.get("version") or "")
    for child in children:
        child_id = str(child.get("id") or "").strip()
        if child_id and child_id != meta.get("id"):
            provides[child_id] = str(child.get("version") or "")
        for alias in child.get("provides") or []:
            alias = str(alias or "").strip()
            if alias and alias != meta.get("id"):
                provides.setdefault(alias, str(child.get("version") or ""))
    meta["provides"] = provides
    meta["file"] = jar_path
    meta["name"] = meta.get("name") or os.path.basename(jar_path)
    return meta


# ---------------------------------------------------------------- 扫描
def _short(text: str, width: int = 60) -> str:
    text = str(text or "")
    return text if len(text) <= width else text[:width - 1] + "…"


def _join(items: list, limit: int = 3) -> str:
    items = list(items)
    if len(items) <= limit:
        return "、".join(items)
    return "%s 等 %d 个" % ("、".join(items[:limit]), len(items))


def scan(mods_dir: str, mc: str = "", loader: str = "", loader_version: str = "") -> dict:
    """扫 mods 目录，返回 {ok, blocking, issues, stats, seconds}。

    mc 是本实例的 MC 版本（1.20.1），loader 是加载器名字（Fabric / NeoForge…），
    loader_version 是加载器版本（0.16.5 / 21.1.123），空的话相关项就不比。
    """
    started = time.time()
    issues: list[dict] = []
    stats = {"jars": 0, "mods": 0, "disabled": 0, "unreadable": 0, "no_meta": 0,
             "provides": 0, "deps_checked": 0, "missing": 0, "version_mismatch": 0,
             "conflicts": 0, "mc_mismatch": 0, "loader_mismatch": 0, "duplicate": 0,
             "optional_missing": 0, "optional_mismatch": 0}

    def note(kind: str, level: str, text: str) -> None:
        issues.append({"kind": kind, "level": level, "text": text})

    try:
        names = sorted(os.listdir(mods_dir))
    except OSError:
        return {"ok": True, "blocking": False, "issues": issues, "stats": stats,
                "seconds": round(time.time() - started, 2)}
    jars = [name for name in names if name.lower().endswith((".jar", ".jar.disabled"))]

    installed: dict = {}
    for name in jars:
        path = os.path.join(mods_dir, name)
        stats["jars"] += 1
        is_off = name.lower().endswith(".disabled")
        meta = read_meta(path)
        if meta.get("error"):
            stats["unreadable"] += 1
            note("mod_broken", WARN, "模组读不了（jar 可能没下完）：%s" % name)
            continue
        mod_id = str(meta.get("id") or "").strip()
        if not mod_id:
            stats["no_meta"] += 1
            continue
        if is_off:
            stats["disabled"] += 1
        meta["enabled"] = not is_off
        meta["file"] = name
        old = installed.get(mod_id)
        if old is not None:
            stats["duplicate"] += 1
            both_on = old["enabled"] and meta["enabled"]
            # 两份都在启用状态才是真冲突（游戏会把两份都加载）；一份是 .disabled 只是没收拾干净
            note("mod_dup", ERROR if both_on else WARN,
                 "同一个模组装了两份：%s（%s 与 %s）%s"
                 % (mod_id, _short(old["file"], 40), _short(name, 40),
                    "" if both_on else "——其中一份是 .disabled，游戏只加载启用的那个"))
            if meta["enabled"] and not old["enabled"]:
                installed[mod_id] = meta      # 以启用的那份为准，免得它的依赖被误报成缺前置
            continue
        installed[mod_id] = meta
    stats["mods"] = sum(1 for meta in installed.values() if meta["enabled"])

    # 别名 + 嵌套模块：cloth-config 提供 cloth-config2、fabric-api 提供 fabric 与几十个 API 子模块
    provided: dict = {}
    for mod_id, meta in installed.items():
        if not meta.get("enabled"):
            continue
        for alias, version in (meta.get("provides") or {}).items():
            old = provided.get(alias)
            if old is None or _cmp(version, old.get("version")) > 0:
                provided[alias] = {"version": version, "owner": meta}
    stats["provides"] = len(provided)

    mc_version = str(mc or "")
    load_version = str(loader_version or "")
    loader_name = str(loader or "")
    loader_lower = loader_name.lower()
    forge_side = "forge" in loader_lower

    def _other_loader(dep_id: str) -> bool:
        """跨加载器的依赖不算缺：NeoForge 的整合包里没装 Fabric API 是正常的。"""
        dep_id = dep_id.lower()
        if forge_side:
            return dep_id == "fabric" or dep_id.startswith("fabric-")
        if loader_lower.startswith(("fabric", "quilt")):
            return dep_id in ("forge", "neoforge") or dep_id.startswith("forge-")
        return False

    for mod_id, meta in installed.items():
        if not meta.get("enabled"):
            continue
        label = _short(meta.get("name") or mod_id, 28)
        missing_required, disabled_deps, bad = [], [], []
        for dep in meta.get("deps") or []:
            dep_id = str(dep.get("id") or "").strip()
            spec = str(dep.get("range") or "").strip()
            level = dep.get("level") or REQUIRED
            if not dep_id or dep_id in _SKIP_IDS:
                continue
            stats["deps_checked"] += 1

            if dep_id in _MC_IDS:
                if mc_version and not satisfies(mc_version, spec):
                    stats["mc_mismatch"] += 1
                    note("mod_mc", ERROR,
                         "%s 是为 MC %s 编的，当前是 %s——这个模组加载时会直接报错"
                         % (label, spec, mc_version))
                continue
            if dep_id in _LOADER_IDS:
                if load_version and not satisfies(load_version, spec):
                    stats["loader_mismatch"] += 1
                    note("mod_loader", WARN, "%s 要求 %s %s，当前是 %s——可能要升级加载器"
                         % (label, loader_name or dep_id, spec, load_version))
                continue

            target = installed.get(dep_id)
            if target is None:
                helper = provided.get(dep_id)
                if helper is None:
                    if _other_loader(dep_id):
                        continue
                    if level == REQUIRED:
                        missing_required.append(dep_id if not spec else "%s %s" % (dep_id, spec))
                    elif level != DISCARDED:
                        stats["optional_missing"] = (stats.get("optional_missing") or 0) + 1
                    continue
                target = helper["owner"]
                if not satisfies(str(helper.get("version") or ""), spec):
                    stats["version_mismatch"] += 1
                    note("mod_ver", WARN, "%s 要求 %s %s，%s 里带的是 %s"
                         % (label, dep_id, spec, _short(target.get("name") or "", 20),
                            helper.get("version") or "未知版本"))
                continue
            if not target.get("enabled"):
                if level == REQUIRED:
                    disabled_deps.append(dep_id)
                continue
            if not satisfies(str(target.get("version") or ""), spec):
                text = "%s 要求 %s %s，装的是 %s" % (label, dep_id, spec,
                                                    target.get("version") or "未知版本")
                if level == REQUIRED:
                    stats["version_mismatch"] += 1
                    bad.append(text)
                else:
                    stats["optional_mismatch"] = (stats.get("optional_mismatch") or 0) + 1
        if missing_required:
            stats["missing"] += 1
            note("mod_dep", ERROR, "%s 缺前置模组：%s" % (label, _join(missing_required)))
        for text in bad:
            note("mod_ver", ERROR, text)
        if disabled_deps:
            note("mod_dep", ERROR, "%s 依赖的 %s 被禁用了（文件名结尾 .disabled），"
                 "启用它或去掉这个模组，不然进游戏会报找不到前置"
                 % (label, _join(disabled_deps)))

        for broken in meta.get("conflicts") or []:
            target_id = str(broken.get("id") or "").strip()
            spec = str(broken.get("range") or "").strip()
            target = installed.get(target_id) or (provided.get(target_id) or {}).get("owner")
            if not target or not target.get("enabled"):
                continue
            if not satisfies(str(target.get("version") or ""), spec):
                continue
            stats["conflicts"] += 1
            note("mod_conflict", ERROR, "%s 与 %s 声明了不兼容（%s 声明 %s %s）"
                 % (label, _short(target.get("name") or target_id, 28),
                    label, target_id, spec or "任意版本"))

    stats["seconds"] = round(time.time() - started, 2)
    blocking = any(item["level"] == ERROR for item in issues)
    return {"ok": not issues, "blocking": blocking, "issues": issues, "stats": stats,
            "seconds": stats["seconds"]}

