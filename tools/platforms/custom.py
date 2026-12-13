"""Declarative sources. Templates can produce public candidates, never media or evidence."""

import hashlib
import http.client
import ipaddress
import json
import re
import secrets
import socket
import ssl
import time
from urllib.parse import parse_qsl, quote, urlsplit
from urllib.request import getproxies

from . import vault
from .base import Platform
from .transport import clean, link_ok

FIELDS = {"name", "link", "web", "api", "items", "identifier", "title", "author"}
IDENT = r"[a-zA-Z0-9_-]{1,120}"
LIMIT = 1_000_000


def template(text, token):
    if not text:
        return None
    if (
        text.count(token) != 1
        or not link_ok(text)
        or re.search(r"[^a-zA-Z0-9_./?=&~%-]", text.removeprefix("https://").replace(token, ""))
        or not text.startswith("https://")
    ):
        raise ValueError("请填写公开 HTTPS 模板并保留一个 " + token + " 占位符。")
    u = urlsplit(text)
    if (
        not re.fullmatch(r"(?:[a-z0-9][a-z0-9-]{0,61}[a-z0-9]?\.)+[a-z]{2,63}", u.netloc)
        or u.hostname.endswith((".lan", ".home", ".arpa", ".onion"))
        or ".." in u.path
        or "%" in text
    ):
        raise ValueError("请使用小写公网域名和未编码的路径，不填写端口或登录信息。")
    pairs = parse_qsl(u.query, keep_blank_values=True)
    if any(
        not re.fullmatch(r"[a-zA-Z0-9_.-]+", k)
        or re.search(
            r"^(?:key|auth|sig)$|api[-_]?key|secret|token|password|signature|session|cookie|authorization",
            k,
            re.I,
        )
        or (v != token and not re.fullmatch(r"[\w.-]{0,24}", v))
        for k, v in pairs
    ) or (u.query and len(dict(pairs)) != len(pairs)):
        raise ValueError("只支持公开查询参数，请移除密钥、签名或重复字段。")
    if token not in u.path and token not in dict(pairs).values():
        raise ValueError("占位符应位于路径或作为一个查询参数的完整值。")
    if token == "{id}" and u.query and (len(pairs) != 1 or pairs[0][1] != token):
        raise ValueError("链接只保留视频编号，示例 https://example.com/watch?v={id}")
    return u


def validate(raw):
    if (
        not isinstance(raw, dict)
        or raw.keys() - FIELDS
        or any(not isinstance(v, str) or len(v) > 500 for v in raw.values())
    ):
        raise ValueError("平台配置只能包含受支持的文本字段。")
    data = {k: raw.get(k, "").strip() for k in sorted(FIELDS)}
    name = data["name"]
    if not re.fullmatch(r"[\w\u4e00-\u9fff][\w .·()-]{0,31}", name):
        raise ValueError("平台名称请用 1 至 32 个中文、字母、数字或常用分隔符。")
    if not template(data["link"], "{id}"):
        raise ValueError("请填写视频链接模板。")
    template(data["web"], "{q}")
    if template(data["api"], "{q}"):
        for key in ("items", "identifier", "title", "author"):
            if not data[key] and key in ("items", "author"):
                continue
            if not re.fullmatch(r"[\w-]{1,60}(?:\.[\w-]{1,60}){0,5}", data[key]):
                raise ValueError("请填写结果的编号和标题字段，嵌套字段用点分隔。")
    else:
        for key in ("items", "identifier", "title", "author"):
            data[key] = ""
    return data


def connection(host):
    addresses = socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)
    if not addresses:
        raise OSError
    ips = [ipaddress.ip_address(addr[0]) for *_, addr in addresses]
    # A local tunnel can return synthetic DNS records. Never connect to a
    # benchmarking address or use a proxy specified by the source template.
    if all(ip in ipaddress.ip_network("198.18.0.0/15") for ip in ips):
        proxy = urlsplit(getproxies().get("https", ""))
        if (
            proxy.scheme == "http"
            and proxy.hostname in ("127.0.0.1", "::1")
            and proxy.port
            and not proxy.username
            and not proxy.password
        ):
            conn = http.client.HTTPSConnection(proxy.hostname, proxy.port, timeout=8)
            conn.set_tunnel(host, 443)
            return conn
    for ip in ips:
        if (
            not ip.is_global
            or ip.is_multicast
            or ip.is_reserved
            or (ip.version == 6 and (ip.ipv4_mapped or ip.sixtofour or ip.teredo))
        ):
            raise OSError
    family, _, _, _, addr = addresses[0]
    conn = http.client.HTTPSConnection(host, timeout=8)
    with socket.socket(family, socket.SOCK_STREAM) as sock:
        sock.settimeout(8)
        sock.connect(addr)
        conn.sock = ssl.create_default_context().wrap_socket(sock, server_hostname=host)
    conn.auto_open = False
    return conn


def public_json(url):
    """GET once, without credentials, compression, cookies or redirects."""
    u = urlsplit(url)
    try:
        deadline = time.monotonic() + 12
        conn = connection(u.hostname)
        try:
            conn.request(
                "GET",
                (u.path or "/") + ("?" + u.query if u.query else ""),
                headers={"Accept": "application/json", "Accept-Encoding": "identity"},
            )
            with conn.getresponse() as response:
                if response.status != 200 or int(response.getheader("Content-Length") or 0) > LIMIT:
                    raise ValueError
                buf = bytearray()
                while part := response.read1(65536):
                    buf.extend(part)
                    if len(buf) > LIMIT or time.monotonic() > deadline:
                        raise ValueError
                return json.loads(buf)
        finally:
            conn.close()
    except (OSError, http.client.HTTPException, ValueError, RecursionError, OverflowError):
        raise ValueError("无法读取公开 JSON 接口。请检查域名、响应格式或网络，接口不能跳转。") from None


def field(obj, path):
    if not path:
        return obj
    for key in path.split("."):
        if not isinstance(obj, dict):
            return None
        obj = obj.get(key)
    return obj


def adapter(code, data):
    link = data["link"]
    sample = urlsplit(link)
    pattern = re.compile(re.escape(sample.path).replace(re.escape("{id}"), "(" + IDENT + ")"))

    def canonical(key):
        return link.replace("{id}", key)

    def parse(u):
        if u.netloc.lower() != sample.netloc:
            return None
        match = pattern.fullmatch(u.path)
        if not match:
            return None
        if sample.query:
            param = parse_qsl(sample.query)[0][0]
            values = [v for k, v in parse_qsl(u.query, keep_blank_values=True) if k == param]
            if len(values) != 1 or not re.fullmatch(IDENT, values[0]):
                return None
            key = values[0]
        else:
            key = match[1]
        return key, canonical(key)

    def search(q):
        rows = field(public_json(data["api"].replace("{q}", quote(q, safe=""))), data["items"])
        if not isinstance(rows, list):
            raise ValueError("未找到结果数组，请检查列表字段。")
        found = {}
        for item in rows[:80]:
            key = field(item, data["identifier"])
            title = field(item, data["title"])
            if type(key) not in (str, int) or not re.fullmatch(IDENT, str(key)):
                continue
            if not isinstance(title, str) or not clean(title):
                continue
            author = field(item, data["author"]) if data["author"] else ""
            found[str(key)] = dict(
                provider=code,
                key=str(key),
                title=clean(title),
                url=canonical(str(key)),
                author=clean(author) if isinstance(author, str) else "",
                license="",
            )
            if len(found) >= 8:
                break
        if rows and not found:
            raise ValueError("收到结果但没有有效的编号和标题，请检查字段映射。")
        return list(found.values())

    def shortcut(q):
        return data["web"].replace("{q}", quote(q, safe=""))

    return Platform(
        code,
        data["name"],
        parse=parse,
        shortcut=shortcut if data["web"] else None,
        search=search if data["api"] else None,
        one_query=True,
    )


def entries(db=None):
    if db is None:
        if not vault.path().exists():
            return {}
        with vault.connection(vault.path()) as conn:
            return entries(conn)
    if not db.execute("SELECT 1 FROM sqlite_master WHERE name='custom_source'").fetchone():
        return {}
    return {
        code: validate(json.loads(spec))
        for code, spec in db.execute("SELECT code,spec FROM custom_source ORDER BY rowid")
    }


def revision(data):
    return hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()


def check_revision(items, code, expected):
    if code not in items or revision(items[code]) != expected:
        raise ValueError("平台配置已变化，请重新选择该平台。")


def switch(code, expected, op, value):
    with vault.connection(vault.path(), True) as db:
        items = entries(db)
        check_revision(items, code, expected)
        if op == "automatic":
            if (
                not items[code]["api"]
                or not db.execute(
                    "SELECT 1 FROM preference WHERE code=? AND enabled=1", (code,)
                ).fetchone()
            ):
                raise ValueError("请先启用平台并配置搜索接口。")
            db.execute("UPDATE preference SET automatic=? WHERE code=?", (value, code))
        else:
            db.execute("UPDATE preference SET enabled=? WHERE code=?", (value, code))


def change(body, builtins):
    code = body.get("code", "")
    if not isinstance(code, str):
        raise ValueError("平台编号无效。")
    with vault.connection(vault.path(), True) as db:
        db.execute(
            "CREATE TABLE IF NOT EXISTS custom_source(code TEXT PRIMARY KEY, spec TEXT NOT NULL)"
        )
        items = entries(db)
        if code:
            check_revision(items, code, body.get("revision"))
        if body["op"] == "remove_custom":
            if not code:
                raise ValueError("请选择自定义平台。")
            db.execute("DELETE FROM custom_source WHERE code=?", (code,))
            db.execute("DELETE FROM preference WHERE code=?", (code,))
            return dict(message="已移除平台，已有资料和历史任务保留。")
        data = validate(body.get("spec"))
        if not code and len(items) >= 30:
            raise ValueError("最多保存 30 个自定义来源。")
        if any(p.name.casefold() == data["name"].casefold() for p in builtins.values()) or any(
            k != code and (d["name"].casefold() == data["name"].casefold() or d["link"] == data["link"])
            for k, d in items.items()
        ):
            raise ValueError("已存在同名平台或相同链接模板。")
        code = code or "custom_" + secrets.token_hex(8)
        db.execute(
            "INSERT INTO custom_source VALUES(?,?) ON CONFLICT(code) DO UPDATE SET spec=excluded.spec",
            (code, json.dumps(data, ensure_ascii=False)),
        )
        db.execute(
            "INSERT INTO preference(code,automatic) VALUES(?,0) ON CONFLICT(code) DO UPDATE SET automatic=0",
            (code,),
        )
        return dict(message="已保存平台。自动搜索默认关闭。", code=code)
