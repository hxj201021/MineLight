"""Quilt 加载器安装：和 Fabric 一样走官方 meta 的 profile JSON，生成 inheritsFrom 子版本。"""

from __future__ import annotations

import os
import re

from . import net
from .launch import library_artifact
from .mojang import write_json

LIST_URL = "https://meta.quiltmc.org/v3/versions/loader/{mc}"
PROFILE_URL = "https://meta.quiltmc.org/v3/versions/loader/{mc}/{loader}/profile/json"


def _version_key(text: str):
    """0.23.1 这种按数字比大小，别按字符串排。

    版本号里可能混着 beta/rc 段，列表里 int 和 str 直接比较会抛 TypeError，
    这里统一成 (数字, 是否正式版, 原文) 的同构元组。
    """
    key = []
    for part in re.split(r"[.\-+]", text or ""):
        leading = re.match(r"(\d+)", part)
        number = int(leading.group(1)) if leading else 0
        suffix = 0 if part.isdigit() else -1
        key.append((number, suffix, part.lower()))
    return key


def loader_versions(installer, mc_version: str) -> list[dict]:
    payload = net.fetch_json(LIST_URL.format(mc=mc_version), retries=3,
                             cancel=installer.cancel)
    return payload if isinstance(payload, list) else []


def pick_loader(entries: list[dict], requested: str | None = None) -> str:
    versions = []
    for entry in entries:
        version = (entry.get("loader") or {}).get("version") or ""
        if version:
            versions.append(version)
    if requested:
        if requested in versions:
            return requested
        raise ValueError(f"Quilt 没有 {requested} 这个加载器版本")
    if not versions:
        raise ValueError("这个游戏版本没有可用的 Quilt 加载器")
    return sorted(versions, key=_version_key, reverse=True)[0]


def install(installer, mc_version: str, loader_version: str | None = None,
            on_stage=None) -> str:
    """装好 Vanilla + Quilt，返回可以启动的版本 id。"""
    stage = on_stage or (lambda *args, **kwargs: None)
    stage("检查原版", 0.0)
    if not installer.is_installed(mc_version):
        installer.install(mc_version)

    chosen = loader_version or ""
    if not chosen:
        stage("获取 Quilt 版本列表", 0.04)
        entries = loader_versions(installer, mc_version)
        if not entries:
            raise RuntimeError(f"Quilt 不支持 Minecraft {mc_version}")
        chosen = pick_loader(entries)

    stage("拉取 Quilt 配置", 0.12)
    profile = net.fetch_json(PROFILE_URL.format(mc=mc_version, loader=chosen),
                             retries=3, cancel=installer.cancel)
    if not isinstance(profile, dict) or not profile.get("libraries"):
        raise RuntimeError(f"Quilt 没有为 {mc_version} / {chosen} 提供启动配置")
    version_id = profile.get("id") or f"quilt-loader-{chosen}-{mc_version}"
    profile["id"] = version_id
    profile["type"] = "quilt"
    profile["inheritsFrom"] = mc_version
    profile["quiltLoader"] = chosen

    version_dir = os.path.join(installer.game_dir, "versions", version_id)
    os.makedirs(version_dir, exist_ok=True)
    write_json(os.path.join(version_dir, version_id + ".json"), profile)
    installer.log(f"选定 Quilt 加载器 {chosen}")

    stage("下载 Quilt 组件", 0.2)
    batch = net.BatchDownloader("Quilt 组件", workers=8, source=installer.source,
                                cancel=installer.cancel, log=installer.log)
    queued = 0
    for library in profile.get("libraries") or []:
        info = library_artifact(library)
        if not info:
            continue
        relative, url, sha1, size = info
        batch.add(url=url,
                  dest=os.path.join(installer.game_dir, "libraries",
                                    relative.replace("/", os.sep)),
                  sha1=sha1, size=size, name=os.path.basename(relative))
        queued += 1
    installer.log(f"Quilt 组件 {queued} 个")
    batch.run(progress=lambda done, total, got, need, name: stage(
        "下载 Quilt 组件", 0.2 + 0.78 * ((got / need) if need else (done / max(total, 1))),
        name))
    stage("完成", 1.0, version_id)
    installer.log(f"Quilt 安装完成：{version_id}")
    return version_id
