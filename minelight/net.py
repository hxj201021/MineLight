"""网络层：并发下载、SHA1 校验、镜像回退、取消支持。

只依赖标准库，方便 PyInstaller 打包成单个 exe。
"""

from __future__ import annotations

import hashlib
import http.client
import json
import os
import socket
import ssl
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed, TimeoutError as FuturesTimeoutError

UA = "MineLight/2.0.6"
TIMEOUT = 40
CHUNK = 262144

_LOCAL = threading.local()
_SSL_CONTEXT = ssl.create_default_context()

# 官方地址 -> BMCLAPI 镜像地址（国内网络下提速用，可选）
_MIRROR_RULES = (
    ("https://piston-meta.mojang.com", "https://bmclapi2.bangbang93.com"),
    # Java 运行时文件、版本 jar 等都在 piston-data 上，国内直连偶发读超时，走镜像兜底
    ("https://piston-data.mojang.com", "https://bmclapi2.bangbang93.com"),
    ("https://launchermeta.mojang.com", "https://bmclapi2.bangbang93.com"),
    ("https://launcher.mojang.com", "https://bmclapi2.bangbang93.com"),
    ("https://libraries.minecraft.net", "https://bmclapi2.bangbang93.com/maven"),
    ("https://resources.download.minecraft.net", "https://bmclapi2.bangbang93.com/assets"),
    ("https://maven.minecraftforge.net", "https://bmclapi2.bangbang93.com/maven"),
    ("https://files.minecraftforge.net", "https://bmclapi2.bangbang93.com/forge"),
    ("https://meta.fabricmc.net", "https://bmclapi2.bangbang93.com/fabric-meta"),
    ("https://maven.fabricmc.net", "https://bmclapi2.bangbang93.com/maven"),
    # NeoForge 官方仓库在国内经常连不上，BMCLAPI 有 /maven 代理
    ("https://maven.neoforged.net/releases", "https://bmclapi2.bangbang93.com/maven"),
    ("https://maven.neoforged.net", "https://bmclapi2.bangbang93.com/maven"),
)


class Cancelled(Exception):
    """用户取消。"""


class DownloadError(Exception):
    """下载或校验失败。"""


class _RenameFailed(DownloadError):
    """文件已下载并校验通过，但最后原子替换被本地占用/权限挡住。

    与网络错误区分：这种情况不该换镜像、不该把主机标记为不可用，也不该整文件重下。
    """


def mirror_url(url: str) -> str:
    for official, mirror in _MIRROR_RULES:
        if url.startswith(official):
            return mirror + url[len(official):]
    return url


# 这些官方地址在国内基本连不上（TCP 都握不上手），或明显慢 / 间歇读超时：
# 例如 Fabric meta 实测官方要 6.6s、测试里还撞过 45s 读超时，而 BMCLAPI
# /fabric-meta 镜像只要 0.3~0.7s。别先等它超时，直接先走镜像；镜像没有该文件
# （404）时调用方会自动回退官方，不会漏下载。
_PREFER_MIRROR = (
    "https://maven.neoforged.net",
    "https://meta.fabricmc.net",
    # 资源对象（音效/贴图/多语言 json）在 resources.download.minecraft.net，
    # 国内直连大文件容易读超时（2.0.6 实测 5404 个资源里 8 个较大文件超时）；
    # BMCLAPI 的 /assets 镜像稳定，auto 下也优先走镜像，镜像 404/失败再回退官方。
    "https://resources.download.minecraft.net",
)

# 本次运行里连不上的主机：第一次失败后记下来，后面同主机的文件直接走镜像，
# 不用每个文件都重新等一遍超时（以前每个文件最多白等 3×40 秒）。
_DEAD_HOSTS: set[str] = set()
_DEAD_LOCK = threading.Lock()

# 镜像主机自身的存活状态。以前这里只记「官方主机连不上」，可失败的是镜像主机
# (bmclapi2.bangbang93.com)，判断时却拿官方 host 去比，永远不命中 —— 结果镜像挂了
# 以后每个文件仍然先试一遍镜像、白等一次读超时。下载 Java 运行时 / 资源这种几百个
# 小文件的场景会被拖成几十分钟。现在镜像失败或探活不通就进 10 分钟冷却，冷却期内
# 全部直接走官方。
_MIRROR_HOSTS = {"bmclapi2.bangbang93.com"}
_MIRROR_DOWN_UNTIL = 0.0
_MIRROR_PROBED_AT = 0.0
_MIRROR_COOLDOWN = 600.0     # 镜像判定不通后，10 分钟内不再尝试
_MIRROR_PROBE_TTL = 60.0     # 探活结论的复用窗口
_MIRROR_PROBE_TIMEOUT = 2.5  # 镜像 TCP 探活超时（握手都过不去就没必要等读超时）
_MIRROR_TRY_TIMEOUT = 12     # 镜像候选单次请求超时，比官方短，死了也不拖

# 自动测速（PCL 同款「自动选择最优下载源」）：
# 对官方 / BMCLAPI 两个源各拉前 1.5MB，比速度；结论 10 分钟内复用。
BENCH_URLS = {
    "official": "https://piston-meta.mojang.com/mc/game/version_manifest_v2.json",
    "mirror": "https://bmclapi2.bangbang93.com/mc/game/version_manifest_v2.json",
}
BENCH_BYTES = 1_500_000
BENCH_TIMEOUT = 6
# 每个源最多测 5 秒：慢源不会拖很久，按这 5 秒收到的字节算速度
BENCH_MAX_SECONDS = 4
BENCH_TTL = 600
# 两个源都没测通：这段时间内不再重测（网络恢复后最多等 3 分钟）
BENCH_FAIL_TTL = 180
# 镜像要快过官方 15% 以上才切，避免网络抖动来回横跳
BENCH_MARGIN = 0.15

_AUTO_LOCK = threading.Lock()
_AUTO_PICK = ""
_AUTO_PICK_AT = 0.0
# 两个源都没测通时记个时间，短期内别再测：离线状态下每下一个文件都来一轮
# 「等 2.5 s 镜像探测 + 6 s 官方探测」会把下载拖成几十倍。
_AUTO_FAIL_AT = 0.0
_AUTO_BENCH: dict = {}


# 全局代理（设置里填的那个），留空表示用系统默认设置
_PROXY = ""
# 代理是否真的可用：配置了但端口连不上（比如 Clash 没开）时临时回退直连，避免全网请求全挂
_PROXY_ACTIVE = True
_PROXY_FALLBACK = ""


def _proxy_endpoint(address: str) -> tuple[str, int]:
    """从代理地址解析 (host, port)，缺省端口按 http 代理 8080。"""
    parsed = urllib.parse.urlsplit(address if "://" in address else "http://" + address)
    host = parsed.hostname or "127.0.0.1"
    port = parsed.port or 8080
    return host, port


def _proxy_reachable(address: str, timeout: float = 0.6) -> bool:
    """TCP 探活代理端口。本地代理（Clash / v2rayN）没启动时会立即拒绝连接。

    本地地址（127.0.0.1 / localhost）走 0.15 秒短超时的直连探测：某些防火墙 / 安全软件
    会把到「未监听端口」的连接静默丢弃而不是回 RST，一次探活就得等满 0.6 秒，启动时
    白白拖慢一秒。本地环回握手是毫秒级的，0.15 秒足够判定「是不是真的没人听」。
    """
    try:
        host, port = _proxy_endpoint(address)
    except (OSError, ValueError):
        return False
    if host in ("127.0.0.1", "::1", "localhost", "0.0.0.0"):
        for family, target in ((socket.AF_INET, "127.0.0.1"), (socket.AF_INET6, "::1")):
            try:
                with socket.socket(family, socket.SOCK_STREAM) as sock:
                    sock.settimeout(0.15)
                    sock.connect((target, port))
                    return True
            except OSError:
                continue
        return False
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def set_proxy(address: str) -> str:
    """设置下载代理，返回规范化后的地址（始终返回用户配置值，便于原样写回 config）。

    只支持 http 代理（Clash / v2rayN 之类都能开一个 HTTP 端口，比如 7890）。
    留空则回到系统默认（Windows 系统代理、HTTP_PROXY 环境变量都会被自动使用）。
    配置了代理但端口连不上时（代理工具没开），自动临时改用直连，避免所有下载 / 搜索
    都因 WinError 10061 失败；把代理工具打开后，在设置里重新保存一次即可恢复走代理。
    """
    global _PROXY, _PROXY_ACTIVE, _PROXY_FALLBACK
    address = (address or "").strip()
    if address and "://" not in address:
        address = "http://" + address
    _PROXY = address
    _PROXY_FALLBACK = ""
    if not address:
        urllib.request.install_opener(None)  # 恢复默认（仍会读系统代理 / 环境变量）
        _PROXY_ACTIVE = True
        return address
    if _proxy_reachable(address):
        handler = urllib.request.ProxyHandler({"http": address, "https": address})
        urllib.request.install_opener(urllib.request.build_opener(handler))
        _PROXY_ACTIVE = True
    else:
        # 代理端口不可达：装一个空 ProxyHandler 的 opener 强制直连，不读系统 / 环境代理
        urllib.request.install_opener(
            urllib.request.build_opener(urllib.request.ProxyHandler({}))
        )
        _PROXY_ACTIVE = False
        _PROXY_FALLBACK = (
            f"代理 {address} 无法连接（代理工具可能未启动），已临时改用直连"
        )
    return address


def proxy() -> str:
    return _PROXY


def proxy_active() -> bool:
    """当前是否真的在走配置的代理（False = 配置了但不可达、已回退直连）。"""
    return _PROXY_ACTIVE


def proxy_fallback_reason() -> str:
    return _PROXY_FALLBACK


def _host_of(url: str) -> str:
    try:
        return urllib.parse.urlsplit(url).hostname or ""
    except ValueError:
        return ""


def _host_is_dead(url: str) -> bool:
    host = _host_of(url)
    with _DEAD_LOCK:
        return bool(host) and host in _DEAD_HOSTS


def _mark_host_dead(url: str) -> None:
    host = _host_of(url)
    if not host:
        return
    if host in _MIRROR_HOSTS:
        _cool_down_mirror()
        return
    with _DEAD_LOCK:
        _DEAD_HOSTS.add(host)


def _is_mirror(url: str) -> bool:
    return _host_of(url) in _MIRROR_HOSTS


def _cool_down_mirror() -> None:
    global _MIRROR_DOWN_UNTIL
    _MIRROR_DOWN_UNTIL = max(_MIRROR_DOWN_UNTIL, time.time() + _MIRROR_COOLDOWN)


def _mirror_usable() -> bool:
    """镜像主机现在值不值得试：先 TCP 探活（2.5 秒），不通就冷却 10 分钟。"""
    global _MIRROR_DOWN_UNTIL, _MIRROR_PROBED_AT
    now = time.time()
    if now < _MIRROR_DOWN_UNTIL:
        return False
    if _MIRROR_PROBED_AT and now - _MIRROR_PROBED_AT < _MIRROR_PROBE_TTL:
        return True
    _MIRROR_PROBED_AT = now
    # 探活放进独立线程并只等 3 秒：bmclapi 这类域名在本机 DNS 可能要解析十几秒，
    # 光靠 socket 超时挡不住解析阶段，会把界面上的「获取版本列表」卡住。
    outcome = {"ok": False}

    def probe() -> None:
        try:
            with socket.create_connection(("bmclapi2.bangbang93.com", 443),
                                          timeout=_MIRROR_PROBE_TIMEOUT):
                outcome["ok"] = True
        except OSError:
            pass

    worker = threading.Thread(target=probe, name="minelight-mirror-probe", daemon=True)
    worker.start()
    worker.join(_MIRROR_PROBE_TIMEOUT + 0.5)
    if outcome["ok"]:
        return True
    _MIRROR_DOWN_UNTIL = now + _MIRROR_COOLDOWN
    return False


def _candidate_timeout(candidate: str, timeout: float) -> float:
    """镜像候选给更短的超时：镜像坏了不该让官方下载陪等一轮。"""
    if _is_mirror(candidate):
        return min(timeout, _MIRROR_TRY_TIMEOUT)
    return timeout


def mirror_available() -> bool:
    """对外暴露：镜像主机现在能不能用（给 forge 这类“要不要改写安装器地址”的判断用）。"""
    return _mirror_usable()


def _fatal_for_candidate(error: Exception) -> bool:
    """这个错误是不是「换下一个地址，别在这儿重试」。

    连不上 / 超时 / 域名解析失败：重试同一个地址只是白等；
    404 / 403：本来就没有或不让下，也别重试。
    """
    if isinstance(error, urllib.error.HTTPError):
        return error.code in (403, 404, 410)
    if isinstance(error, (socket.timeout, TimeoutError)):
        return True
    if isinstance(error, urllib.error.URLError):
        return True
    return isinstance(error, OSError)


_URL_SAFE = "/:@!$&'()*+,;=%-._~?#[]"


def encode_url(url: str) -> str:
    """把 URL 里的空格、中文转成 %XX；已经是 %XX 的保持原样，避免二次编码。

    整合包里的文件地址经常直接带空格（例如光影包
    ``Chocapic13 V6 Medium.zip``），http.client 会直接拒绝这种 URL。
    """
    if not url:
        return url
    return urllib.parse.quote(url, safe=_URL_SAFE)


def sha1_file(path: str) -> str:
    digest = hashlib.sha1()
    with open(path, "rb") as handle:
        for block in iter(lambda: handle.read(CHUNK), b""):
            digest.update(block)
    return digest.hexdigest()


def _attempt_urls(url: str, source: str):
    if source == "official":
        return [url]
    mirror = mirror_url(url)
    if mirror == url:
        return [url]
    # 镜像主机当前不通（探活失败 / 刚失败过）：只走官方，别让每个文件都陪等一次超时
    if not _mirror_usable():
        return [url]
    if source == "mirror":
        return list(dict.fromkeys([mirror, url]))
    # 已知在国内连不上 / 明显慢的主机，或本次运行已判死的主机：无论全局测速结论
    # 如何都先镜像。测速只测了 Mojang 源，不能代表 Fabric / Forge 等其它主机的快慢；
    # 否则测速一旦选了官方，Fabric meta 这类慢主机仍会先白等官方超时。
    if _host_is_dead(url) or url.startswith(_PREFER_MIRROR):
        return [mirror, url]
    # auto：其余主机按测速结论（10 分钟内有效）
    if _AUTO_PICK == "mirror":
        return [mirror, url]
    if _AUTO_PICK == "official":
        return [url, mirror]
    # 还没测速：官方优先；失败后由调用方自动切镜像
    return [url, mirror]


def fetch_text(url: str, retries: int = 3, source: str = "auto", timeout: int = TIMEOUT,
               cancel: threading.Event | None = None) -> str:
    """拉取文本/JSON 内容，自动重试并在失败后回退镜像。"""
    url = encode_url(url)
    if source == "auto":
        ensure_auto_pick(cancel)
    last_error: Exception | None = None
    for candidate in _attempt_urls(url, source):
        for attempt in range(retries):
            if cancel is not None and cancel.is_set():
                raise Cancelled()
            try:
                request = urllib.request.Request(candidate, headers={"User-Agent": UA})
                with urllib.request.urlopen(request, timeout=_candidate_timeout(candidate, timeout)) as response:
                    return response.read().decode("utf-8", "replace")
            except Exception as error:  # noqa: BLE001 - 网络异常统一重试
                last_error = error
                if _fatal_for_candidate(error):
                    if not isinstance(error, urllib.error.HTTPError):
                        _mark_host_dead(candidate)
                    break
                time.sleep(min(1.2 * (attempt + 1), 4))
    raise DownloadError(f"请求失败 {url}：{last_error}")


def _read_body(response) -> bytes:
    """读响应体，处理 gzip / deflate，省流量（CurseForge 的接口一次能小十倍）。"""
    raw = response.read()
    encoding = (response.headers.get("Content-Encoding") or "").lower()
    if encoding == "gzip":
        import gzip
        try:
            return gzip.decompress(raw)
        except OSError:
            return raw
    if encoding == "deflate":
        import zlib
        try:
            return zlib.decompress(raw)
        except zlib.error:
            return raw
    return raw


def fetch_json(url: str, headers: dict | None = None, retries: int = 3,
               timeout: int = TIMEOUT, cancel: threading.Event | None = None):
    """带自定义请求头的 JSON 拉取，压缩传输 + 证书兜底（本机时间不准时也能通）。"""
    url = encode_url(url)
    last_error: Exception | None = None
    merged = {"User-Agent": UA, "Accept": "application/json",
              "Accept-Encoding": "gzip, deflate"}
    merged.update(headers or {})
    for attempt in range(retries):
        if cancel is not None and cancel.is_set():
            raise Cancelled()
        try:
            request = urllib.request.Request(url, headers=merged)
            with urllib.request.urlopen(request, timeout=timeout) as response:
                body = _read_body(response)
            return json.loads(body.decode("utf-8", "replace"))
        except Exception as error:  # noqa: BLE001
            last_error = error
            if _is_cert_error(error):
                try:
                    context = ssl._create_unverified_context()  # noqa: S323
                    request = urllib.request.Request(url, headers=merged)
                    with urllib.request.urlopen(request, timeout=timeout,
                                                context=context) as response:
                        body = _read_body(response)
                    return json.loads(body.decode("utf-8", "replace"))
                except Exception as inner:  # noqa: BLE001
                    last_error = inner
            time.sleep(min(1.5 * (attempt + 1), 5))
    raise DownloadError(f"请求失败 {url}：{last_error}")


def _keepalive_connection(netloc: str):
    """每个线程复用一个 HTTPS 连接，几千个小文件时能省掉握手开销。

    http.client 的 HTTPSConnection 没有公开的 netloc 属性，不要往实例上硬塞；
    线程本地另存一份 tuple，连接被对端关掉（sock 为 None）就换一条。
    """
    cached = getattr(_LOCAL, "conn_cache", None)
    if cached is not None and cached[0] == netloc and cached[1].sock is not None:
        return cached[1]
    if cached is not None:
        try:
            cached[1].close()
        except Exception:  # noqa: BLE001
            pass
    conn = http.client.HTTPSConnection(netloc, timeout=TIMEOUT, context=_SSL_CONTEXT)
    _LOCAL.conn_cache = (netloc, conn)
    return conn


def _drop_connection() -> None:
    cached = getattr(_LOCAL, "conn_cache", None)
    if cached is not None:
        try:
            cached[1].close()
        except Exception:  # noqa: BLE001
            pass
        _LOCAL.conn_cache = None


def _stream_keepalive(url: str, temp: str, on_bytes, cancel, redirects: int = 0) -> bool:
    """用长连接下载到 temp，成功返回 True；任何异常返回 False 交给 urllib 兜底。"""
    url = encode_url(url)
    if _is_mirror(url):
        # 镜像候选不走长连接：keepalive 连接是用 40 秒超时建的，镜像半死时会白等；
        # 交给 urllib 单次请求，超时由 _candidate_timeout 压到 12 秒。
        return False
    parsed = urllib.parse.urlsplit(url)
    if parsed.scheme != "https" or not parsed.netloc:
        return False
    target = parsed.path or "/"
    if parsed.query:
        target += "?" + parsed.query
    if _PROXY:
        # 设了代理就别用直连 keep-alive，交给 urllib 走代理
        return False
    try:
        conn = _keepalive_connection(parsed.netloc)
        conn.request("GET", target, headers={"User-Agent": UA, "Connection": "keep-alive",
                                             "Accept-Encoding": "identity"})
        response = conn.getresponse()
        if response.status in (301, 302, 303, 307, 308) and redirects < 3:
            location = response.getheader("Location")
            response.read()
            if location:
                return _stream_keepalive(urllib.parse.urljoin(url, location), temp,
                                         on_bytes, cancel, redirects + 1)
        if response.status != 200:
            response.read()
            _drop_connection()
            return False
        with open(temp, "wb") as handle:
            while True:
                if cancel is not None and cancel.is_set():
                    raise Cancelled()
                block = response.read(CHUNK)
                if not block:
                    break
                handle.write(block)
                if on_bytes is not None:
                    on_bytes(len(block))
        return True
    except Cancelled:
        raise
    except Exception:  # noqa: BLE001 - 连接被对端关掉等情况，落到 urllib
        _drop_connection()
        return False


def _atomic_replace(temp: str, dest: str, attempts: int = 6) -> None:
    """把已下载并校验通过的 .part 原子替换成目标文件。

    Windows 上杀软实时扫描、游戏或资源管理器占用会让刚写完的文件在短时间内
    拒绝访问（WinError 5）或共享冲突（WinError 32）。这里只对「改名」本身做
    短退避重试，避免把已经下好的文件整个重下一遍，也避免误判成镜像主机故障。
    """
    for index in range(attempts):
        try:
            os.replace(temp, dest)
            return
        except OSError as exc:  # noqa: PERF203 - 固定次数的重试循环
            last_exc = exc
            if index == attempts - 1:
                hint = ""
                if getattr(exc, "winerror", None) in (5, 32):
                    hint = "（文件可能正被游戏、杀毒软件或资源管理器占用，请关闭后重试）"
                raise _RenameFailed(
                    f"文件替换失败 {os.path.basename(dest)}：{exc}{hint}"
                ) from exc
            time.sleep(min(0.25 * (index + 1), 1.0))
    if last_exc is not None:      # 理论上到不了，留着给静态检查
        raise _RenameFailed(f"文件替换失败 {os.path.basename(dest)}：{last_exc}")


def download_file(url: str, dest: str, sha1: str | None = None, size: int | None = None,
                  retries: int = 3, source: str = "auto",
                  cancel: threading.Event | None = None, on_bytes=None) -> None:
    """下载单个文件到 dest，校验 SHA1，原子替换。"""
    url = encode_url(url)
    if source == "auto":
        ensure_auto_pick(cancel)
    folder = os.path.dirname(dest)
    if folder:
        os.makedirs(folder, exist_ok=True)
    temp = dest + ".part"
    last_error: Exception | None = None
    for candidate in _attempt_urls(url, source):
        for attempt in range(retries):
            if cancel is not None and cancel.is_set():
                raise Cancelled()
            try:
                done = _stream_keepalive(candidate, temp, on_bytes, cancel)
                if not done:
                    request = urllib.request.Request(candidate, headers={"User-Agent": UA})
                    with urllib.request.urlopen(
                            request, timeout=_candidate_timeout(candidate, TIMEOUT)) as response, \
                            open(temp, "wb") as handle:
                        while True:
                            if cancel is not None and cancel.is_set():
                                raise Cancelled()
                            block = response.read(CHUNK)
                            if not block:
                                break
                            handle.write(block)
                            if on_bytes is not None:
                                on_bytes(len(block))
                if sha1 and sha1_file(temp) != sha1:
                    raise DownloadError("SHA1 校验不一致")
                _atomic_replace(temp, dest)
                return
            except Exception as error:  # noqa: BLE001
                last_error = error
                if isinstance(error, Cancelled):
                    _silent_remove(temp)
                    raise
                # 改名被本地占用/权限挡住：文件已下好，重试改名即可，别换镜像、别重下
                if isinstance(error, _RenameFailed):
                    _silent_remove(temp)
                    raise
                # 本机系统时间偏差会让新证书「还没生效」，此时只能用哈希兜底
                if sha1 and _is_cert_error(error):
                    try:
                        _download_lenient(candidate, temp, on_bytes, cancel)
                        if sha1_file(temp) != sha1:
                            raise DownloadError("SHA1 校验不一致（证书兜底路径）")
                        _atomic_replace(temp, dest)
                        return
                    except Exception as inner:  # noqa: BLE001
                        if isinstance(inner, _RenameFailed):
                            _silent_remove(temp)
                            raise
                        last_error = inner
                if _fatal_for_candidate(last_error):
                    if not isinstance(last_error, urllib.error.HTTPError):
                        _mark_host_dead(candidate)
                    break
                time.sleep(min(1.2 * (attempt + 1), 4))
    _silent_remove(temp)
    raise DownloadError(f"下载失败 {os.path.basename(dest)}：{last_error}")


def _silent_remove(path: str) -> None:
    try:
        if os.path.exists(path):
            os.remove(path)
    except OSError:
        pass


def _is_cert_error(error: Exception) -> bool:
    if isinstance(error, ssl.SSLCertVerificationError):
        return True
    text = str(error).lower()
    return "certificate verify failed" in text or "certificate is not yet valid" in text


def _download_lenient(url: str, temp: str, on_bytes, cancel) -> None:
    """不校验证书的下载，仅在「本机时间不准」时兜底；调用方必须再校验哈希。"""
    context = ssl._create_unverified_context()  # noqa: S323 - 仅哈希兜底路径
    url = encode_url(url)
    request = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(request, timeout=TIMEOUT, context=context) as response, \
            open(temp, "wb") as handle:
        while True:
            if cancel is not None and cancel.is_set():
                raise Cancelled()
            block = response.read(CHUNK)
            if not block:
                break
            handle.write(block)
            if on_bytes is not None:
                on_bytes(len(block))


class BatchDownloader:
    """把一堆下载任务丢进线程池，带字节级进度汇总。

    实测（官方源、Mojang assets）：小文件并发 16 → 32 吞吐还能再涨两成多，
    再往上（48/64）反而因为个别文件读超时把整轮拖垮，所以默认上限按 32 算。
    """

    PASS_ABORT = 12       # 单轮里失败超过这个数，八成是网断了，别再硬撑
    RETRY_WORKERS = 4     # 补下那一轮用的并发：剩下的都是刺头，慢一点反而稳

    def __init__(self, label: str = "下载", workers: int = 8, source: str = "auto",
                 cancel: threading.Event | None = None, log=None,
                 verify_existing: bool = False):
        self.label = label
        self.workers = workers
        self.source = source
        self.cancel = cancel or threading.Event()
        self.log = log or (lambda *args, **kwargs: None)
        self.tasks: list[dict] = []
        # 有 sha1 的文件（整合包）已有同尺寸文件也再校验一次内容，
        # 否则中断留下的同尺寸坏文件会被当成「已下载」一直用下去。
        self.verify_existing = verify_existing

    def add(self, url: str, dest: str, sha1: str | None = None, size: int | None = None,
            name: str | None = None, fallbacks: list[str] | None = None) -> None:
        self.tasks.append({
            "url": url,
            "dest": dest,
            "sha1": sha1,
            "size": size,
            "name": name or os.path.basename(dest),
            # 整合包会为同一个文件给多条地址（官方 CDN / 备用 CDN），
            # 主地址失败时按顺序再试，别因为一条线路坏掉就整包失败。
            "fallbacks": [one for one in (fallbacks or []) if one and one != url],
        })

    @property
    def count(self) -> int:
        return len(self.tasks)

    def run(self, progress=None) -> None:
        total = len(self.tasks)
        if total == 0:
            return
        if self.source == "auto":
            ensure_auto_pick(self.cancel, self.log)
        total_bytes = sum(task.get("size") or 0 for task in self.tasks)
        state = {"done": 0, "bytes": 0, "name": ""}
        lock = threading.Lock()
        last_emit = [0.0]

        def emit(force: bool = False) -> None:
            if progress is None:
                return
            now = time.time()
            if not force and now - last_emit[0] < 0.2:
                return
            last_emit[0] = now
            # 重试会把同一段字节重复计入，别让进度条超过 100%
            got = min(state["bytes"], total_bytes) if total_bytes else state["bytes"]
            progress(state["done"], total, got, total_bytes, state["name"])

        def add_bytes(count: int) -> None:
            with lock:
                state["bytes"] += count

        def worker(task: dict) -> None:
            if self.cancel.is_set():
                raise Cancelled()
            target = task["dest"]
            if (task.get("size") and os.path.exists(target)
                    and os.path.getsize(target) == task["size"]):
                if not (self.verify_existing and task.get("sha1")):
                    with lock:
                        state["done"] += 1
                    emit()
                    return
                try:
                    if sha1_file(target) == task["sha1"]:
                        with lock:
                            state["done"] += 1
                        emit()
                        return
                except OSError:
                    pass
            last_error = None
            for candidate in [task["url"]] + list(task.get("fallbacks") or []):
                try:
                    download_file(candidate, target, task.get("sha1"), task.get("size"),
                                  source=self.source, cancel=self.cancel,
                                  on_bytes=add_bytes)
                    last_error = None
                    break
                except Cancelled:
                    raise
                except Exception as error:  # noqa: BLE001 - 换下一条地址
                    last_error = error
            if last_error is not None:
                raise last_error
            with lock:
                state["done"] += 1
                state["name"] = task["name"]
            emit()

        def one_pass(tasks: list[dict], workers: int) -> list[tuple[dict, Exception]]:
            """跑一轮，返回 [(失败的任务, 异常)]；用户点取消时直接抛 Cancelled。"""
            if not tasks:
                return []
            failures: list[tuple[dict, Exception]] = []
            with ThreadPoolExecutor(max_workers=max(1, int(workers))) as pool:
                futures = {pool.submit(worker, task): task for task in tasks}
                for future in as_completed(futures):
                    try:
                        future.result()
                    except Cancelled:
                        for other in futures:
                            other.cancel()
                        raise
                    except Exception as error:  # noqa: BLE001
                        failures.append((futures[future], error))
                        if len(failures) >= self.PASS_ABORT:
                            for other in futures:
                                other.cancel()
                            break
            return failures

        failures = one_pass(self.tasks, self.workers)
        if failures and not self.cancel.is_set():
            # 网络抖动很常见：3600 个资源文件里坏一两个不该让整个安装全废，
            # 剩下的这些单独用低并发再下一遍，仍然失败才往上抛。
            self.log("%s：%d 个文件失败，正在补下" % (self.label, len(failures)))
            failures = one_pass([task for task, _error in failures], self.RETRY_WORKERS)
        emit(force=True)
        if failures:
            first = failures[0]
            raise DownloadError(
                f"{self.label} 有 {len(failures)} 个文件失败：{first[0].get('name')}（{first[1]}）")


# ---------------------------------------------------------------- 自动测速选源
def _bench_one(name: str, url: str, cancel: threading.Event | None = None) -> dict:
    """单个源拉前 BENCH_BYTES 字节，返回速度 / 耗时；失败返回 ok=False。"""
    started = time.time()
    got = 0
    try:
        request = urllib.request.Request(
            url, headers={"User-Agent": UA, "Range": f"bytes=0-{BENCH_BYTES - 1}"})
        with urllib.request.urlopen(request, timeout=BENCH_TIMEOUT) as response:
            while got < BENCH_BYTES and time.time() - started < BENCH_MAX_SECONDS:
                if cancel is not None and cancel.is_set():
                    raise Cancelled()
                block = response.read(65536)
                if not block:
                    break
                got += len(block)
        elapsed = max(time.time() - started, 0.001)
        if got <= 0:
            return {"ok": False, "error": "连接建立但没有收到数据",
                    "seconds": round(elapsed, 2)}
        return {"ok": True, "bytes": got, "seconds": round(elapsed, 2),
                "speed": round(got / elapsed / 1048576, 2)}
    except Cancelled:
        raise
    except Exception as error:  # noqa: BLE001 - 测速失败要能返回给上层
        return {"ok": False, "error": str(error)[:160],
                "seconds": round(time.time() - started, 2)}


def benchmark_sources(cancel: threading.Event | None = None) -> dict:
    """并发测官方 / 镜像两个源，返回 {official: {...}, mirror: {...}}。

    整体最多等 BENCH_TIMEOUT + BENCH_MAX_SECONDS + 2 秒；超时没回来的源记失败，
    不让一个卡死的主机把整个下载流程拖住。
    """
    results: dict = {}
    pool = ThreadPoolExecutor(max_workers=2)
    futures = {}
    for name, url in BENCH_URLS.items():
        # 镜像主机 TCP 都握不上手就别测了，白等一个 6 秒超时，直接记失败
        if name == "mirror" and not _mirror_usable():
            results["mirror"] = {"ok": False, "error": "镜像主机不通", "seconds": 0}
            continue
        futures[pool.submit(_bench_one, name, url, cancel)] = name
    try:
        deadline = BENCH_TIMEOUT + BENCH_MAX_SECONDS + 2
        for future in as_completed(futures, timeout=deadline):
            results[futures[future]] = future.result()
    except FuturesTimeoutError:
        for future, name in futures.items():
            if name not in results:
                results[name] = {"ok": False, "error": "测速超时", "seconds": 0}
    finally:
        # 不等卡死的线程，它自己会在 socket 超时后结束
        pool.shutdown(wait=False)
    return results


def choose_source(results: dict, margin: float = BENCH_MARGIN) -> str:
    """按测速结果选源：返回 official / mirror；两个都不通返回空串（维持默认顺序）。"""
    official = results.get("official") or {}
    mirror = results.get("mirror") or {}
    if not official.get("ok") and mirror.get("ok"):
        return "mirror"
    if not mirror.get("ok") and official.get("ok"):
        return "official"
    if not (official.get("ok") and mirror.get("ok")):
        return ""
    if float(mirror.get("speed") or 0) > float(official.get("speed") or 0) * (1 + margin):
        return "mirror"
    return "official"


def set_bench_cache(cache) -> None:
    """从 config.json 恢复上次测速结论；超过 TTL 或格式不对就清空（不沿用旧内存结论）。"""
    global _AUTO_PICK, _AUTO_PICK_AT, _AUTO_BENCH, _AUTO_FAIL_AT
    _AUTO_PICK = ""
    _AUTO_PICK_AT = 0.0
    _AUTO_FAIL_AT = 0.0
    _AUTO_BENCH = {}
    if not isinstance(cache, dict):
        return
    at = float(cache.get("at") or 0)
    pick = str(cache.get("pick") or "")
    results = cache.get("results") or {}
    if (pick in ("official", "mirror") and at
            and time.time() - at < BENCH_TTL and isinstance(results, dict) and results):
        _AUTO_PICK = pick
        _AUTO_PICK_AT = at
        _AUTO_BENCH = results


def bench_cache() -> dict:
    """当前测速结论的可持久化快照（没测过返回空 dict）。"""
    if not _AUTO_PICK:
        return {}
    return {"at": _AUTO_PICK_AT, "pick": _AUTO_PICK, "results": _AUTO_BENCH}


def reset_auto_pick() -> None:
    """测试 / 手动重测前清掉缓存。"""
    global _AUTO_PICK, _AUTO_PICK_AT, _AUTO_BENCH, _AUTO_FAIL_AT
    with _AUTO_LOCK:
        _AUTO_PICK = ""
        _AUTO_PICK_AT = 0.0
        _AUTO_FAIL_AT = 0.0
        _AUTO_BENCH = {}


def _bench_failed_recently() -> bool:
    """上一次测速两个源都没通、还在冷却期内：别再测了，直接用默认顺序下载。"""
    return bool(_AUTO_FAIL_AT) and time.time() - _AUTO_FAIL_AT < BENCH_FAIL_TTL


def auto_pick(force: bool = False, cancel: threading.Event | None = None,
              log=None) -> str:
    """测速并返回选中的源；失败返回空串，调用方继续用默认顺序。

    结论在 BENCH_TTL 内复用；force=True 时重新测。测不通也会冷却 BENCH_FAIL_TTL，
    免得离线时每个文件都来一遍测速。
    """
    global _AUTO_PICK, _AUTO_PICK_AT, _AUTO_BENCH, _AUTO_FAIL_AT
    with _AUTO_LOCK:
        if not force and _AUTO_PICK and time.time() - _AUTO_PICK_AT < BENCH_TTL:
            return _AUTO_PICK
        if not force and not _AUTO_PICK and _bench_failed_recently():
            return ""
        try:
            results = benchmark_sources(cancel)
        except Cancelled:
            raise
        except Exception as error:  # noqa: BLE001
            _AUTO_FAIL_AT = time.time()
            if log is not None:
                log(f"下载源测速失败：{error}", "warn")
            return ""
        pick = choose_source(results)
        _AUTO_BENCH = results
        if pick:
            _AUTO_PICK = pick
            _AUTO_PICK_AT = time.time()
            _AUTO_FAIL_AT = 0.0
            if log is not None:
                o = (results.get("official") or {}).get("speed")
                m = (results.get("mirror") or {}).get("speed")
                log(f"下载源测速：官方 {o if o is not None else '—'} MB/s，"
                    f"镜像 {m if m is not None else '—'} MB/s → "
                    + ("镜像" if pick == "mirror" else "官方"), "ok")
        else:
            _AUTO_FAIL_AT = time.time()
            if log is not None:
                log("下载源测速两个源都没通，继续按默认顺序（官方优先，失败自动切镜像）", "warn")
        return pick


def ensure_auto_pick(cancel: threading.Event | None = None, log=None) -> str:
    """下载入口懒触发：auto 模式下确保已测速；只测一次，任何失败都不影响下载。"""
    if _AUTO_PICK and time.time() - _AUTO_PICK_AT < BENCH_TTL:
        return _AUTO_PICK
    if _bench_failed_recently():
        return ""
    try:
        return auto_pick(cancel=cancel, log=log)
    except Cancelled:
        raise
    except Exception:  # noqa: BLE001 - 测速只是优化，不能挡住下载
        return ""
