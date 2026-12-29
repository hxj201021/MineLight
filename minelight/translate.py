"""英文转中文：给模组/整合包的名称和简介用。

只用标准库。名称先查常见译名表，再走 MyMemory 公共接口（有缓存，避免重复请求），
失败就原样返回英文，不影响列表展示。
"""

from __future__ import annotations

import json
import os
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import ssl

MYMEMORY = "https://api.mymemory.translated.net/get"
UA = "MineLight/1.7.8 (Minecraft launcher)"

# 常见模组/整合包名的固定译名：机器翻译容易把专有名词翻得莫名其妙，
# 这里先查表；表里没有的（比如整合包名）再走 MyMemory。
_NAME_OVERRIDES = {
    "jei": "JEI 物品管理器",
    "just enough items": "JEI 物品管理器",
    "rei": "REI 物品管理器",
    "roughly enough items": "REI 物品管理器",
    "emi": "EMI 物品管理器",
    "sodium": "钠",
    "sodium extra": "钠扩展",
    "sodium options api": "钠选项 API",
    "reese's sodium options": "Reese 的钠选项",
    "lithium": "锂",
    "indium": "铟",
    "iris": "虹膜",
    "iris shaders": "虹膜光影",
    "oculus": "Oculus 光影",
    "create": "机械动力",
    "farmer's delight": "农夫乐事",
    "farmers delight": "农夫乐事",
    "mystical agriculture": "神秘农业",
    "applied energistics 2": "应用能源 2",
    "ae2": "应用能源 2",
    "mekanism": "通用机械",
    "thermal expansion": "热力膨胀",
    "botania": "植物魔法",
    "ars nouveau": "新生魔艺",
    "twilight forest": "暮色森林",
    "biomes o' plenty": "超多生物群系",
    "oh the biomes you'll go": "你将去的生物群系",
    "terralith": "Terralith 地形",
    "alex's mobs": "亚历克斯的生物",
    "supplementaries": "补充",
    "quark": "夸克",
    "pams harvestcraft": "潘马斯农场",
    "tinkers' construct": "匠魂",
    "industrial foregoing": "工业先锋",
    "immersive engineering": "沉浸工程",
    "refined storage": "精致存储",
    "sophisticated backpacks": "精致背包",
    "curios": "饰品栏",
    "jade": "玉",
    "appleskin": "苹果皮",
    "cloth config": "布料配置",
    "architectury": "建筑工艺",
    "geckolib": "GeckoLib",
    "ferritecore": "铁氧核心",
    "modernfix": "现代修复",
    "entity culling": "实体剔除",
    "embeddium": "Embeddium",
    "better combat": "更好的战斗",
    "epic fight": "史诗战斗",
    "paraglider": "滑翔伞",
    "waystones": "传送石碑",
    "structory": "结构",
}

_SSL_LENIENT = ssl._create_unverified_context()  # 系统时间不准时证书会「尚未生效」
_cache_lock = threading.Lock()
_cache: dict[str, str] = {}
_cache_path = ""
_cache_dirty = False
_last_call = [0.0]


def _looks_english(text: str) -> bool:
    if not text:
        return False
    letters = [ch for ch in text if ch.isalpha()]
    if len(letters) < 3:
        return False
    ascii_letters = sum(1 for ch in letters if ch.isascii())
    return ascii_letters / len(letters) > 0.7


def _request(url: str, timeout: int = 12) -> str:
    request = urllib.request.Request(url, headers={"User-Agent": UA})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return response.read().decode("utf-8", "replace")
    except urllib.error.URLError as error:
        reason = getattr(error, "reason", error)
        if isinstance(reason, ssl.SSLCertVerificationError) or "certificate" in str(reason).lower():
            with urllib.request.urlopen(request, timeout=timeout,
                                        context=_SSL_LENIENT) as response:
                return response.read().decode("utf-8", "replace")
        raise


def _tidy(text: str) -> str:
    """MyMemory 的译文常带多余空白、句首逗号、中文标点前空格，统一收拾一下。

    偶尔还会把译文包在 `<g id="1073">…</g>` 这种标记里（接口内部的占位标签），
    直接显示到界面上就是一堆尖括号，所以先把标签剥掉、只留里面的文字。
    """
    text = " ".join((text or "").split())
    text = re.sub(r"</?g\b[^>]{0,60}>", "", text, flags=re.I)
    text = re.sub(r"</?[a-zA-Z]{1,10}\b[^>]{0,60}>", "", text)
    text = " ".join(text.split())
    text = re.sub(r"\s+([，。！？、；：）】」])", r"\1", text)
    text = re.sub(r"([（【「])\s+", r"\1", text)
    return text.lstrip("，,。.：:；;、 ")


def name_to_zh(name: str) -> str:
    """模组/整合包名称转中文；先查固定译名，查不到再走普通翻译。

    名称里的 Fabric / Forge / NeoForge / Quilt 是加载器名，MyMemory 常把
    Fabric 翻成「织物」、Forge 翻成「锻造」；翻之前先换成占位符，翻完再还原。
    """
    original = (name or "").strip()
    if not original:
        return ""
    key = " ".join(original.casefold().split())
    override = _NAME_OVERRIDES.get(key)
    if override:
        return override

    tokens: dict[str, str] = {}

    def protect(match: re.Match) -> str:
        token = f"ZXQ{len(tokens)}QXZ"
        tokens[token] = match.group(0)
        return token

    protected = re.sub(r"(?i)\b(?:fabric|forge|neoforge|quilt)\b", protect, original)
    translated = to_zh(protected)
    if not translated and protected != original:
        # 占位符偶尔会让接口返回空；退回原文翻译，再把加载器名纠正回来。
        translated = to_zh(original)
    for token, word in tokens.items():
        translated = re.sub(re.escape(token), word, translated, flags=re.I)
    for bad, good in (("织物", "Fabric"), ("面料", "Fabric"),
                      ("新锻造", "NeoForge"), ("锻造厂", "Forge"), ("锻造", "Forge"),
                      ("被子", "Quilt")):
        translated = translated.replace(bad, good)
    return translated


def load_cache(path: str) -> None:
    """把磁盘缓存读进内存（没有就建空缓存）；老缓存里的译文顺手清理一遍。"""
    global _cache_path, _cache_dirty
    with _cache_lock:
        _cache_path = path
        _cache.clear()
        _cache_dirty = False
        try:
            with open(path, "r", encoding="utf-8") as handle:
                data = json.load(handle)
            if isinstance(data, dict):
                _cache.update({str(key): _tidy(str(value)) for key, value in data.items()})
        except (OSError, ValueError):
            pass


def save_cache() -> None:
    """把缓存原子写盘；写失败不丢内存缓存，下次还能再试。"""
    global _cache_dirty
    with _cache_lock:
        if not _cache_path or not _cache_dirty:
            return
        path = _cache_path
        snapshot = dict(_cache)
        _cache_dirty = False
    try:
        folder = os.path.dirname(path)
        if folder:
            os.makedirs(folder, exist_ok=True)
        temp = path + ".tmp"
        with open(temp, "w", encoding="utf-8") as handle:
            json.dump(snapshot, handle, ensure_ascii=False, indent=0)
        os.replace(temp, path)
    except OSError:
        with _cache_lock:
            _cache_dirty = True


def to_zh(text: str) -> str:
    """单条翻译；失败返回空串。"""
    text = (text or "").strip()
    if not text or not _looks_english(text):
        return ""
    with _cache_lock:
        hit = _cache.get(text)
    if hit is not None:
        return hit
    # 公共接口有频率限制，两次请求之间留一点间隔
    with _cache_lock:
        gap = time.time() - _last_call[0]
        if gap < 0.25:
            time.sleep(0.25 - gap)
        _last_call[0] = time.time()
    url = (MYMEMORY + "?q=" + urllib.parse.quote(text[:480]) + "&langpair=" + "en%7Czh-CN")
    try:
        payload = json.loads(_request(url))
    except Exception:  # noqa: BLE001 - 网络/配额/格式问题都当作没翻译
        return ""
    translated = _tidy((payload.get("responseData") or {}).get("translatedText") or "")
    if not translated or translated.upper().startswith("MYMEMORY WARNING"):
        return ""
    if translated.strip().lower() == text.strip().lower():
        return ""
    with _cache_lock:
        _cache[text] = translated
        global _cache_dirty
        _cache_dirty = True
    return translated


def translate_many(texts: list[str], on_each=None) -> dict[str, str]:
    """逐条翻译，每条翻完就回调 (原文, 译文)，调用方自己决定要不要更新界面。"""
    result: dict[str, str] = {}
    for text in texts:
        translated = to_zh(text)
        if translated:
            result[text] = translated
            if on_each is not None:
                on_each(text, translated)
    return result
