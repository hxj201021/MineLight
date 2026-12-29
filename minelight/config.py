"""配置读写：全部放在启动器目录下的 config.json，绿色便携。"""

from __future__ import annotations

import json
import os


def default_game_dir() -> str:
    appdata = os.environ.get("APPDATA")
    if appdata:
        return os.path.join(appdata, ".minecraft")
    return os.path.join(os.path.expanduser("~"), ".minecraft")


DEFAULTS = {
    "game_dir": "",               # 空则用 %APPDATA%\.minecraft
    "java_path": "",              # 空则自动挑选 Mojang 运行时
    "memory_mb": 4096,
    "min_memory_mb": 1024,
    "extra_jvm": "",
    "extra_game": "",
    "width": 0,
    "height": 0,
    "source": "auto",             # auto / official / mirror
    # 自动测速的最近结果：{"at": 时间戳, "pick": "official|mirror", "results": {...}}
    "source_bench": {},
    "theme": "light",             # light（PCL 浅色）/ dark（夜间）
    "ui_scale": 1.1,              # 界面缩放（清晰度）：默认 110% 更清楚；可选 1.0/1.1/1.25/1.5
    # 自定义背景图（启动页右列的壁纸）：path 空 = 不显示（纯色）
    # dim 压暗 0-85(%)，blur 虚化 0-24，数值越大图越暗/越糊，字更好认
    "wallpaper": {"path": "", "dim": 38, "blur": 6},
    "window_title": "",           # 自定义窗口标题，空=「MineLight 启动器」
    "language": "zh",             # zh 简体中文 / en English（界面文案）
    # 进游戏用的语言：启动时直接带 --language，装完就是中文界面（PCL 同款做法）。
    # 空 / auto = 不插手，交给 options.txt 里游戏自己记住的语言。
    "game_language": "zh_cn",
    # 启动动画（PCL 那种方块波）：关掉就直接进游戏
    "launch_anim": True,
    "proxy": "",                  # 下载代理，如 http://127.0.0.1:7890，空=用系统默认
    "version_id": "",
    "account": {
        "type": "offline",
        "name": "Steve",
        "uuid": "",
        "access_token": "0",
        "user_type": "legacy",
        "xuid": "",
        "clientid": "",
        "refresh_token": "",
        "expires_at": 0,
    },
    "msa_client_id": "",
    "close_log_on_launch": True,
    # 每个版本单独的启动设置（PCL 的「版本设置 → 设置」）：只写用户改过的项
    # {"咒术回战": {"memory_mb": 8192, "java_path": "...", "width": 1280, "height": 720}}
    "version_settings": {},
    # 每个版本的游玩记录：{"<版本 id>": {"last": 时间戳, "total": 累计秒数, "count": 次数}}
    "play_stats": {},
    # 收藏（PCL 收藏夹）：存版本 key，普通版本是版本 id，整合包是 "@pack:<slug>"
    "favorites": [],
    # 启动器自己的行为设置（PCL 的「设置 → 启动器」）
    # sound 提示音 / confirm_close 关闭前问一句 / close_log_on_launch 启动后收起日志
    "launcher": {"sound": True, "confirm_close": False},
    # 主页公告：title/text/show/seen（seen 是已读内容的哈希）。
    # 必须在 DEFAULTS 登记，否则 Config.load() 会把磁盘上的 announce 整块丢弃，
    # 导致「同一条公告只弹一次」失效（每次启动都弹）、用户自定义公告重启后丢失。
    # 具体默认文案由 launcher.ANNOUNCE_DEFAULT 在 announce() 里合并提供，这里给空 dict 即可。
    "announce": {},
    # 远程更新（只检查，不自动下载不动文件）：
    #   enabled    启动后静默检查一次
    #   url        latest.json 的地址；空 = 不检查（发布时填上即可，代码不用改）
    #   last_check 上次检查成功的时间戳，24 小时内不重复打扰
    #   skip       用户点过「跳过这个版本」的版本号，同一版不再弹
    "update": {"enabled": True, "url": "", "last_check": 0, "skip": ""},
}


class Config:
    def __init__(self, app_dir: str):
        self.app_dir = app_dir
        self.path = os.path.join(app_dir, "config.json")
        self.data = json.loads(json.dumps(DEFAULTS))
        self.load()

    def load(self) -> None:
        if not os.path.exists(self.path):
            return
        try:
            with open(self.path, "r", encoding="utf-8") as handle:
                payload = json.load(handle)
        except (OSError, ValueError):
            return
        if isinstance(payload, dict):
            for key, value in payload.items():
                if key == "account" and isinstance(value, dict):
                    self.data["account"].update(value)
                elif key in self.data:
                    self.data[key] = value

    def save(self) -> bool:
        """写配置；磁盘只读/被占用时返回 False，不让一次写盘失败把界面搞崩。"""
        temp = self.path + ".tmp"
        try:
            os.makedirs(self.app_dir, exist_ok=True)
            with open(temp, "w", encoding="utf-8") as handle:
                json.dump(self.data, handle, ensure_ascii=False, indent=2)
            os.replace(temp, self.path)
            return True
        except (OSError, TypeError, ValueError):
            try:
                if os.path.exists(temp):
                    os.remove(temp)
            except OSError:
                pass
            return False

    # ---- 便捷访问 ----
    @property
    def game_dir(self) -> str:
        return self.data.get("game_dir") or default_game_dir()

    @property
    def source(self) -> str:
        return self.data.get("source") or "auto"

    @property
    def account(self) -> dict:
        return self.data.setdefault("account", dict(DEFAULTS["account"]))

    def set_account(self, account: dict) -> None:
        self.data["account"] = dict(account)
        self.save()

    def java_options(self) -> dict:
        return {
            "java_path": self.data.get("java_path") or "",
            "memory_mb": _as_int(self.data.get("memory_mb"), 4096),
            "min_memory_mb": _as_int(self.data.get("min_memory_mb"), 1024),
            "extra_jvm": self.data.get("extra_jvm") or "",
            "extra_game": self.data.get("extra_game") or "",
            "width": _as_int(self.data.get("width"), 0),
            "height": _as_int(self.data.get("height"), 0),
        }

    # ---- 每个版本自己的启动设置 ----
    @property
    def version_settings(self) -> dict:
        raw = self.data.get("version_settings")
        if not isinstance(raw, dict):
            raw = {}
            self.data["version_settings"] = raw
        return raw

    def version_overrides(self, version_id: str) -> dict:
        """读某个版本的单独设置；没有就返回空 dict（表示全跟随全局）。"""
        if not version_id:
            return {}
        item = self.version_settings.get(version_id)
        return dict(item) if isinstance(item, dict) else {}

    def java_options_for(self, version_id: str = "") -> dict:
        """全局设置 + 该版本的覆盖项，给启动流程用。"""
        options = self.java_options()
        for key, value in self.version_overrides(version_id).items():
            if key not in options:
                continue
            if key in ("memory_mb", "min_memory_mb", "width", "height"):
                number = _as_int(value, -1)
                if number >= 0:
                    options[key] = number
            elif isinstance(value, str) and value.strip():
                options[key] = value
        return options

    def set_version_overrides(self, version_id: str, values: dict) -> None:
        """整块替换某个版本的覆盖项；传空 dict 等于恢复跟随全局。"""
        if not version_id:
            return
        table = self.version_settings
        if values:
            table[version_id] = dict(values)
        else:
            table.pop(version_id, None)
        self.save()


def _as_int(value, default: int) -> int:
    """配置是用户手改过的 JSON，字符串/空值/脏值都不能让启动流程抛 ValueError。"""
    try:
        return int(value)
    except (TypeError, ValueError):
        return default
