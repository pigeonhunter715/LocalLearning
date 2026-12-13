import re
from urllib.parse import parse_qs, urlencode

from . import accounts, vault
from .base import Platform
from .transport import clean


def search(q):
    if not vault.active("bili"):
        raise ValueError("哔哩哔哩已停用")
    data = accounts.remote(accounts.BILI_SEARCH, query=dict(keyword=q, search_type="video", page=1))
    if data.get("code") != 0:
        raise ValueError("哔哩哔哩未开放本次检索，请使用网页搜索。")
    items = (data.get("data") or {}).get("result") or []
    result = []
    for item in items[:20]:
        key = item.get("bvid")
        if not isinstance(key, str) or not re.fullmatch(r"BV[A-Za-z0-9]{10}", key):
            continue
        result.append(
            dict(
                provider="bili",
                key=key,
                url="https://www.bilibili.com/video/" + key,
                title=clean(item.get("title")),
                author=clean(item.get("author")),
                license="",
            )
        )
        if len(result) >= 8:
            break
    return result


def parse(u):
    if u.hostname not in ("www.bilibili.com", "m.bilibili.com", "bilibili.com"):
        return None
    if not re.fullmatch("/video/BV[A-Za-z0-9]{10}/?", u.path):
        return None
    code = u.path.split("/")[2]
    part = parse_qs(u.query).get("p", ["1"])[0]
    if not re.fullmatch("[1-9][0-9]{0,3}", part):
        return None
    suffix = "?p=" + part if part != "1" else ""
    return code + suffix, "https://www.bilibili.com/video/" + code + suffix


def shortcut(topic):
    return "https://search.bilibili.com/all?" + urlencode(dict(keyword=topic))


PROVIDER = Platform("bili", "哔哩哔哩", parse=parse, shortcut=shortcut, search=search, one_query=True)
