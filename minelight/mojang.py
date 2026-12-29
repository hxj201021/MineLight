"""Mojang 官方版本安装：版本清单、客户端、库、资源文件、Java 运行时。

全部走 Mojang 官方 CDN，可选镜像加速；不涉及任何第三方盗版源。
"""

from __future__ import annotations

import json
import os
import platform
import shutil
import threading
import time
import zipfile

from . import net

VERSION_MANIFEST_URL = "https://piston-meta.mojang.com/mc/game/version_manifest_v2.json"
JAVA_RUNTIME_URL = ("https://launchermeta.mojang.com/v1/products/java-runtime/"
                    "2ec0cc96c44e5a76b9c8b7c39df7210883d12871/all.json")
ASSET_BASE = "https://resources.download.minecraft.net"

OS_NAME = "windows"

FEATURES_DEFAULT = {
    "is_demo_user": False,
    "has_custom_resolution": False,
    "has_quick_plays_support": False,
    "is_quick_play_singleplayer": False,
    "is_quick_play_multiplayer": False,
    "is_quick_play_realms": False,
}

_NATIVE_SUFFIXES = (".dll", ".so", ".dylib", ".jnilib")


_OS_ARCH: str | None = None


def os_arch() -> str:
    # platform.machine() 在 Windows 上第一次要 100ms 出头（走一遍 sysinfo），
    # 结果整个进程生命周期都不会变，算一次记住就行
    global _OS_ARCH
    if _OS_ARCH is not None:
        return _OS_ARCH
    # 优先读环境变量（Windows 上一定存在，几乎零开销），读不到再问 platform
    arch = (os.environ.get("PROCESSOR_ARCHITEW6432")
            or os.environ.get("PROCESSOR_ARCHITECTURE") or "").lower()
    if arch == "x86":
        _OS_ARCH = "x86"
    elif "arm64" in arch:
        _OS_ARCH = "arm64"
    elif arch in ("amd64", "x64", "x86_64"):
        _OS_ARCH = "x64"
    else:
        machine = platform.machine().lower()
        if machine in ("x86", "i386", "i686"):
            _OS_ARCH = "x86"
        elif "arm" in machine:
            _OS_ARCH = "arm64"
        else:
            _OS_ARCH = "x64"
    return _OS_ARCH


def runtime_platform_key() -> str:
    arch = os_arch()
    if arch == "x86":
        return "windows-x86"
    if arch == "arm64":
        return "windows-arm64"
    return "windows-x64"


# 进程内记住找到的 java.exe：(runtime 目录, 组件) → 路径。目录被挪走/删掉时
# 靠 os.path.exists 自动失效，不用另外维护时间戳。
_JAVA_PATH_CACHE: dict = {}


def rule_matches(rule: dict, features: dict) -> bool:
    os_rule = rule.get("os") or {}
    if os_rule.get("name") and os_rule["name"] != OS_NAME:
        return False
    arch_rule = os_rule.get("arch")
    if arch_rule:
        if arch_rule == "x86" and os_arch() != "x86":
            return False
        if arch_rule == "arm64" and os_arch() != "arm64":
            return False
    for key, value in (rule.get("features") or {}).items():
        if bool(features.get(key, False)) != bool(value):
            return False
    return True


def rules_allow(rules, features: dict | None = None) -> bool:
    if not rules:
        return True
    features = features or FEATURES_DEFAULT
    allowed = False
    for rule in rules:
        if rule_matches(rule, features):
            allowed = rule.get("action") == "allow"
    return allowed


def read_json(path: str):
    with open(path, "r", encoding="utf-8") as handle:
        return json.load(handle)


def write_json(path: str, payload) -> None:
    folder = os.path.dirname(os.path.abspath(path))
    os.makedirs(folder, exist_ok=True)
    temp = path + ".tmp"
    with open(temp, "w", encoding="utf-8") as handle:
        json.dump(payload, handle, ensure_ascii=False, indent=2)
    os.replace(temp, path)


def _is_natives_jar(name: str, path: str) -> bool:
    return ":natives-" in (name or "") or "natives-" in (path or "")


class Installer:
    """负责把某个版本完整装到磁盘上。"""

    def __init__(self, game_dir: str, source: str = "auto", log=None,
                 cancel: threading.Event | None = None, on_progress=None):
        self.game_dir = game_dir
        self.source = source
        self.log = log or (lambda *args, **kwargs: None)
        self.cancel = cancel or threading.Event()
        self.on_progress = on_progress or (lambda *args, **kwargs: None)
        self._native_jars: list[str] = []
        self._features = dict(FEATURES_DEFAULT)

    # ------------------------------------------------------------------ 基础
    def path(self, *parts: str) -> str:
        return os.path.join(self.game_dir, *parts)

    def set_features(self, features: dict) -> None:
        self._features.update(features)

    def _progress(self, stage: str, fraction: float, detail: str = "") -> None:
        try:
            self.on_progress(stage, max(0.0, min(1.0, fraction)), detail)
        except Exception:  # noqa: BLE001 - 进度回调不该打断安装
            pass

    # -------------------------------------------------------------- 版本清单
    def version_manifest(self, refresh: bool = False) -> dict:
        cache = self.path("versions", "version_manifest_v2.json")
        if not refresh and os.path.exists(cache):
            try:
                if time.time() - os.path.getmtime(cache) < 3600:
                    return read_json(cache)
            except (OSError, ValueError):
                pass
        payload = json.loads(net.fetch_text(VERSION_MANIFEST_URL, source=self.source, cancel=self.cancel))
        write_json(cache, payload)
        return payload

    def list_versions(self, refresh: bool = False) -> list[dict]:
        return self.version_manifest(refresh).get("versions", [])

    def latest_release(self) -> str:
        return self.version_manifest().get("latest", {}).get("release", "")

    def version_entry(self, version_id: str, refresh: bool = False) -> dict:
        for item in self.list_versions(refresh):
            if item.get("id") == version_id:
                return item
        raise ValueError(f"版本清单里找不到 {version_id}")

    def get_version_json(self, version_id: str, refresh: bool = False) -> dict:
        local = self.path("versions", version_id, version_id + ".json")
        if not refresh and os.path.exists(local):
            try:
                return read_json(local)
            except (OSError, ValueError):
                pass
        entry = self.version_entry(version_id, refresh)
        payload = json.loads(net.fetch_text(entry["url"], source=self.source, cancel=self.cancel))
        write_json(local, payload)
        return payload

    # ------------------------------------------------------------------ 安装
    def is_installed(self, version_id: str) -> bool:
        meta = self.path("versions", version_id, version_id + ".json")
        jar = self.path("versions", version_id, version_id + ".jar")
        return os.path.exists(meta) and os.path.exists(jar)

    def install(self, version_id: str) -> str:
        """安装原版版本（客户端 + 库 + 资源），返回版本目录。"""
        self._progress("读取版本信息", 0.01)
        version_json = self.get_version_json(version_id)
        self.log(f"开始安装 Minecraft {version_id}")

        downloads = version_json.get("downloads") or {}
        client = downloads.get("client")
        if client:
            self._progress("下载客户端", 0.02)
            net.download_file(client["url"], self.path("versions", version_id, version_id + ".jar"),
                              client.get("sha1"), client.get("size"),
                              source=self.source, cancel=self.cancel, retries=4)
        self.log("客户端 jar 就绪")

        library_tasks, native_jars = self._library_tasks(version_json)
        self._native_jars = native_jars
        self._progress("下载库文件", 0.06, f"共 {len(library_tasks)} 个")
        batch = net.BatchDownloader("库文件", workers=16, source=self.source,
                                    cancel=self.cancel, log=self.log)
        for task in library_tasks:
            batch.add(**task)
        batch.run(progress=lambda done, total, got, need, name: self._progress(
            "下载库文件", 0.06 + 0.24 * ((got / need) if need else (done / max(total, 1))), name))
        self.log(f"库文件完成（{len(library_tasks)} 个）")

        self._install_assets(version_json, base_fraction=0.30, span=0.68)
        self._progress("安装完成", 1.0, version_id)
        self.log(f"Minecraft {version_id} 安装完成")
        return self.path("versions", version_id)

    def _library_tasks(self, version_json: dict) -> tuple[list[dict], list[str]]:
        tasks: list[dict] = []
        natives: list[str] = []
        libraries_dir = self.path("libraries")
        for library in version_json.get("libraries", []):
            if not rules_allow(library.get("rules"), self._features):
                continue
            downloads = library.get("downloads") or {}
            artifact = downloads.get("artifact")
            if artifact and artifact.get("url") and artifact.get("path"):
                dest = os.path.join(libraries_dir, artifact["path"])
                tasks.append({"url": artifact["url"], "dest": dest,
                              "sha1": artifact.get("sha1"), "size": artifact.get("size"),
                              "name": os.path.basename(dest)})
                if dest.lower().endswith(".jar") and _is_natives_jar(library.get("name", ""), artifact["path"]):
                    natives.append(dest)
            native_key = (library.get("natives") or {})
            if native_key:
                classifier = native_key.get(OS_NAME)
                if classifier:
                    classifier = classifier.replace("${arch}", "64" if os_arch() == "x64" else "32")
                    info = (downloads.get("classifiers") or {}).get(classifier)
                    if info and info.get("url") and info.get("path"):
                        dest = os.path.join(libraries_dir, info["path"])
                        tasks.append({"url": info["url"], "dest": dest,
                                      "sha1": info.get("sha1"), "size": info.get("size"),
                                      "name": os.path.basename(dest)})
                        natives.append(dest)
        return tasks, natives

    def _install_assets(self, version_json: dict, base_fraction: float, span: float) -> None:
        index_info = version_json.get("assetIndex") or {}
        if not index_info.get("url"):
            return
        index_id = str(index_info.get("id"))
        index_path = self.path("assets", "indexes", index_id + ".json")
        self._progress("获取资源索引", base_fraction, index_id)
        if not os.path.exists(index_path):
            net.download_file(index_info["url"], index_path, index_info.get("sha1"),
                              index_info.get("size"), source=self.source, cancel=self.cancel)
        index = read_json(index_path)
        objects = index.get("objects") or {}
        tasks: list[dict] = []
        for name, info in objects.items():
            digest = info.get("hash")
            if not digest:
                continue
            tasks.append({
                "url": f"{ASSET_BASE}/{digest[:2]}/{digest}",
                "dest": self.path("assets", "objects", digest[:2], digest),
                "sha1": digest,
                "size": info.get("size"),
                "name": name,
            })
        self.log(f"资源文件 {len(tasks)} 个，开始下载")
        # 实测 16 路 0.9~1.1 MB/s、32 路 1.2~1.45 MB/s（官方源），32 路是这台机器的甜点；
        # 48 路以上会因为个别文件读超时反而变慢。偶发超时的文件由 BatchDownloader
        # 的「失败补下」兜住，不会再让 3600 个文件里坏一个就整包装不上。
        batch = net.BatchDownloader("资源文件", workers=32, source=self.source,
                                    cancel=self.cancel, log=self.log)
        for task in tasks:
            batch.add(**task)
        batch.run(progress=lambda done, total, got, need, name: self._progress(
            "下载资源文件", base_fraction + span * ((got / need) if need else (done / max(total, 1))),
            f"{done}/{total} {name}"))
        self.log("资源文件完成")
        self._materialise_virtual_assets(index, index_id, objects)

    def _materialise_virtual_assets(self, index: dict, index_id: str, objects: dict) -> None:
        """1.6 及更早版本需要把资源摆到 virtual/legacy 目录。"""
        virtual = index.get("virtual") or index.get("map_to_resources")
        if not virtual:
            return
        target = self.path("assets", "virtual" if index.get("virtual") else "legacy", index_id)
        os.makedirs(target, exist_ok=True)
        for name, info in objects.items():
            digest = info.get("hash")
            if not digest:
                continue
            source = self.path("assets", "objects", digest[:2], digest)
            dest = os.path.join(target, name.replace("/", os.sep))
            if os.path.exists(source) and not os.path.exists(dest):
                os.makedirs(os.path.dirname(dest), exist_ok=True)
                shutil.copy2(source, dest)

    # ------------------------------------------------------------------ 解压
    def ensure_logging_config(self, version_json: dict) -> str | None:
        """下载 log4j 配置，返回本地路径。"""
        client = (version_json.get("logging") or {}).get("client")
        if not client:
            return None
        file_info = client.get("file") or {}
        file_id = file_info.get("id")
        if not file_id or not file_info.get("url"):
            return None
        dest = self.path("assets", "log_configs", file_id)
        if not os.path.exists(dest):
            try:
                net.download_file(file_info["url"], dest, file_info.get("sha1"),
                                  file_info.get("size"), source=self.source, cancel=self.cancel)
            except Exception as error:  # noqa: BLE001
                self.log(f"日志配置下载失败：{error}")
                return None
        return dest

    def extract_natives(self, version_id: str) -> str:
        """把 natives jar 里的 dll 解到 versions/<id>/natives。

        解压中断会留下半个 natives 目录，所以不能「看见任意一个 dll 就当已完成」；
        用一个小标记文件记下当时解了哪些 jar，标记对不上就重新解一遍（覆盖同名文件）。
        """
        natives_dir = self.path("versions", version_id, "natives")
        os.makedirs(natives_dir, exist_ok=True)
        marker = os.path.join(natives_dir, ".minelight-natives.json")
        signature = sorted(os.path.basename(jar).lower() for jar in self._native_jars)
        if os.path.isdir(natives_dir):
            try:
                with open(marker, "r", encoding="utf-8") as handle:
                    recorded = json.load(handle)
                if isinstance(recorded, dict) and recorded.get("jars") == signature:
                    return natives_dir
            except (OSError, ValueError):
                pass
        extracted = 0
        missing = 0
        for jar in self._native_jars:
            if not os.path.exists(jar):
                missing += 1
                continue
            try:
                with zipfile.ZipFile(jar) as archive:
                    for member in archive.namelist():
                        if member.startswith("META-INF/"):
                            continue
                        if not member.lower().endswith(_NATIVE_SUFFIXES):
                            continue
                        archive.extract(member, natives_dir)
                        extracted += 1
            except (zipfile.BadZipFile, OSError) as error:
                missing += 1
                self.log(f"解压 {os.path.basename(jar)} 失败：{error}")
        if not missing:
            try:
                write_json(marker, {"jars": signature, "count": extracted})
            except OSError:
                pass
        return natives_dir

    # ------------------------------------------------------------- Java 运行时
    JAVA_RUNTIME_MARKER = ".minelight_runtime_ok"

    def _runtime_root(self, component: str) -> str:
        return self.path("runtime", component)

    def find_java(self, component: str | None = None) -> str | None:
        """找本机 java.exe。

        Mojang 运行时是固定的 runtime/<组件>/<平台>/bin/java.exe 三层结构，
        先按这个布局直接拼路径——以前是对整个 JRE 目录 os.walk 一遍，
        一次要走 3~5 万个文件、600ms 起步，而这一步在每次启动的必经路上。
        布局对不上（老版本、手工塞进去的）再退回遍历，行为不变。
        """
        runtime_dir = self.path("runtime")
        if not os.path.isdir(runtime_dir):
            return None
        key = (os.path.normcase(runtime_dir), component or "")
        cached = _JAVA_PATH_CACHE.get(key)
        if cached and os.path.exists(cached):
            return cached
        entries = [component] if component else sorted(os.listdir(runtime_dir))
        platform_key = runtime_platform_key()
        best = None
        for entry in entries:
            root = self._runtime_root(entry)
            if not os.path.isdir(root):
                continue
            for base in (os.path.join(root, platform_key, "bin"), os.path.join(root, "bin")):
                for name in ("java.exe", "javaw.exe"):
                    path = os.path.join(base, name)
                    if os.path.isfile(path):
                        candidate = (0 if name == "java.exe" else 1, path)
                        if best is None or candidate < best:
                            best = candidate
        if best is None:
            for entry in entries:
                root = self._runtime_root(entry)
                if not os.path.isdir(root):
                    continue
                for base, _dirs, files in os.walk(root):
                    if os.path.basename(base).lower() != "bin":
                        continue
                    for name in ("java.exe", "javaw.exe"):
                        if name in files:
                            candidate = (0 if name == "java.exe" else 1, os.path.join(base, name))
                            if best is None or candidate < best:
                                best = candidate
        if best is None:
            return None
        _JAVA_PATH_CACHE[key] = best[1]
        return best[1]

    def java_component(self, version_json: dict) -> str:
        info = version_json.get("javaVersion") or {}
        return info.get("component") or "jre-legacy"

    def _runtime_manifest(self, component: str, platform_key: str):
        """拉取 Java 运行时 all.json 与该组件的文件清单，返回 (manifest_url, manifest, root)。"""
        payload = json.loads(net.fetch_text(JAVA_RUNTIME_URL, source=self.source,
                                            cancel=self.cancel))
        entries = (payload.get(platform_key) or {}).get(component)
        if not entries:
            raise RuntimeError(f"Mojang 没有为 {platform_key} 提供 {component} 运行时")
        manifest_url = entries[0]["manifest"]["url"]
        manifest = json.loads(net.fetch_text(manifest_url, source=self.source,
                                             cancel=self.cancel))
        root = os.path.join(self._runtime_root(component), platform_key)
        return manifest_url, manifest, root

    @staticmethod
    def _runtime_tasks(manifest: dict, root: str) -> list[dict]:
        tasks = []
        for relative, info in (manifest.get("files") or {}).items():
            if info.get("type") != "file":
                continue
            raw = (info.get("downloads") or {}).get("raw")
            if not raw or not raw.get("url"):
                continue
            tasks.append({
                "url": raw["url"],
                "dest": os.path.join(root, relative.replace("/", os.sep)),
                "sha1": raw.get("sha1"),
                "size": raw.get("size"),
                "name": relative,
            })
        return tasks

    @staticmethod
    def _runtime_file_present(task: dict) -> bool:
        dest = task["dest"]
        if not os.path.exists(dest):
            return False
        size = task.get("size")
        return not size or os.path.getsize(dest) == size

    def _runtime_marker_ok(self, root: str, component: str, platform_key: str) -> bool:
        try:
            with open(os.path.join(root, self.JAVA_RUNTIME_MARKER), "r",
                      encoding="utf-8") as handle:
                data = json.load(handle)
        except (OSError, ValueError):
            return False
        return (data.get("ok") is True and data.get("component") == component
                and data.get("platform") == platform_key)

    def _write_runtime_marker(self, root: str, component: str, platform_key: str,
                              manifest_url: str, count: int) -> None:
        try:
            with open(os.path.join(root, self.JAVA_RUNTIME_MARKER), "w",
                      encoding="utf-8") as handle:
                json.dump({"ok": True, "component": component, "platform": platform_key,
                           "manifest_url": manifest_url, "count": count,
                           "ts": int(time.time())}, handle)
        except OSError:
            pass

    def ensure_java(self, component: str, progress=None) -> str:
        platform_key = runtime_platform_key()
        root = os.path.join(self._runtime_root(component), platform_key)
        existing = self.find_java(component)

        # 快路径：java.exe 存在且上次完整下载后写过完成标记，直接复用，不联网（离线也能启动）
        if existing and self._runtime_marker_ok(root, component, platform_key):
            self.log(f"复用已有 Java 运行时 {component}")
            return existing

        # 没有标记（旧版本下载的、或上次中断留下的半成品）：拉清单核对，缺啥补啥
        try:
            manifest_url, manifest, root = self._runtime_manifest(component, platform_key)
            tasks = self._runtime_tasks(manifest, root)
        except Exception:
            # 离线 / 清单拉取失败：本机已有 java.exe 时 best-effort 复用，别挡住启动
            if existing:
                self.log(f"无法核对 {component} 完整性（网络不可用），先复用已有 Java")
                return existing
            raise

        if existing and all(self._runtime_file_present(task) for task in tasks):
            self._write_runtime_marker(root, component, platform_key, manifest_url, len(tasks))
            self.log(f"复用已有 Java 运行时 {component}")
            return existing

        missing = [task for task in tasks if not self._runtime_file_present(task)]
        if existing:
            self.log(f"Java 运行时 {component} 不完整，补下载 {len(missing)}/{len(tasks)} 个文件")
        else:
            self.log(f"下载 Java 运行时 {component}（{len(tasks)} 个文件）")
        # 已有文件按大小跳过；对旧版遗留文件再做一次 sha1 校验，避免同尺寸坏文件被当成已下载
        # 运行时只有 400 来个文件但个头都不小，12 路够用，再高对单连接带宽没帮助
        batch = net.BatchDownloader("Java 运行时", workers=12, source=self.source,
                                    cancel=self.cancel, log=self.log,
                                    verify_existing=True)
        for task in tasks:
            batch.add(**task)
        batch.run(progress=progress)
        java = self.find_java(component)
        if not java:
            raise RuntimeError(f"{component} 运行时下载完成但没找到 java 可执行文件")
        self._write_runtime_marker(root, component, platform_key, manifest_url, len(tasks))
        self.log(f"Java 运行时就绪：{java}")
        return java


# ------------------------------------------------------------ 删除已装版本
def version_dir(game_dir: str, version_id: str) -> str:
    return os.path.join(game_dir, "versions", version_id)


def dir_size(path: str) -> int:
    total = 0
    for root, _dirs, files in os.walk(path):
        for name in files:
            try:
                total += os.path.getsize(os.path.join(root, name))
            except OSError:
                pass
    return total


def dependents(game_dir: str, version_id: str) -> list[str]:
    """列出 inheritsFrom 指向该版本的其它版本——删掉父版本，它们就启动不了。"""
    versions_root = os.path.join(game_dir, "versions")
    hits: list[str] = []
    if not os.path.isdir(versions_root):
        return hits
    for name in sorted(os.listdir(versions_root)):
        if name == version_id:
            continue
        meta = os.path.join(versions_root, name, name + ".json")
        if not os.path.exists(meta):
            continue
        try:
            with open(meta, "r", encoding="utf-8") as handle:
                data = json.load(handle)
        except (OSError, ValueError):
            continue
        if data.get("inheritsFrom") == version_id:
            hits.append(name)
    return hits


def valid_version_id(name: str) -> bool:
    """版本文件夹名是否合法：非空、不含路径分隔符和 Windows 非法字符。"""
    name = (name or "").strip()
    if not name or name in (".", ".."):
        return False
    if any(ch in name for ch in '\\/:*?"<>|'):
        return False
    if name.endswith(".") or name.endswith(" "):
        return False
    return True


def rename_version(game_dir: str, old_id: str, new_id: str) -> str:
    """重命名 versions/<old> → versions/<new>，同步改 json/jar 文件名和 json 里的 id。

    返回新 id。名字非法抛 ValueError，目标已存在抛 FileExistsError。
    """
    old_id = (old_id or "").strip()
    new_id = (new_id or "").strip()
    if not valid_version_id(new_id):
        raise ValueError(f"版本名不合法：{new_id!r}")
    if old_id == new_id:
        return new_id
    versions_root = os.path.abspath(os.path.join(game_dir, "versions"))
    old_dir = os.path.abspath(version_dir(game_dir, old_id))
    new_dir = os.path.abspath(version_dir(game_dir, new_id))
    if os.path.normcase(os.path.dirname(old_dir)) != os.path.normcase(versions_root):
        raise ValueError("旧版本目录不在 versions 下，拒绝重命名")
    if os.path.normcase(os.path.dirname(new_dir)) != os.path.normcase(versions_root):
        raise ValueError("新版本目录不在 versions 下，拒绝重命名")
    if not os.path.isdir(old_dir):
        raise FileNotFoundError(f"版本目录不存在：{old_dir}")
    if os.path.exists(new_dir):
        raise FileExistsError(f"已经有同名版本：{new_id}")
    os.rename(old_dir, new_dir)
    # 版本 json / jar 文件名跟着文件夹改
    for suffix in (".json", ".jar"):
        old_file = os.path.join(new_dir, old_id + suffix)
        new_file = os.path.join(new_dir, new_id + suffix)
        if os.path.isfile(old_file):
            os.rename(old_file, new_file)
    # json 内部的 id 字段也要改，否则启动器 / 安装器会按旧 id 找文件
    json_path = os.path.join(new_dir, new_id + ".json")
    if os.path.isfile(json_path):
        try:
            data = read_json(json_path)
            if isinstance(data, dict) and data.get("id") == old_id:
                data["id"] = new_id
                write_json(json_path, data)
        except (OSError, ValueError):
            pass
    return new_id


def remove_version(game_dir: str, version_id: str) -> tuple[str, int]:
    """删除 versions/<id> 整个目录，返回 (被删路径, 释放的字节数)。

    启动器用「版本隔离」：这个版本的 mods、saves、options、日志都放在
    versions/<id>/ 里面，所以整目录删掉就等于连它自己的模组和存档一起删。
    别的版本各有各的目录，互不影响。
    """
    if not version_id or any(token in version_id for token in ("/", "\\", "..")):
        raise ValueError(f"版本名不合法：{version_id!r}")
    versions_root = os.path.abspath(os.path.join(game_dir, "versions"))
    target = os.path.abspath(version_dir(game_dir, version_id))
    if os.path.normcase(os.path.dirname(target)) != os.path.normcase(versions_root):
        raise ValueError(f"拒绝删除 versions 目录之外的路径：{target}")
    if not os.path.isdir(target):
        raise FileNotFoundError(f"版本目录不存在：{target}")
    freed = dir_size(target)

    def _retry(func, path, _error):
        try:
            os.chmod(path, 0o666)
            func(path)
        except OSError:
            raise

    try:
        shutil.rmtree(target, onexc=_retry)
    except TypeError:
        shutil.rmtree(target, onerror=_retry)
    if os.path.isdir(target):
        raise OSError(f"版本目录没有删干净（可能被其它程序占用）：{target}")
    return target, freed
