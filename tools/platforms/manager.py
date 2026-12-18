"""Platform settings and diagnostics. Only non-secret projections leave the server."""

import re
import shutil
import time

from settings import SETTINGS

from . import ALL, PLUGINS, accounts, bili_browser, custom, providers, tracks, vault

FEATURED = ("youtube", "bili")


def describe(code, port, items=None):
    items = custom.entries() if items is None else items
    p = custom.adapter(code, items[code]) if code in items else ALL[code]
    row = vault.read(code)
    allowed = vault.allowed(code)
    enabled = allowed and bool(row["enabled"])
    configured = p.configured()
    automatic = vault.automatic(code, row)
    item = dict(
        code=code,
        name=p.name,
        enabled=enabled,
        allowed=allowed,
        automatic=automatic and configured,
        searchable=bool(p.search),
        ready=enabled and p.ready(),
        configured=configured,
        direct=bool(p.parse and code in tracks.HANDLERS and code in tracks.DOMAINS),
        links=bool(p.parse),
        abstracts=p.abstracts,
        media=bool(p.media),
        plugin=p in PLUGINS,
        spec=items.get(code),
        revision=custom.revision(items[code]) if code in items else None,
        shortcut=p.shortcut("") if p.shortcut else None,
        key=vault.key_source(row) if code == "youtube" else "",
        login=code in FEATURED,
        account=None,
    )
    if code == "bili":
        item["browser"] = bili_browser.status()
    if item["login"]:
        item.update(flow=accounts.status(code), callback=f"http://127.0.0.1:{port}/oauth/{code}")
        if row["account"]:
            expired = row["expires"] <= time.time() + 60
            renewable = bool(row["renewable"] and (code == "youtube" or row["expires"] > time.time()))
            try:
                label = vault.reveal(code, "oauth", row["account"])["label"]
            except (KeyError, ValueError):
                label = "无法读取，请重新授权"
                expired = True
                renewable = False
            item["account"] = dict(
                label=label,
                expires=row["expires"],
                expired=expired,
                renewable=renewable,
                soon=bool(code == "bili" and not expired and row["expires"] < time.time() + 86400),
            )
    return item


def warnings():
    result = []
    for code in FEATURED:
        if code not in SETTINGS.search.enabled:
            continue
        row = vault.read(code)
        if (
            code == "bili"
            and row["enabled"]
            and (bili_browser.status()["account"] or {}).get("expired")
        ):
            result.append(code)
            continue
        if not row["enabled"] or not row["account"]:
            continue
        if code == "youtube" and row["renewable"]:
            continue
        if row["expires"] < time.time() + (86400 if code == "bili" else 60):
            result.append(code)
    return result


def overview(port):
    items = custom.entries()
    order = list(FEATURED) + [k for k in ALL if k not in FEATURED] + list(items)
    return dict(
        items=[describe(k, port, items) for k in order if k in ALL or k in items],
        custom=SETTINGS.search.allow_custom,
        tools={name: bool(shutil.which(name)) for name in ("yt-dlp", "ffmpeg", "ffprobe")},
    )


def diagnose(code, kind, url, provider=None):
    provider = provider or providers()[code]
    if not vault.active(code):
        raise ValueError("请先启用平台")
    if kind == "link" and provider.parse:
        from urllib.parse import urlsplit

        from .transport import link_ok

        parsed = provider.parse(urlsplit(url)) if isinstance(url, str) and link_ok(url) else None
        if not parsed:
            raise ValueError("未匹配当前平台的链接规则。")
        return dict(message="已识别候选链接 · " + parsed[1])
    if kind == "search" and provider.search:
        if not provider.configured():
            raise ValueError("请先保存 API 密钥或连接 YouTube 账号。")
        query = "延时摄影" if code == "bili" else "timelapse"
        found = provider.search(query)
        if code == "bili":
            kind = "账号搜索" if vault.read(bili_browser.KEY)["account"] else "免登录公开搜索"
            return dict(message=f"{kind}返回 {len(found)} 条候选。")
        return dict(message=f"搜索接口响应正常，返回 {len(found)} 条候选。")
    if kind == "media" and tracks.supported(code):
        from direct import parse_link

        target = parse_link(url)
        if target["provider"] != code:
            raise ValueError("请输入当前平台的完整视频链接。")
        duration, options = tracks.inspect(target)
        counts = {k: len(opt) for k, opt in options.items()}
        return dict(
            ok=any(counts.values()),
            message=("已读取公开轨道信息" if any(counts.values()) else "没有发现可用轨道"),
            url=target["url"],
            tracks=counts,
            duration=duration,
        )
    if kind == "browser" and code == "bili":
        return dict(message="已确认 B 站登录 · " + bili_browser.use())
    if kind == "account" and code in FEATURED:
        label = accounts.authorized(code, lambda account: accounts.profile(code, account))
        return dict(message="只读账号验证通过 · " + label)
    raise ValueError("此平台不支持该测试")


def act(body, port):
    if body.get("op") in ("save_custom", "remove_custom"):
        if not SETTINGS.search.allow_custom:
            raise ValueError("本机配置已关闭自定义来源。")
        return custom.change(body, ALL)
    code = body.get("code")
    items = custom.entries()
    available = providers(items)
    if not isinstance(code, str) or code not in available:
        raise ValueError("未知平台")
    op = body.get("op")
    if code in items:
        custom.check_revision(items, code, body.get("revision"))
    if code == "bili" and op in ("web_login", "web_reopen", "web_cancel", "web_check", "web_forget"):
        if op in ("web_login", "web_reopen"):
            bili_browser.begin(reopen=op == "web_reopen")
            return dict(message="请在新窗口完成 B 站登录。")
        if op == "web_cancel":
            bili_browser.cancel()
            return dict(message="已停止等待，请自行关闭专用窗口。")
        if op == "web_check":
            bili_browser.confirm()
            return dict(message="正在确认登录状态。")
        bili_browser.forget()
        return dict(message="已退出知映中的 B 站登录。")
    if op == "test":
        try:
            result = diagnose(code, body.get("kind"), body.get("url", ""), available[code])
            return {"ok": True, **result}
        except accounts.Reconnect as exc:
            return dict(ok=False, message=str(exc)[:190], recheck=True)
        except (ValueError, RuntimeError) as exc:
            return dict(ok=False, message=str(exc)[:190])
        except Exception:
            return dict(ok=False, message="未能读取平台响应，请稍后再试。")
    if op in ("enabled", "automatic"):
        value = body.get("value")
        if type(value) is not bool or not vault.allowed(code):
            raise ValueError("无效设置或平台被本机配置禁用。")
        if op == "automatic" and (not vault.active(code) or not available[code].search):
            raise ValueError("平台未启用或不支持自动检索。")
        if op == "enabled" and not value:
            accounts.cancel(code)
            if code == "bili":
                bili_browser.cancel()
        if code in items:
            custom.switch(code, body["revision"], op, value)
        else:
            vault.save(code, **{op: value})
    elif code == "youtube" and op == "key":
        key = body.get("key", "")
        if not isinstance(key, str) or not re.fullmatch("[A-Za-z0-9_-]{20,160}", key.strip()):
            raise ValueError("密钥格式不正确，请粘贴完整的 API 密钥。")
        vault.save(code, api_key=vault.protect(code, "key", key.strip()))
    elif code == "youtube" and op == "clear_key":
        vault.save(code, api_key=None)
    elif code in FEATURED:
        if op == "begin":
            return accounts.begin(code, body, port)
        if op == "forget":
            accounts.forget(code)
        elif op == "cancel":
            accounts.cancel(code)
        elif op == "refresh":
            accounts.access(code, renew=True)
        elif op == "finish":
            accounts.complete_manual(code, body.get("url"))
        else:
            raise ValueError("未知的账号操作")
    else:
        raise ValueError("平台不支持此操作")
    return dict(message="设置已更新", item=describe(code, port))
