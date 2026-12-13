import json
import os
import re
import urllib.request as request
from urllib.parse import parse_qs, urlencode

from .base import Platform
from .transport import clean


def youtube(q):
    # Opt-in official API. The credential does not enter the URL, task or diagnostics.
    class NoRedirect(request.HTTPRedirectHandler):
        def redirect_request(self, *args):
            raise ValueError("跳过重定向")

    url = "https://www.googleapis.com/youtube/v3/search?" + urlencode(
        dict(part="snippet", type="video", q=q, maxResults=8, safeSearch="strict")
    )
    req = request.Request(url, headers={"X-Goog-Api-Key": os.environ["YOUTUBE_API_KEY"]})
    try:
        with request.build_opener(NoRedirect()).open(req, timeout=12) as res:
            data = json.loads(res.read(800000))
    except Exception:
        raise ValueError("搜索未成功，请检查接口可用性与配额。") from None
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
