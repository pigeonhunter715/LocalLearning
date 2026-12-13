import re
from urllib.parse import parse_qs, urlencode

from . import accounts, vault
from .base import Platform
from .transport import clean


def youtube(q):
    if not vault.active("youtube"):
        raise ValueError("YouTube 已停用")
    key = vault.youtube_key(vault.read("youtube"))

    def search(headers):
        return accounts.remote(
            accounts.SEARCH,
            headers=headers,
            query=dict(part="snippet", type="video", q=q, maxResults=8, safeSearch="strict"),
        )

    data = (
        search({"X-Goog-Api-Key": key})
        if key
        else accounts.authorized(
            "youtube", lambda account: search({"Authorization": "Bearer " + account["access_token"]})
        )
    )
    if not isinstance(data.get("items"), list):
        raise ValueError("YouTube 搜索响应无效")
    out = []
    for v in data.get("items", []):
        key = v.get("id", {}).get("videoId", "")
        if not re.fullmatch("[A-Za-z0-9_-]{11}", key):
            continue
        sn = v["snippet"]
        out.append(
            dict(
                provider="youtube",
                key=key,
                title=clean(sn.get("title")),
                author=clean(sn.get("channelTitle")),
                url="https://www.youtube.com/watch?v=" + key,
                license="",
            )
        )
    return out


def parse(u):
    if u.hostname == "youtu.be":
        code = u.path[1:]
    elif u.hostname in ("youtube.com", "www.youtube.com", "m.youtube.com"):
        code = (
            parse_qs(u.query).get("v", [""])[0]
            if u.path == "/watch"
            else u.path[8:]
            if u.path.startswith("/shorts/")
            else ""
        )
    else:
        return None
    if not re.fullmatch("[A-Za-z0-9_-]{11}", code):
        return None
    return code, "https://www.youtube.com/watch?v=" + code


def shortcut(topic):
    return "https://www.youtube.com/results?" + urlencode(dict(search_query=topic))


PROVIDER = Platform(
    "youtube",
    "YouTube",
    search=youtube,
    parse=parse,
    shortcut=shortcut,
    prefer_english=True,
    required_env="YOUTUBE_API_KEY",
)
