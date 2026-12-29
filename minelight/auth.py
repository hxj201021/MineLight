"""账号体系：离线档案 + 微软账号登录（OAuth 设备代码流 -> Xbox -> Minecraft）。"""

from __future__ import annotations

import hashlib
import json
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid as uuid_lib

DEVICE_CODE_URL = "https://login.microsoftonline.com/consumers/oauth2/v2.0/devicecode"
TOKEN_URL = "https://login.microsoftonline.com/consumers/oauth2/v2.0/token"
XBOX_AUTH_URL = "https://user.auth.xboxlive.com/user/authenticate"
XSTS_URL = "https://xsts.auth.xboxlive.com/xsts/authorize"
MC_LOGIN_URL = "https://api.minecraftservices.com/authentication/login_with_xbox"
MC_PROFILE_URL = "https://api.minecraftservices.com/minecraft/profile"
SCOPE = "XboxLive.signin offline_access"

UA = "MineLight/1.7.8"


class AuthError(Exception):
    pass


def offline_account(name: str) -> dict:
    name = (name or "").strip() or "Player"
    digest = hashlib.md5(("OfflinePlayer:" + name).encode("utf-8")).digest()
    return {
        "type": "offline",
        "name": name,
        "uuid": uuid_lib.UUID(bytes=digest).hex,
        "access_token": "0",
        "user_type": "legacy",
        "xuid": "",
        "clientid": "",
        "refresh_token": "",
        "expires_at": 0,
    }


def _request(url: str, payload=None, token: str | None = None, timeout: int = 30) -> dict:
    data = None
    headers = {"User-Agent": UA, "Accept": "application/json"}
    if payload is not None:
        data = json.dumps(payload).encode("utf-8")
        headers["Content-Type"] = "application/json"
    if token:
        headers["Authorization"] = "Bearer " + token
    request = urllib.request.Request(url, data=data, headers=headers,
                                     method="POST" if data is not None else "GET")
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return json.loads(response.read().decode("utf-8", "replace"))
    except urllib.error.HTTPError as error:
        body = error.read().decode("utf-8", "replace")
        raise AuthError(_friendly_http_error(url, error.code, body)) from error
    except urllib.error.URLError as error:
        raise AuthError(f"网络连接失败：{error.reason}") from error


def _friendly_http_error(url: str, code: int, body: str) -> str:
    detail = ""
    try:
        parsed = json.loads(body)
        detail = parsed.get("error_description") or parsed.get("error") or ""
        xerr = str(parsed.get("XErr") or "")
        if xerr == "2148916233":
            detail = "该微软账号还没有创建 Xbox 档案，请先在 xbox.com 登录一次后再试。"
        elif xerr == "2148916238":
            detail = "该账号是未成年人账号，需要家长在微软家庭组里授权。"
    except ValueError:
        detail = body[:200]
    return f"微软接口返回 {code}：{detail or '未知错误'}"


def _form(url: str, fields: dict, timeout: int = 30) -> dict:
    data = urllib.parse.urlencode(fields).encode("utf-8")
    request = urllib.request.Request(url, data=data, headers={
        "User-Agent": UA,
        "Content-Type": "application/x-www-form-urlencoded",
        "Accept": "application/json",
    }, method="POST")
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return json.loads(response.read().decode("utf-8", "replace"))
    except urllib.error.HTTPError as error:
        body = error.read().decode("utf-8", "replace")
        try:
            payload = json.loads(body)
        except ValueError:
            raise AuthError(f"登录接口返回 {error.code}：{body[:200]}") from error
        raise AuthError(payload.get("error_description") or payload.get("error")
                        or f"登录接口返回 {error.code}") from error
    except urllib.error.URLError as error:
        raise AuthError(f"网络连接失败：{error.reason}") from error


class MicrosoftLogin:
    """微软账号登录，需要你在 Azure 里注册一个免费的桌面应用并填入 Client ID。"""

    def __init__(self, client_id: str, log=None):
        self.client_id = (client_id or "").strip()
        self.log = log or (lambda *args, **kwargs: None)

    def _require_client_id(self) -> str:
        if not self.client_id:
            raise AuthError("还没有填写微软应用 Client ID，去设置里填上再登录（README 有 3 步教程）。")
        return self.client_id

    # --------------------------------------------------------------- 设备代码
    def start_device_code(self) -> dict:
        client_id = self._require_client_id()
        return _form(DEVICE_CODE_URL, {"client_id": client_id, "scope": SCOPE})

    def poll_token(self, device_code: str, interval: int = 5, expires_in: int = 900,
                   on_status=None) -> dict:
        client_id = self._require_client_id()
        deadline = time.time() + expires_in
        wait = max(2, int(interval))
        status = on_status or (lambda *args, **kwargs: None)
        while time.time() < deadline:
            time.sleep(wait)
            try:
                return _form(TOKEN_URL, {
                    "grant_type": "urn:ietf:params:oauth:grant-type:device_code",
                    "client_id": client_id,
                    "device_code": device_code,
                })
            except AuthError as error:
                message = str(error)
                if "authorization_pending" in message:
                    status("等待你在浏览器里完成登录…")
                    continue
                if "slow_down" in message:
                    wait += 5
                    continue
                if "expired_token" in message or "code_expired" in message:
                    raise AuthError("验证码已过期，请重新登录。") from error
                if "authorization_declined" in message:
                    raise AuthError("你在网页上取消了授权。") from error
                raise
        raise AuthError("登录等待超时，请重试。")

    # --------------------------------------------------------------- 换取令牌
    def _xbox_chain(self, msa_access_token: str) -> tuple[str, str]:
        xbl = _request(XBOX_AUTH_URL, {
            "Properties": {"AuthMethod": "RPS", "SiteName": "user.auth.xboxlive.com",
                           "RpsTicket": "d=" + msa_access_token},
            "RpsTicket": "d=" + msa_access_token,
            "TokenType": "JWT",
        })
        xsts = _request(XSTS_URL, {
            "Properties": {"SandboxId": "RETAIL", "UserTokens": [xbl["Token"]]},
            "RpsTicket": "d=" + msa_access_token,
            "TokenType": "JWT",
        })
        claims = (xsts.get("DisplayClaims") or {}).get("xui") or [{}]
        return xsts["Token"], claims[0].get("uhs", "")

    def _minecraft_account(self, refresh_token: str, expires_at: int) -> dict:
        client_id = self._require_client_id()
        payload = _form(TOKEN_URL, {
            "grant_type": "refresh_token",
            "client_id": client_id,
            "refresh_token": refresh_token,
            "scope": SCOPE,
        })
        msa_token = payload.get("access_token")
        refresh_token = payload.get("refresh_token", refresh_token)
        if not msa_token:
            raise AuthError("微软令牌刷新失败，请重新登录。")
        return self._finish(msa_token, refresh_token, client_id)

    def _finish(self, msa_access_token: str, refresh_token: str, client_id: str) -> dict:
        xsts_token, uhs = self._xbox_chain(msa_access_token)
        mc = _request(MC_LOGIN_URL, {"identityToken": f"XBL3.0 x={uhs};{xsts_token}"})
        access_token = mc.get("access_token")
        if not access_token:
            raise AuthError("Minecraft 服务没有返回访问令牌，这个账号可能没有购买 Minecraft。")
        profile = _request(MC_PROFILE_URL, token=access_token)
        if not profile.get("id"):
            raise AuthError("该账号下没有 Minecraft: Java Edition 的所有权。")
        return {
            "type": "msa",
            "name": profile.get("name", ""),
            "uuid": profile.get("id", "").replace("-", ""),
            "access_token": access_token,
            "user_type": "msa",
            "xuid": str(profile.get("xuid") or ""),
            "clientid": client_id,
            "refresh_token": refresh_token,
            "expires_at": int(time.time()) + int(mc.get("expires_in") or 86400),
            "skins": profile.get("skins") or [],
        }

    # ------------------------------------------------------------------ 对外
    def login_with_device_code(self, on_code=None, on_status=None) -> dict:
        start = self.start_device_code()
        if on_code:
            on_code(start)
        payload = self.poll_token(start.get("device_code", ""),
                                  int(start.get("interval") or 5),
                                  int(start.get("expires_in") or 900),
                                  on_status=on_status)
        return self._finish(payload.get("access_token", ""),
                            payload.get("refresh_token", ""), self.client_id)

    def refresh(self, account: dict) -> dict:
        if not account.get("refresh_token"):
            raise AuthError("没有保存的刷新令牌，请重新登录。")
        return self._minecraft_account(account["refresh_token"], account.get("expires_at") or 0)
