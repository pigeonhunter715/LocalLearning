"""Bounded, anonymous public interfaces. Candidate links are never fetched."""

import html
import json
import re
import time
import unicodedata
import urllib.request as request
from urllib.parse import urlencode, urlsplit

from settings import SETTINGS

CAP = SETTINGS.search.max_clip_bytes
HOSTS = {"archive.org", "api.openalex.org", "sepiasearch.org", "api.dailymotion.com"}


def permitted(url):
    try:
        u = urlsplit(url)
        return (
            u.scheme == "https"
            and not u.username
            and not u.password
            and u.port in (443, None)
            and (
                u.hostname in HOSTS
                or bool(re.fullmatch(r"[a-z0-9.-]+\.archive\.org", u.hostname or ""))
            )
            and not re.search(r"[\s\\@\x00-\x1f]", u.netloc)
        )
    except ValueError:
        return False


def link_ok(url):
    try:
        u = urlsplit(url)
        h = u.hostname or ""
        if (
            u.scheme != "https"
            or u.username
            or u.password
            or u.port not in (443, None)
            or not re.fullmatch(r"[a-z0-9.-]+\.[a-z]{2,}", h)
            or h.endswith((".local", ".internal", ".localhost"))
            or re.search(r"[\s\\\x00-\x1f]", url)
        ):
            return False
        return True
    except (TypeError, ValueError):
        return False


class SecureRedirect(request.HTTPRedirectHandler):
    max_redirections = 4

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not permitted(newurl):
            raise ValueError("重定向超出检索接口范围")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def fetch(url, limit, seconds=24):
    if not permitted(url):
        raise ValueError("仅可访问指定检索接口")
    headers = {
        "User-Agent": "LocalLearningDesktop/0.2 (personal study; Windows)",
        "Accept-Encoding": "identity",
    }
    deadline = time.monotonic() + seconds
    with request.build_opener(SecureRedirect()).open(
        request.Request(url, headers=headers), timeout=min(seconds, 18)
    ) as r:
        if r.status != 200 or not permitted(r.url):
            raise ValueError("响应不可用")
        if int(r.headers.get("Content-Length", 0)) > limit:
            raise ValueError("资源超限")
        buf = bytearray()
        while True:
            if time.monotonic() > deadline:
                raise TimeoutError("获取超时")
            b = r.read(min(65536, limit + 1 - len(buf)))
            if not b:
                break
            buf.extend(b)
            if len(buf) > limit:
                raise ValueError("资源超限")
        return bytes(buf)


def api(base, params=None):
    url = base + ("?" + urlencode(params, doseq=True) if params else "")
    return json.loads(fetch(url, 4_000_000))


def clean(x, n=180):
    if isinstance(x, list):
        x = ", ".join(map(str, x))
    s = unicodedata.normalize("NFKC", html.unescape(str(x or "")))
    return re.sub(
        r"\s+", " ", re.sub(r"<[^>]*>|[\x00-\x1f\u202a-\u202e\u2066-\u2069]", " ", s)
    ).strip()[:n]
