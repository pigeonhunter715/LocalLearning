"""Read-only platform authorization. Never share these tokens with the media resolver."""

import base64
import hashlib
import hmac
import json
import re
import secrets
import threading
import time
from http.client import HTTPException
from urllib import error, request
from urllib.parse import parse_qs, urlencode, urlsplit

from . import vault
from .transport import clean, link_ok

SCOPE = "https://www.googleapis.com/auth/youtube.readonly"
GOOGLE = "https://oauth2.googleapis.com/token"
BILI = "https://api.bilibili.com/x/account-oauth2/v1/"
PROFILE = "https://member.bilibili.com/arcopen/fn/user/account/info"
CHANNELS = "https://www.googleapis.com/youtube/v3/channels"
SEARCH = "https://www.googleapis.com/youtube/v3/search"
BILI_SEARCH = "https://api.bilibili.com/x/web-interface/search/type"
ENDPOINTS = {BILI_SEARCH, GOOGLE, BILI + "token", BILI + "refresh_token", PROFILE, CHANNELS, SEARCH}
CODES = ("bili", "youtube")
TIMEOUT = 600
_pending = {}
_outcomes = {}
_lock = threading.RLock()


class NoRedirect(request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        raise ValueError("服务请求被重定向，已停止。")


class Reconnect(ValueError):
    pass


def remote(endpoint, *, query=None, headers=None, form=None):
    """Only fixed HTTPS endpoints. No raw response bodies, secrets or request URLs in errors."""
    if endpoint not in ENDPOINTS:
        raise ValueError("不支持的授权接口")
    url = endpoint + ("?" + urlencode(query) if query else "")
    try:
        req = request.Request(
            url,
            data=urlencode(form).encode() if form is not None else None,
            headers={"Accept": "application/json", **(headers or {})},
        )
        with request.build_opener(NoRedirect()).open(req, timeout=15) as res:
            raw = res.read(1000001)
            if len(raw) > 1000000:
                raise ValueError()
            data = json.loads(raw)
            if not isinstance(data, dict):
                raise ValueError()
    except error.HTTPError as exc:
        with exc:
            body = exc.read(8192)
        if exc.code == 412:
            raise ValueError("哔哩哔哩拒绝公开访问（HTTP 412），请使用网页搜索或稍后重试。") from None
        if exc.code == 401 or b"invalid_grant" in body:
            raise Reconnect("授权已失效，请重新连接账号。") from None
        if b"API_KEY_INVALID" in body or b"keyInvalid" in body:
            raise ValueError("API 密钥无效，请更换后重试。") from None
        if b"quotaExceeded" in body or exc.code == 429:
            raise ValueError("服务配额已用完或请求过于频繁，请稍后重试。") from None
        if exc.code == 403:
            raise ValueError("访问被拒绝，请检查 API 是否启用、凭据限制及权限。") from None
        raise ValueError(f"平台返回 HTTP {exc.code}，请检查应用配置。") from None
    except (ValueError, OSError, HTTPException, TypeError):
        raise ValueError("平台连接失败，请检查网络或稍后重试。") from None
    if endpoint.startswith(BILI) or endpoint == PROFILE:
        if data.get("code") != 0 or not isinstance(data.get("data"), dict):
            if endpoint == PROFILE:
                raise Reconnect("账号信息不可用，请核对 USER_INFO 权限与授权状态。")
            raise Reconnect("哔哩哔哩拒绝授权，请核对应用与回调设置后重新连接。")
        data = data["data"]
    return data


def begin(code, body, port):
    if code not in CODES or not vault.active(code):
        raise ValueError("请先启用对应平台")
    client = body.get("client", "")
    secret = body.get("secret", "")
    if not isinstance(client, str) or not re.fullmatch(r"[A-Za-z0-9_.-]{4,220}", client):
        raise ValueError("请填写应用的 Client ID")
    if not isinstance(secret, str) or not re.fullmatch(r"[!-~]{6,512}", secret):
        raise ValueError("请填写应用的 Client Secret")
    callback = f"http://127.0.0.1:{port}/oauth/{code}"
    state = secrets.token_hex(32)
    app = dict(client_id=client, client_secret=secret)
    manual = False
    if code == "youtube":
        if not client.endswith(".apps.googleusercontent.com"):
            raise ValueError("请选择 Google 桌面应用的 OAuth 客户端")
        verifier = secrets.token_urlsafe(64)
        challenge = (
            base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
        )
        url = "https://accounts.google.com/o/oauth2/v2/auth?" + urlencode(
            dict(
                client_id=client,
                redirect_uri=callback,
                response_type="code",
                scope=SCOPE,
                state=state,
                access_type="offline",
                prompt="consent",
                code_challenge=challenge,
                code_challenge_method="S256",
            )
        )
        app.update(code_verifier=verifier, redirect_uri=callback)
    else:
        custom = body.get("callback", "")
        if custom and custom != callback:
            if (
                not isinstance(custom, str)
                or len(custom) > 1000
                or not link_ok(custom)
                or "?" in custom
                or "#" in custom
            ):
                raise ValueError("请使用当前本机回调，或自己管理的已登记 HTTPS 地址，不含参数和片段。")
            manual = True
            callback = custom
        url = "https://account.bilibili.com/pc/account-pc/auth/oauth?" + urlencode(
            dict(client_id=client, gourl=callback, state=state)
        )
    item = dict(
        state=state,
        expires=time.monotonic() + TIMEOUT,
        manual=manual,
        callback=callback,
        generation=vault.read(code)["generation"],
        app=vault.protect(code, "pending", app),
    )
    with _lock:
        _pending[code] = item
        _outcomes.pop(code, None)
    return dict(url=url, manual=manual, callback=callback)


def pending(code):
    with _lock:
        item = _pending.get(code)
        if item and item["expires"] <= time.monotonic():
            _pending.pop(code)
            _outcomes[code] = "授权窗口已过期，请重新连接。"
            return None
        return item


def status(code):
    item = pending(code)
    return dict(
        waiting=bool(item), manual=bool(item and item["manual"]), message=_outcomes.get(code, "")
    )


def cancel(code):
    with _lock:
        _pending.pop(code, None)
        _outcomes.pop(code, None)


def forget(code):
    with _lock:
        cancel(code)
        vault.account_save(code, None, vault.read(code)["generation"])


def exchange(code, app, grant, previous=None):
    fields = {**app, "grant_type": "refresh_token" if previous else "authorization_code", **grant}
    if code == "youtube":
        data = remote(GOOGLE, form=fields)
        if "scope" in data and SCOPE not in str(data["scope"]).split():
            raise ValueError("未授予 YouTube 只读权限")
    else:
        data = remote(BILI + ("refresh_token" if previous else "token"), query=fields, form={})
        if "scopes" in data and "USER_INFO" not in (data.get("scopes") or []):
            raise ValueError("应用缺少 USER_INFO 权限")
    try:
        token = data["access_token"]
        if not isinstance(token, str) or not re.fullmatch(r"[!-~]{5,8192}", token):
            raise ValueError()
        expiry = int(data["expires_in"])
        if code == "youtube" or expiry < 1000000000:
            expiry += int(time.time())
        if not time.time() < expiry < 10**11:
            raise ValueError()
    except (KeyError, ValueError, TypeError, OverflowError):
        raise ValueError("授权响应不完整，请重新连接。") from None
    return dict(
        client_id=app["client_id"],
        client_secret=app["client_secret"],
        access_token=token,
        expires=expiry,
        refresh_token=data.get("refresh_token") or (previous or {}).get("refresh_token"),
    )


def profile(code, account):
    token = account["access_token"]
    if code == "youtube":
        data = remote(
            CHANNELS,
            headers={"Authorization": "Bearer " + token},
            query=dict(part="snippet", mine="true", maxResults=1),
        )
        items = data.get("items") or []
        if not items:
            return "已授权，未找到频道"
        return clean(items[0]["snippet"]["title"], 64) or "已授权"
    signed = {
        "x-bili-accesskeyid": account["client_id"],
        "x-bili-content-md5": hashlib.md5(b"").hexdigest(),
        "x-bili-timestamp": str(int(time.time())),
        "x-bili-signature-method": "HMAC-SHA256",
        "x-bili-signature-version": "2.0",
        "x-bili-signature-nonce": secrets.token_hex(16),
    }
    message = "\n".join(k + ":" + signed[k] for k in sorted(signed))
    signature = hmac.new(
        account["client_secret"].encode(), message.encode(), hashlib.sha256
    ).hexdigest()
    data = remote(
        PROFILE,
        headers={
            **signed,
            "Authorization": signature,
            "Access-Token": token,
            "Content-Type": "application/json",
        },
    )
    return clean(data.get("name") or data.get("nickname") or data.get("username") or "已授权", 64)


def complete(code, params, manual=False):
    with _lock:
        item = pending(code)
        state = params.get("state", "")
        if (
            not item
            or item["manual"] != manual
            or not isinstance(state, str)
            or not state.isascii()
            or not secrets.compare_digest(state, item["state"])
            or item.get("busy")
        ):
            raise ValueError("授权请求已失效，请回到工作台重新发起。")
        item["busy"] = True
    try:
        grant = params.get("code")
        if "error" in params or not isinstance(grant, str) or not 1 <= len(grant) <= 3000:
            raise ValueError("未获得授权，原有设置已保留。")
        if not vault.active(code):
            raise ValueError("平台已停用")
        app = vault.reveal(code, "pending", item["app"])
        account = exchange(code, app, {"code": grant})
        account["label"] = profile(code, account)
        with _lock:
            if pending(code) is not item or not vault.active(code):
                raise ValueError("授权已取消或过期。")
            vault.account_save(code, account, item["generation"])
            _pending.pop(code)
            _outcomes[code] = "账号已连接"
    except Exception as exc:
        message = str(exc) if isinstance(exc, ValueError) else "授权未完成，请检查应用权限后重试。"
        with _lock:
            if pending(code) is item:
                _pending.pop(code)
                _outcomes[code] = message
        raise ValueError(message) from None


def complete_manual(code, url):
    item = pending(code)
    if (
        not item
        or not item["manual"]
        or not isinstance(url, str)
        or len(url) > 6000
        or url.split("?")[0] != item["callback"]
    ):
        raise ValueError("请粘贴本次授权后跳转的完整地址。")
    parts = parse_qs(urlsplit(url).query)
    complete(code, {k: v[0] for k, v in parts.items() if len(v) == 1}, True)


def access(code, renew=False):
    if not vault.active(code):
        raise ValueError("平台已停用")
    row = vault.read(code)
    old = vault.reveal(code, "oauth", row["account"])
    if not old:
        raise ValueError("请先连接账号")
    if not row["expires"]:
        raise Reconnect("该授权已失效，请重新连接。")
    if old["expires"] > time.time() + 60 and not renew:
        return old
    if not old.get("refresh_token") or (code == "bili" and old["expires"] <= time.time()):
        raise Reconnect("该账号需要重新授权。")
    if code == "bili" and not renew:
        raise Reconnect("授权即将到期，请在平台管理中续期。")
    app = {k: old[k] for k in ("client_id", "client_secret")}
    try:
        new = exchange(code, app, {"refresh_token": old["refresh_token"]}, old)
    except Reconnect:
        invalidate(code, row["generation"])
        raise
    new["label"] = old["label"]
    vault.account_save(code, new, row["generation"])
    return new


def invalidate(code, generation):
    # A delayed 401 must never clear a newly authorized account.
    vault.save(code, expected=generation, expires=0, renewable=0, generation=generation + 1)


def authorized(code, operation):
    account = access(code)
    row = vault.read(code)
    if (
        not row["enabled"]
        or not row["account"]
        or vault.reveal(code, "oauth", row["account"])["access_token"] != account["access_token"]
    ):
        raise ValueError("授权状态已变化，请重试。")
    try:
        return operation(account)
    except Reconnect:
        invalidate(code, row["generation"])
        raise
