"""模组封面图：下载并统一转成 PNG，方便 Tk 8.6 直接显示。

Modrinth 的图标多半是 webp（Tk 读不了），所以：
- 已经是 PNG 的直连下载；
- webp 走公共图片代理转成 64x64 PNG（不加这个代理，绝大多数封面根本显示不出来）。
下载结果缓存到本地，同一个模组只下一次。
"""

from __future__ import annotations

import os
import ssl
import urllib.error
import urllib.parse
import urllib.request

UA = "MineLight/1.7.8 (Minecraft launcher)"
PROXY = "https://images.weserv.nl/?url="
SIZE = 64
_SSL_LENIENT = ssl._create_unverified_context()


def _read(url: str, timeout: int = 20) -> bytes:
    request = urllib.request.Request(url, headers={"User-Agent": UA})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return response.read()
    except urllib.error.URLError as error:
        reason = getattr(error, "reason", error)
        if isinstance(reason, ssl.SSLCertVerificationError) or "certificate" in str(reason).lower():
            with urllib.request.urlopen(request, timeout=timeout,
                                        context=_SSL_LENIENT) as response:
                return response.read()
        raise


def _proxy_url(icon_url: str, size: int = SIZE) -> str:
    """把任意图片地址交给代理，让它按 PNG 输出。"""
    bare = icon_url.split("://", 1)[-1]          # 去掉 https://
    query = urllib.parse.quote(bare, safe="")
    return f"{PROXY}{query}&output=png&w={size}&h={size}&fit=cover&n=-1"


def fetch_icon(icon_url: str, cache_dir: str, name: str, size: int = SIZE) -> str | None:
    """下载封面并返回本地 PNG 路径；失败返回 None（界面自己画占位图）。

    size 默认 64（列表用），详情面板要 96 就传 96，缓存文件名会带尺寸后缀。
    """
    if not icon_url:
        return None
    os.makedirs(cache_dir, exist_ok=True)
    safe = "".join(ch for ch in name if ch.isalnum() or ch in "-_")[:48] or "icon"
    suffix = ".png" if size == SIZE else f"_{size}.png"
    target = os.path.join(cache_dir, safe + suffix)
    if os.path.exists(target) and os.path.getsize(target) > 0:
        return target

    candidates = []
    if icon_url.lower().endswith(".png") and size == SIZE:
        candidates.append(icon_url)
    candidates.append(_proxy_url(icon_url, size))

    for candidate in candidates:
        try:
            blob = _read(candidate)
        except Exception:  # noqa: BLE001 - 封面失败不影响功能
            continue
        if not blob.startswith(b"\x89PNG"):
            continue
        temp = target + ".part"
        try:
            with open(temp, "wb") as handle:
                handle.write(blob)
            os.replace(temp, target)
        except OSError:
            return None
        return target
    return None
