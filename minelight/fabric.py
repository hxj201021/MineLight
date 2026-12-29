"""Fabric 加载器安装：用官方 profile JSON 生成一个 inheritsFrom 原版的子版本。"""

from __future__ import annotations

import json
import os

from . import net
from .launch import library_artifact
from .mojang import write_json

LOADER_LIST_URL = "https://meta.fabricmc.net/v2/versions/loader/{mc}"
PROFILE_URL = "https://meta.fabricmc.net/v2/versions/loader/{mc}/{loader}/profile/json"


def loader_versions(installer, mc_version: str) -> list[dict]:
    payload = json.loads(net.fetch_text(LOADER_LIST_URL.format(mc=mc_version),
                                        source=installer.source, cancel=installer.cancel))
    return payload if isinstance(payload, list) else []


def pick_loader(entries: list[dict], requested: str | None = None) -> str:
    if requested:
        for entry in entries:
            if (entry.get("loader") or {}).get("version") == requested:
                return requested
        raise ValueError(f"Fabric 没有 {requested} 这个加载器版本")
    for entry in entries:
        loader = entry.get("loader") or {}
        if loader.get("stable"):
            return loader["version"]
    if entries:
        return (entries[0].get("loader") or {}).get("version", "")
    raise ValueError("这个游戏版本没有可用的 Fabric 加载器")


def install(installer, mc_version: str, loader_version: str | None = None,
            on_stage=None) -> str:
    """装好 Vanilla + Fabric，返回可以启动的版本 id。"""
    stage = on_stage or (lambda *args, **kwargs: None)
    stage("检查原版", 0.0)
    if not installer.is_installed(mc_version):
        installer.install(mc_version)

    stage("获取 Fabric 版本列表", 0.04)
    entries = loader_versions(installer, mc_version)
    if not entries:
        raise RuntimeError(f"Fabric 不支持 Minecraft {mc_version}")
    chosen = pick_loader(entries, loader_version)
    installer.log(f"选定 Fabric 加载器 {chosen}")

    stage("拉取 Fabric 配置", 0.12)
    profile = json.loads(net.fetch_text(PROFILE_URL.format(mc=mc_version, loader=chosen),
                                        source=installer.source, cancel=installer.cancel))
    version_id = profile.get("id") or f"fabric-loader-{chosen}-{mc_version}"
    profile["id"] = version_id
    profile["type"] = "fabric"
    profile["inheritsFrom"] = mc_version
    profile["fabricLoader"] = chosen

    version_dir = os.path.join(installer.game_dir, "versions", version_id)
    os.makedirs(version_dir, exist_ok=True)
    write_json(os.path.join(version_dir, version_id + ".json"), profile)

    stage("下载 Fabric 组件", 0.2)
    batch = net.BatchDownloader("Fabric 组件", workers=8, source=installer.source,
                                cancel=installer.cancel, log=installer.log)
    queued = 0
    for library in profile.get("libraries") or []:
        info = library_artifact(library)
        if not info:
            continue
        relative, url, sha1, size = info
        batch.add(url=url,
                  dest=os.path.join(installer.game_dir, "libraries", relative.replace("/", os.sep)),
                  sha1=sha1, size=size, name=os.path.basename(relative))
        queued += 1
    installer.log(f"Fabric 组件 {queued} 个")
    batch.run(progress=lambda done, total, got, need, name: stage(
        "下载 Fabric 组件", 0.2 + 0.78 * ((got / need) if need else (done / max(total, 1))), name))
    stage("完成", 1.0, version_id)
    installer.log(f"Fabric 安装完成：{version_id}")
    return version_id
