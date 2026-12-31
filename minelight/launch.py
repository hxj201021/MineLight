"""版本解析（含 inheritsFrom 继承）、命令行组装、游戏进程管理。"""

from __future__ import annotations

import copy
import json
import os
import re
import subprocess
import threading
import time

from . import i18n, net
from .mojang import FEATURES_DEFAULT, rules_allow


def maven_path(name: str) -> str:
    """net.fabricmc:fabric-loader:0.16.5 -> 相对路径。"""
    parts = name.split(":")
    if len(parts) < 3:
        return ""
    group, artifact, version = parts[0], parts[1], parts[2]
    classifier = parts[3] if len(parts) > 3 else None
    filename = f"{artifact}-{version}"
    if classifier:
        filename += f"-{classifier}"
    filename += ".jar"
    return "/".join(group.split(".")) + f"/{artifact}/{version}/{filename}"


def library_artifact(lib: dict):
    """返回 (相对路径, 下载地址, sha1, 大小)，取不到返回 None。"""
    downloads = lib.get("downloads") or {}
    artifact = downloads.get("artifact")
    if artifact and artifact.get("path") and artifact.get("url"):
        return artifact["path"], artifact["url"], artifact.get("sha1"), artifact.get("size")
    name = lib.get("name") or ""
    if name.count(":") < 2:
        return None
    path = maven_path(name)
    if not path:
        return None
    base = (lib.get("url") or "https://libraries.minecraft.net/").rstrip("/")
    return path, f"{base}/{path}", None, None


def _read(path: str) -> dict:
    with open(path, "r", encoding="utf-8") as handle:
        return json.load(handle)


XOR = {}


def _merge(parent: dict, child: dict) -> dict:
    """把父版本和子版本合成一个完整版本描述。"""
    merged = copy.deepcopy(parent)
    merged["id"] = child.get("id") or parent.get("id")
    for key in ("mainClass", "type", "releaseTime", "time", "javaVersion", "logging",
                "assetIndex", "assets", "downloads", "complianceLevel",
                "minimumLauncherVersion", "assetIndexInfo"):
        if key in child:
            merged[key] = child[key]
    libraries: dict[str, dict] = {}
    order: list[str] = []
    for lib in list(parent.get("libraries") or []) + list(child.get("libraries") or []):
        key = lib.get("name") or id(lib)
        if key not in libraries:
            order.append(key)
        libraries[key] = lib
    merged["libraries"] = [libraries[key] for key in order]

    if "arguments" in parent or "arguments" in child:
        parent_args = parent.get("arguments") or {}
        child_args = child.get("arguments") or {}
        merged["arguments"] = {
            "game": list(parent_args.get("game") or []) + list(child_args.get("game") or []),
            "jvm": list(parent_args.get("jvm") or []) + list(child_args.get("jvm") or []),
        }
        merged.pop("minecraftArguments", None)
    else:
        merged["minecraftArguments"] = child.get("minecraftArguments") or parent.get("minecraftArguments")
    return merged


def resolve_version(game_dir: str, version_id: str, depth: int = 0) -> tuple[dict, str | None, str]:
    """返回 (完整版本描述, 客户端 jar 路径, 客户端 jar 所属版本号)。"""
    meta_path = os.path.join(game_dir, "versions", version_id, version_id + ".json")
    if not os.path.exists(meta_path):
        raise FileNotFoundError(f"找不到版本描述：{meta_path}")
    data = _read(meta_path)
    parent_id = data.get("inheritsFrom")
    if parent_id and depth < 4:
        parent, jar_path, root_id = resolve_version(game_dir, parent_id, depth + 1)
        return _merge(parent, data), jar_path, root_id
    jar_path = os.path.join(game_dir, "versions", version_id, version_id + ".jar")
    if not os.path.exists(jar_path):
        jar_path = None
    return data, jar_path, version_id


def options_from(cfg: dict, version_id: str = "") -> dict:
    """启动参数：全局设置打底，版本设置页里填过的覆盖它（PCL 的「版本独立设置」）。

    cfg 是界面那份 config dict；version_id 是这个版本在 version_settings 里的键
    （版本 id，或整合包实例的 "@slug"）。空值一律当「没填」，回退到全局设置，
    免得版本设置页把一个空字符串写进 command line。数值坏掉时退回默认值。
    """
    cfg = cfg if isinstance(cfg, dict) else {}
    settings = cfg.get("version_settings")
    entry = settings.get(version_id) if isinstance(settings, dict) else None
    entry = entry if isinstance(entry, dict) else {}

    def pick(key: str, default):
        value = entry.get(key)
        # 界面用 0 / 空串表示「跟随全局」，别再让 0 覆盖全局的内存和窗口尺寸
        if value in (None, "") or value == 0:
            value = cfg.get(key)
        return default if value in (None, "") else value

    def number(value, default: int) -> int:
        try:
            return int(value)
        except (TypeError, ValueError):
            return default

    return {
        "memory_mb": number(pick("memory_mb", 4096), 4096) or 4096,
        "min_memory_mb": number(pick("min_memory_mb", 1024), 1024) or 1024,
        "extra_jvm": str(pick("extra_jvm", "") or ""),
        "extra_game": str(pick("extra_game", "") or ""),
        "width": number(pick("width", 0), 0),
        "height": number(pick("height", 0), 0),
        "java_path": str(pick("java_path", "") or ""),
        "language": str(cfg.get("game_language") or "zh_cn"),
    }


def _features_for(width: int | None, height: int | None) -> dict:
    features = dict(FEATURES_DEFAULT)
    features["has_custom_resolution"] = bool(width and height)
    return features


def _expand_tokens(tokens, mapping: dict, features: dict) -> list[str]:
    result: list[str] = []
    for token in tokens:
        if isinstance(token, str):
            result.append(token)
        elif isinstance(token, dict):
            if not rules_allow(token.get("rules"), features):
                continue
            value = token.get("value")
            if isinstance(value, list):
                result.extend(item for item in value if isinstance(item, str))
            elif isinstance(value, str):
                result.append(value)
    return [_substitute(token, mapping) for token in result]


def _substitute(text: str, mapping: dict) -> str:
    if "$" not in text:
        return text
    for key, value in mapping.items():
        placeholder = "${" + key + "}"
        if placeholder in text:
            text = text.replace(placeholder, "" if value is None else str(value))
    return text


class LogTailer:
    """尾随 logs/latest.log，拿到干净可读的游戏输出。"""

    def __init__(self, path: str, on_line, stop_event: threading.Event):
        self.path = path
        self.on_line = on_line
        self.stop_event = stop_event
        self._thread: threading.Thread | None = None
        self._position = 0

    def start(self) -> None:
        self._thread = threading.Thread(target=self._run, name="log-tailer", daemon=True)
        self._thread.start()

    def _run(self) -> None:
        import time
        deadline = time.time() + 30
        while not os.path.exists(self.path) and time.time() < deadline:
            if self.stop_event.is_set():
                return
            time.sleep(0.2)
        try:
            handle = open(self.path, "r", encoding="utf-8", errors="replace")
        except OSError:
            return
        with handle:
            # 游戏一启动就会重写 latest.log，跳过历史内容只看新的
            try:
                handle.seek(os.path.getsize(self.path))
            except OSError:
                pass
            while not self.stop_event.is_set():
                line = handle.readline()
                if line:
                    self.on_line(line.rstrip("\n"))
                    continue
                try:
                    if os.path.getsize(self.path) < self._position:
                        handle.seek(0)
                except OSError:
                    pass
                self._position = handle.tell()
                time.sleep(0.2)


# 游戏控制台里「看着像报错、其实是离线账号 / 老核显的正常噪音」的特征。
# 命中后把整段异常堆栈折叠成一句友好提示；完整原文仍保留在 logs/latest.log
# 与 GameProcess.raw_lines，崩溃分析不受影响。
_BENIGN_AUTH_KEYS = (
    "Failed to fetch user properties",
    "InvalidCredentialsException",
    "Failed to verify authentication",
    "MinecraftClientHttpException",
    "player/attributes",
    "Could not authorize you against Realms",
    "Failed to fetch Realms feature flags",
    "Couldn't connect to realms",
    "RealmsServiceException",
    "Failed to parse into SignedJWT",
    "Realms authentication error",
)
_BENIGN_VULKAN_KEYS = (
    "Failed to load Vulkan loader",
    "Failed to locate library: vulkan-1.dll",
)
_LOG_HEADER_RE = re.compile(r"^\[\d{1,2}:\d{2}:\d{2}\]\s*\[")


class GameLogFilter:
    """把游戏输出里已知的良性异常堆栈折叠成一句友好提示（纯逻辑、可单测）。

    - 离线账号（offline=True）必然出现 Mojang / Realms 鉴权 401、SignedJWT 解析失败，
      不影响单机；正版账号出现同样的 401 才是令牌失效，不折叠。
    - 老核显没有 Vulkan 运行库时会打印 vulkan-1.dll 缺失并自动回退 OpenGL，所有账号都折叠。
    折叠只影响启动器日志面板的显示，不改动 latest.log / raw_lines 里的原始输出。
    """

    def __init__(self, offline: bool):
        self.offline = bool(offline)
        self._skip: str | None = None
        self._announced: set[str] = set()

    def _category(self, line: str) -> str | None:
        if any(key in line for key in _BENIGN_VULKAN_KEYS):
            return "vulkan"
        if self.offline and any(key in line for key in _BENIGN_AUTH_KEYS):
            return "auth"
        return None

    @staticmethod
    def _color(line: str) -> str:
        if any(word in line for word in ("ERROR", "Exception", "Caused by")):
            return "error"
        if "WARN" in line:
            return "warn"
        return "muted"

    @staticmethod
    def _hint(category: str) -> str:
        if category == "vulkan":
            return i18n.t("game.log.vulkan")
        return i18n.t("game.log.offline_auth")

    def feed(self, line: str) -> list[tuple[str, str]]:
        """喂入一行游戏日志，返回需要显示的 (文本, 颜色 tag) 列表（0~1 项）。"""
        if not line.strip():
            return []
        is_header = bool(_LOG_HEADER_RE.match(line))
        if self._skip:
            if is_header:
                # 新的一条 log4j 记录头，上一个良性块结束
                self._skip = None
            else:
                # 良性异常的类名 / 堆栈帧 / Caused by / ... more，整段折叠
                return []
        category = self._category(line)
        if category:
            self._skip = category
            if category in self._announced:
                return []
            self._announced.add(category)
            return [(self._hint(category), "ok")]
        return [(line, self._color(line))]


class GameProcess:
    """托管游戏进程：stdout 兜底 + latest.log 主日志。"""

    def __init__(self, command: list[str], cwd: str, on_line=None, on_exit=None,
                 log_file: str | None = None):
        self.command = command
        self.cwd = cwd
        self.on_line = on_line or (lambda line: None)
        self.on_exit = on_exit or (lambda code: None)
        self.log_file = log_file
        self.process: subprocess.Popen | None = None
        self._thread: threading.Thread | None = None
        self._tailer: LogTailer | None = None
        self._stop = threading.Event()
        self.exit_code: int | None = None
        self.raw_lines: list[str] = []

    def start(self) -> None:
        flags = 0
        if os.name == "nt":
            flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        self.process = subprocess.Popen(
            self.command,
            cwd=self.cwd,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            stdin=subprocess.DEVNULL,
            text=True,
            encoding="utf-8",
            errors="replace",
            bufsize=1,
            creationflags=flags,
        )
        self._thread = threading.Thread(target=self._pump, name="game-output", daemon=True)
        self._thread.start()
        if self.log_file:
            self._tailer = LogTailer(self.log_file, self.on_line, self._stop)
            self._tailer.start()

    def _pump(self) -> None:
        assert self.process is not None
        stream = self.process.stdout
        if stream is not None:
            for line in stream:
                self.raw_lines.append(line.rstrip("\n"))
                if len(self.raw_lines) > 400:
                    del self.raw_lines[:200]
        self.exit_code = self.process.wait()
        self._stop.set()
        self.on_exit(self.exit_code)

    def is_running(self) -> bool:
        return self.process is not None and self.process.poll() is None

    def stop(self, timeout: float = 8.0) -> None:
        if not self.is_running():
            return
        assert self.process is not None
        try:
            self.process.terminate()
        except OSError:
            return
        deadline = time.time() + timeout
        while time.time() < deadline and self.process.poll() is None:
            time.sleep(0.2)
        if self.process.poll() is None:
            try:
                self.process.kill()
            except OSError:
                pass


def ensure_libraries(installer, version_json: dict, features: dict, log,
                     on_progress=None) -> None:
    """确保 classpath 里的每个 jar 都存在（老版本 Forge 的库没有 sha1 信息）。

    on_progress(done, total, got, need, name) 可选，用于把缺失库的下载进度
    透传给启动窗口；本地库齐全时不会触发下载，也不会有回调。
    """
    tasks = []
    libraries_dir = os.path.join(installer.game_dir, "libraries")
    for lib in version_json.get("libraries", []):
        if not rules_allow(lib.get("rules"), features):
            continue
        info = library_artifact(lib)
        if not info:
            continue
        relative, url, sha1, size = info
        dest = os.path.join(libraries_dir, relative.replace("/", os.sep))
        try:
            present = os.stat(dest).st_size
        except OSError:
            present = None
        if present is not None and (not size or present == size):
            continue
        tasks.append({"url": url, "dest": dest, "sha1": sha1, "size": size,
                      "name": os.path.basename(dest)})
    if tasks:
        log(f"补齐缺失的库文件 {len(tasks)} 个")
        batch = net.BatchDownloader("库文件", workers=16, source=installer.source, log=log)
        for task in tasks:
            batch.add(**task)

        def _progress(done, total, got, need, name=""):
            if on_progress is None:
                return
            try:
                on_progress(done, total, got, need, name)
            except Exception:  # noqa: BLE001 - 进度回调不能影响启动
                pass

        batch.run(progress=_progress if on_progress is not None else None)


def _supports_language_arg(version_json: dict, root_id: str) -> bool:
    """`--language` 是 1.11 才进客户端的启动参数。

    1.8~1.10 的客户端用 joptsimple 解析参数，遇到不认识的选项会直接抛
    UnrecognizedOptionException 崩掉，所以必须先问一下版本号。
    版本号优先看 root_id（1.12.2 / 1.20.1 / 26.4.1），抓不出来就按现代版本处理。
    """
    for text in (root_id, version_json.get("id"), version_json.get("jar")):
        match = re.match(r"^(\d+)\.(\d+)", str(text or ""))
        if not match:
            continue
        major, minor = int(match.group(1)), int(match.group(2))
        return not (major == 1 and minor < 11)
    return True


def ensure_language_option(game_root: str, lang: str) -> bool:
    """把 options.txt 里的语言钉成 lang。

    1.20.5 之后的 NeoForge 走 net.neoforged.fml.startup.Client 入口，会把不认识的
    `--language` 直接丢掉（日志里是 `Completely ignored arguments: [--language, zh_cn]`），
    只靠命令行定不了语言；PCL 同样是用 options.txt 保证的。这里只动 `lang:` 这一行，
    其余设置原样保留，文件不存在就只写这一行（缺的键游戏会按默认值补）。
    返回是否真的写了文件。
    """
    path = os.path.join(game_root, "options.txt")
    want = "lang:" + lang
    try:
        if not os.path.exists(path):
            with open(path, "w", encoding="utf-8") as handle:
                handle.write(want + "\n")
            return True
        with open(path, "r", encoding="utf-8", errors="replace") as handle:
            lines = handle.read().splitlines()
        if any(line.strip() == want for line in lines):
            return False
        for index, line in enumerate(lines):
            if line.startswith("lang:"):
                lines[index] = want
                break
        else:
            lines.insert(0, want)
        with open(path, "w", encoding="utf-8") as handle:
            handle.write("\n".join(lines) + "\n")
        return True
    except OSError:
        return False


def build_command(installer, version_id: str, account: dict, options: dict,
                  game_directory: str | None = None, resolved=None,
                  on_stage=None) -> tuple[list[str], dict]:
    """组装完整的 java 启动命令。

    game_directory 只改「游戏目录」这一个参数（mods / config / 存档从这里读），
    版本、库、资源仍然共用 installer.game_dir —— 整合包实例就是这么隔离的。

    resolved 可传入外层已经解析好的 (version_json, jar_path, root_id)，避免
    同一次启动把版本继承链的 JSON 再读一遍。on_stage(key, detail, fraction)
    用于把库校验 / natives 解压 / 日志配置 / 组装参数等阶段回传给启动窗口。
    """
    def stage(key: str, detail: str = "", fraction: float | None = None) -> None:
        if on_stage is None:
            return
        try:
            on_stage(key, detail, fraction)
        except Exception:  # noqa: BLE001 - 进度回调不能影响启动
            pass

    game_dir = installer.game_dir
    game_root = game_directory or game_dir
    if resolved is not None:
        version_json, jar_path, root_id = resolved
    else:
        version_json, jar_path, root_id = resolve_version(game_dir, version_id)
    width = int(options.get("width") or 0)
    height = int(options.get("height") or 0)
    features = _features_for(width, height)

    stage("deps", "检查本地依赖库…")

    def _lib_progress(done, total, got, need, name=""):
        fraction = (got / need) if need else (done / max(total, 1))
        stage("deps", f"下载缺失库 {name}（{done}/{total}）", fraction)

    ensure_libraries(installer, version_json, features, installer.log,
                     on_progress=_lib_progress)

    if not jar_path:
        jar_path = os.path.join(game_dir, "versions", root_id, root_id + ".jar")
    if not os.path.exists(jar_path):
        raise FileNotFoundError(f"缺少客户端 jar：{jar_path}")

    natives_dir = os.path.join(game_dir, "versions", version_id, "natives")
    os.makedirs(natives_dir, exist_ok=True)
    installer._native_jars = []
    # natives 清单和 classpath 一遍扫完：以前为这两样把 libraries 走三趟，
    # 140 个库就是 400 多次规则判断 + 拼接，白花时间。
    classpath_entries: list[str] = []
    for lib in version_json.get("libraries", []):
        if not rules_allow(lib.get("rules"), features):
            continue
        info = library_artifact(lib)
        if info:
            relative = info[0]
            dest = os.path.join(game_dir, "libraries", relative.replace("/", os.sep))
            classpath_entries.append(dest)
            if relative.lower().endswith(".jar") and "natives-" in relative:
                installer._native_jars.append(dest)
        classifier = (lib.get("natives") or {}).get("windows")
        if not classifier:
            continue
        classifier = classifier.replace("${arch}", "64")
        artifact = (lib.get("downloads") or {}).get("classifiers", {}).get(classifier)
        if artifact and artifact.get("path"):
            installer._native_jars.append(
                os.path.join(game_dir, "libraries", artifact["path"].replace("/", os.sep)))
    stage("deps", "解压本地运行库（natives）…")
    installer.extract_natives(version_id)

    classpath_entries.append(jar_path)
    # Forge 1.17+ 用 BootstrapLauncher 启动，原版 jar 会变成自动模块 _1._20._1，
    # 和 Forge 的 minecraft 模块抢同一个包，必须从 classpath 里剔除（实测验证过）。
    modern_forge = "bootstraplauncher" in (version_json.get("mainClass") or "").lower()
    if modern_forge:
        target = os.path.normcase(os.path.abspath(jar_path))
        classpath_entries = [entry for entry in classpath_entries
                             if os.path.normcase(os.path.abspath(entry)) != target]
    classpath = os.pathsep.join(dict.fromkeys(classpath_entries))

    assets_root = os.path.join(game_dir, "assets")
    assets_index = (version_json.get("assetIndex") or {}).get("id") or version_json.get("assets") or "legacy"
    stage("deps", "准备日志配置…")
    log_config = installer.ensure_logging_config(version_json)

    memory_mb = int(options.get("memory_mb") or 2048)
    min_memory = int(options.get("min_memory_mb") or min(1024, memory_mb))
    min_memory = min(min_memory, memory_mb)

    stage("args", "替换启动参数、组装命令行…")
    mapping = {
        "auth_player_name": account.get("name", "Player"),
        "version_name": version_id,
        "game_directory": game_root,
        "assets_root": assets_root,
        "assets_index_name": assets_index,
        "auth_uuid": account.get("uuid", ""),
        "auth_access_token": account.get("access_token", "0"),
        "auth_session": f"token:{account.get('access_token', '0')}:{account.get('uuid', '')}",
        "user_type": account.get("user_type", "legacy"),
        "version_type": version_json.get("type", "release"),
        "user_properties": "{}",
        "clientid": account.get("clientid", ""),
        "auth_xuid": account.get("xuid", ""),
        "resolution_width": width or 854,
        "resolution_height": height or 480,
        "natives_directory": natives_dir,
        "launcher_name": "MineLight",
        "launcher_version": "1.0",
        "classpath": classpath,
        "library_directory": os.path.join(game_dir, "libraries"),
        "classpath_separator": os.pathsep,
        "game_assets": os.path.join(assets_root, "virtual", "legacy"),
        "assets_index_file": os.path.join(assets_root, "indexes", str(assets_index) + ".json"),
    }

    java = options.get("java_path") or installer.find_java() or "java"

    arguments = version_json.get("arguments")
    jvm_tokens = []
    game_tokens = []
    legacy = not arguments
    if arguments:
        jvm_tokens = _expand_tokens(arguments.get("jvm") or [], mapping, features)
        game_tokens = _expand_tokens(arguments.get("game") or [], mapping, features)
    else:
        legacy_args = version_json.get("minecraftArguments") or ""
        game_tokens = [_substitute(token, mapping) for token in legacy_args.split(" ") if token]

    command = [java]
    if legacy:
        command += ["-Djava.library.path=" + natives_dir, "-cp", classpath]
    command += jvm_tokens
    if log_config:
        command += ["-Dlog4j.configurationFile=" + log_config]
    extra = options.get("extra_jvm") or ""
    if extra.strip():
        command += [token for token in extra.split() if token]
    command += [f"-Xms{min_memory}M", f"-Xmx{memory_mb}M"]
    # 只看 jvm 参数里有没有官方给的 -cp；用户自己写的 extra_jvm 里出现 -cp 不该把游戏 classpath 顶掉
    has_jvm_classpath = any(token in ("-cp", "-classpath", "--class-path")
                            for token in jvm_tokens)
    if not legacy and not has_jvm_classpath:
        command += ["-cp", classpath]
    command += [version_json.get("mainClass", "net.minecraft.client.main.Main")]
    command += game_tokens
    # 版本设置页 / 设置页里用户自己填的附加游戏参数，加在官方参数后面
    extra_game = options.get("extra_game") or ""
    if extra_game.strip():
        command += [token for token in extra_game.split() if token]
    # 游戏语言：PCL 同款做法，启动时直接用 --language 定成简体中文（默认 zh_cn），
    # 这样装完就进中文界面，不用先去 Options 里翻成中文再重开。
    # 设成 auto / 空 = 不插手，交给 options.txt 里游戏自己记住的语言。
    lang = str(options.get("language") or "").strip()
    if lang and lang not in ("auto", "follow", "none"):
        # options.txt 先钉住（NeoForge 26.x 会把 --language 当未知参数丢掉），
        # 能认 --language 的版本再顺手带上，两条路都保证进游戏就是中文
        try:
            ensure_language_option(game_root, lang)
        except Exception:  # noqa: BLE001 - 改设置失败不该挡住启动
            pass
        if "--language" not in command and _supports_language_arg(version_json, root_id):
            command += ["--language", lang]
    # 联机页「进入服务器」用：直接带 --server / --port，游戏启动后自动连过去
    target = str(options.get("server") or "").strip()
    if target and "--server" not in game_tokens:
        pieces = target.rsplit(":", 1)
        host, port = (pieces[0], pieces[1]) if len(pieces) == 2 and pieces[1].isdigit() \
            else (target, "25565")
        command += ["--server", host, "--port", port]

    meta = {
        "version_json": version_json,
        "root_id": root_id,
        "natives_dir": natives_dir,
        "classpath": classpath,
        "assets_root": assets_root,
        "game_directory": game_root,
        "java": java,
    }
    return command, meta
