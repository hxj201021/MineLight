"""Forge 安装：调用官方安装器（--installClient），再用我们自己的启动逻辑运行。"""

from __future__ import annotations

import json
import os
import re
import subprocess
import xml.etree.ElementTree as ET
import zipfile

from . import net
from .mojang import write_json

FORGE_MAVEN = "https://maven.minecraftforge.net"
METADATA_URL = f"{FORGE_MAVEN}/net/minecraftforge/forge/maven-metadata.xml"
INSTALLER_URL = FORGE_MAVEN + "/net/minecraftforge/forge/{full}/forge-{full}-installer.jar"

# NeoForge：官方仓库 maven.neoforged.net 国内经常连不上，net 里配了 BMCLAPI 的 /maven 镜像
NEO_MAVEN = "https://maven.neoforged.net/releases"
NEO_MIRROR = "https://bmclapi2.bangbang93.com/maven"
NEO_METADATA_URL = NEO_MAVEN + "/net/neoforged/neoforge/maven-metadata.xml"
NEO_LEGACY_METADATA_URL = NEO_MAVEN + "/net/neoforged/forge/maven-metadata.xml"

# 官方仓库和 BMCLAPI 镜像都连不上时，原始报错是 WinError 10060，用户看不懂；
# 包一层说明「这是线路问题」，并告诉他下一步能做什么。
NEO_HINT = ("NeoForge 的库仓库 maven.neoforged.net 和国内镜像都连不上（这条线路访问不到 neoforged）。"
            "可以在「设置」里填一个 HTTP 代理，或者换条网络再试。")


def _neo_fetch(url: str, installer) -> str:
    try:
        return net.fetch_text(url, source="mirror", cancel=installer.cancel)
    except net.DownloadError as error:
        raise net.DownloadError(f"{NEO_HINT}（原始错误：{error}）") from error


def _version_key(text: str):
    """纯数字段按数字排；带 beta/pre/rc 后缀的段排在同一个数字的正式版之前。

    老实现返回 int 和 str 混排的列表，遇到「21.1.0-beta」这种版本号会在排序时
    抛 TypeError（int 和 str 不能比较），这里统一成同构的三元组。
    """
    key = []
    for part in re.split(r"\.", text or ""):
        leading = re.match(r"(\d+)", part)
        number = int(leading.group(1)) if leading else 0
        # 正式版后缀权重 0，测试版（beta/pre/rc…）权重 -1，reverse 排序时正式版在前
        suffix = 0 if part.isdigit() else -1
        key.append((number, suffix, part.lower()))
    return key


def list_versions(installer, mc_version: str, limit: int = 40) -> list[str]:
    """列出某个 Minecraft 版本可用的 Forge 版本（从新到旧）。"""
    xml = net.fetch_text(METADATA_URL, source=installer.source, cancel=installer.cancel)
    root = ET.fromstring(xml)
    versions = []
    for element in root.iter("version"):
        text = (element.text or "").strip()
        if not text.startswith(mc_version + "-"):
            continue
        versions.append(text[len(mc_version) + 1:])
    versions.sort(key=_version_key, reverse=True)
    return versions[:limit]


def latest(installer, mc_version: str) -> str:
    versions = list_versions(installer, mc_version, limit=5)
    if not versions:
        raise RuntimeError(f"没有找到 Minecraft {mc_version} 的 Forge 版本")
    return versions[0]


def _ensure_launcher_profiles(game_dir: str) -> None:
    path = os.path.join(game_dir, "launcher_profiles.json")
    if os.path.exists(path):
        return
    write_json(path, {"profiles": {}, "settings": {"language": "zh_CN"},
                      "version": 3, "selectedProfile": ""})


def _scan_installed(game_dir: str, mc_version: str, needles=("forge",)) -> str | None:
    versions_dir = os.path.join(game_dir, "versions")
    if not os.path.isdir(versions_dir):
        return None
    candidates = []
    for name in os.listdir(versions_dir):
        meta = os.path.join(versions_dir, name, name + ".json")
        if not os.path.exists(meta):
            continue
        try:
            with open(meta, "r", encoding="utf-8") as handle:
                data = json.load(handle)
        except (OSError, ValueError):
            continue
        if str(data.get("inheritsFrom") or "") != mc_version:
            continue
        lowered = name.lower()
        if not any(needle in lowered for needle in needles):
            continue
        candidates.append(name)
    if not candidates:
        return None
    return sorted(candidates)[-1]


def _version_dirs(game_dir: str) -> set[str]:
    versions_dir = os.path.join(game_dir, "versions")
    if not os.path.isdir(versions_dir):
        return set()
    return {name for name in os.listdir(versions_dir)
            if os.path.exists(os.path.join(versions_dir, name, name + ".json"))}


def _new_version(game_dir: str, before: set[str]) -> str | None:
    """装完安装器后比对目录差异，比猜版本名可靠（Forge / NeoForge 命名各不相同）。"""
    added = _version_dirs(game_dir) - before
    if not added:
        return None
    return sorted(added)[-1]


def _reuse_version(game_dir: str, mc_version: str, token: str) -> str | None:
    """已经装过同一个加载器版本就复用，别为一个装好的版本再下一次安装器。"""
    versions_dir = os.path.join(game_dir, "versions")
    if not os.path.isdir(versions_dir):
        return None
    pattern = None
    if token:
        # 必须整段匹配：47.4.2 不能误判成已装的 47.4.28
        pattern = re.compile(r"(?<![0-9.])" + re.escape(token) + r"(?![0-9.])")
    for name in os.listdir(versions_dir):
        meta = os.path.join(versions_dir, name, name + ".json")
        if not os.path.exists(meta):
            continue
        try:
            with open(meta, "r", encoding="utf-8") as handle:
                data = json.load(handle)
        except (OSError, ValueError):
            continue
        if str(data.get("inheritsFrom") or "") != mc_version:
            continue
        if pattern and pattern.search(name):
            return name
    return None


# ------------------------------------------------------------------ NeoForge
def _neo_prefix(mc_version: str) -> str:
    """1.20.2 → 20.2，1.21 → 21.0，1.21.1 → 21.1（NeoForge 的版本号前缀）。"""
    parts = [part for part in mc_version.split(".") if part]
    if parts and parts[0] == "1":
        parts = parts[1:]
    if not parts:
        return "0.0"
    minor = parts[0]
    patch = parts[1] if len(parts) > 1 else "0"
    return f"{minor}.{patch}"


def neoforge_versions(installer, mc_version: str, limit: int = 40) -> list[str]:
    """列出某个 Minecraft 版本可用的 NeoForge 版本（从新到旧）。"""
    if mc_version == "1.20.1":
        xml = _neo_fetch(NEO_LEGACY_METADATA_URL, installer)
        root = ET.fromstring(xml)
        versions = []
        for element in root.iter("version"):
            text = (element.text or "").strip()
            if text.startswith(mc_version + "-"):
                versions.append(text[len(mc_version) + 1:])
        versions.sort(key=_version_key, reverse=True)
        return versions[:limit]

    xml = _neo_fetch(NEO_METADATA_URL, installer)
    root = ET.fromstring(xml)
    prefix = _neo_prefix(mc_version) + "."
    versions = []
    for element in root.iter("version"):
        text = (element.text or "").strip()
        if not text.startswith(prefix):
            continue
        rest = text[len(prefix):]
        if not rest or not rest.split(".")[0].isdigit():
            continue
        versions.append(text)
    versions.sort(key=_version_key, reverse=True)
    return versions[:limit]


def latest_neoforge(installer, mc_version: str) -> str:
    versions = neoforge_versions(installer, mc_version, limit=5)
    if not versions:
        raise RuntimeError(f"没有找到 Minecraft {mc_version} 的 NeoForge 版本")
    return versions[0]


def neoforge_target(mc_version: str, version: str) -> tuple[str, str]:
    """返回 (仓库里的版本号, 安装器 jar 的名字)。1.20.1 时代用的是 net/neoforged/forge。"""
    if mc_version == "1.20.1":
        full = version if version.startswith("1.20.1-") else f"1.20.1-{version}"
        return full, f"forge-{full}-installer.jar"
    return version, f"neoforge-{version}-installer.jar"


def _run_installer(installer, jar_path: str, mc_version: str, java_path: str | None,
                   label: str, stage, before: set[str]) -> str:
    stage(f"运行 {label} 安装器（这一步可能要几分钟）", 0.12)
    if not java_path:
        java_path = installer.ensure_java(installer.java_component(
            installer.get_version_json(mc_version)))
    command = [java_path, "-jar", jar_path, "--installClient", installer.game_dir]
    installer.log(" ".join(f'"{part}"' if " " in part else part for part in command))
    try:
        completed = subprocess.run(
            command, cwd=installer.game_dir, capture_output=True, text=True,
            timeout=1800, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except subprocess.TimeoutExpired as error:
        raise RuntimeError(f"{label} 安装器超时（30 分钟），可能是网络卡住了") from error

    output = (completed.stdout or "") + (completed.stderr or "")
    tail = "\n".join(output.strip().splitlines()[-12:])
    for line in output.strip().splitlines()[-30:]:
        installer.log("  " + line)

    installed = _new_version(installer.game_dir, before) \
        or _scan_installed(installer.game_dir, mc_version)
    if completed.returncode != 0 or not installed:
        raise RuntimeError(f"{label} 安装器退出码 {completed.returncode}，"
                           f"没有生成版本目录。\n{tail}")
    return installed


def _patch_installer(source: str, target: str) -> int:
    """把安装器里指向 maven.neoforged.net 的地址改写成 BMCLAPI 镜像。

    NeoForge 的官方仓库国内直连不通，但 BMCLAPI 的 /maven 是同一份内容；
    安装器读的是 jar 内嵌的 install_profile.json / version.json，改写后照常安装。
    """
    import zipfile

    replaced = 0
    with zipfile.ZipFile(source) as src, \
            zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as dst:
        for item in src.infolist():
            data = src.read(item.filename)
            if item.filename.lower().endswith((".json", ".txt", ".properties")):
                text = data.decode("utf-8", "ignore")
                if "neoforged.net" in text:
                    for old in ("https://maven.neoforged.net/releases",
                                "https://maven.neoforged.net",
                                "https://mirrors.neoforged.net"):
                        text = text.replace(old, NEO_MIRROR)
                    data = text.encode("utf-8")
                    replaced += 1
            dst.writestr(item, data)
    return replaced


def install_neoforge(installer, mc_version: str, neoforge_version: str | None = None,
                     java_path: str | None = None, on_stage=None) -> str:
    """装 NeoForge：下载官方安装器跑 --installClient，和我们自己的启动逻辑配套。"""
    stage = on_stage or (lambda *args, **kwargs: None)
    stage("准备原版", 0.0)
    if not installer.is_installed(mc_version):
        installer.install(mc_version)
    if not neoforge_version:
        stage("查询 NeoForge 版本", 0.03)
        neoforge_version = latest_neoforge(installer, mc_version)

    maven_version, jar_name = neoforge_target(mc_version, neoforge_version)
    reuse = _reuse_version(installer.game_dir, mc_version, neoforge_version)
    if reuse:
        installer.log(f"NeoForge {reuse} 已经装好，直接复用")
        stage("解析 NeoForge 版本", 0.9, reuse)
        return reuse
    installer.log(f"准备安装 NeoForge {maven_version}")
    _ensure_launcher_profiles(installer.game_dir)
    before = _version_dirs(installer.game_dir)

    artifact = "forge" if mc_version == "1.20.1" else "neoforge"
    jar_path = os.path.join(installer.game_dir, "neoforge-installer.jar")
    stage("下载 NeoForge 安装器", 0.06)
    net.download_file(f"{NEO_MAVEN}/net/neoforged/{artifact}/{maven_version}/{jar_name}",
                      jar_path, source=installer.source, cancel=installer.cancel,
                      retries=4)
    installer.log(f"安装器已下载：{os.path.basename(jar_path)}")

    patched = os.path.join(installer.game_dir, "neoforge-installer-mirror.jar")
    stage("准备安装器（走国内镜像）", 0.09)
    # 镜像本身不通时改写地址只会让安装器去连一个死主机，这时候保持官方地址
    if net.mirror_available():
        try:
            count = _patch_installer(jar_path, patched)
            installer.log(f"安装器下载地址已切到镜像（{count} 个文件）")
            run_jar = patched
        except (OSError, zipfile.BadZipFile) as error:
            installer.log(f"改写安装器失败，直接用原版：{error}")
            run_jar = jar_path
    else:
        installer.log("镜像不可用，安装器保持官方地址")
        run_jar = jar_path

    installed = _run_installer(installer, run_jar, mc_version, java_path, "NeoForge",
                               stage, before)
    stage("解析 NeoForge 版本", 0.9, installed)
    installer.log(f"NeoForge 安装完成：{installed}")
    return installed


def install(installer, mc_version: str, forge_version: str | None = None,
            java_path: str | None = None, on_stage=None) -> str:
    stage = on_stage or (lambda *args, **kwargs: None)
    stage("准备原版", 0.0)
    if not installer.is_installed(mc_version):
        installer.install(mc_version)
    if not forge_version:
        stage("查询 Forge 版本", 0.03)
        forge_version = latest(installer, mc_version)

    full = f"{mc_version}-{forge_version}"
    reuse = _reuse_version(installer.game_dir, mc_version, forge_version)
    if reuse:
        installer.log(f"Forge {reuse} 已经装好，直接复用")
        stage("解析 Forge 版本", 0.9, reuse)
        return reuse
    installer.log(f"准备安装 Forge {full}")
    _ensure_launcher_profiles(installer.game_dir)

    jar_path = os.path.join(installer.game_dir, "forge-installer.jar")
    stage("下载 Forge 安装器", 0.06)
    before = _version_dirs(installer.game_dir)
    net.download_file(INSTALLER_URL.format(full=full), jar_path,
                      source=installer.source, cancel=installer.cancel, retries=4)
    installer.log(f"安装器已下载：{os.path.basename(jar_path)}")

    installed = _run_installer(installer, jar_path, mc_version, java_path, "Forge",
                               stage, before)
    stage("解析 Forge 版本", 0.9, installed)
    installer.log(f"Forge 安装完成：{installed}")
    return installed
