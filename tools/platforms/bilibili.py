import re
from importlib.util import find_spec
from urllib.parse import parse_qs, urlencode, urlsplit

from . import accounts, bili_browser, vault
from .base import Platform
from .transport import clean


def search(q):
    if not vault.active("bili"):
        raise ValueError("哔哩哔哩已停用")
    signed_in = bool(vault.read(bili_browser.KEY)["account"])
    if signed_in or find_spec("playwright"):
        items = []
        cards = bili_browser.use(q) if signed_in else bili_browser.guest_search(q)
        for card in cards:
            href = card.get("href")
            if not isinstance(href, str) or not href.startswith("https://www.bilibili.com/"):
                continue
            parsed = parse(urlsplit(href))
            if parsed:
                items.append(
                    dict(
                        bvid=parsed[0].split("?")[0], title=card.get("title"), author=card.get("author")
                    )
                )
    else:
        data = accounts.remote(accounts.BILI_SEARCH, query=dict(keyword=q, search_type="video", page=1))
        if data.get("code") != 0:
            raise ValueError("哔哩哔哩未开放本次检索，请使用网页搜索。")
        items = (data.get("data") or {}).get("result") or []
    result = []
    seen = set()
    for item in items[:20]:
        key = item.get("bvid")
        if not isinstance(key, str) or not re.fullmatch(r"BV[A-Za-z0-9]{10}", key) or key in seen:
            continue
        seen.add(key)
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
    match = re.fullmatch(r"(?:/(?:zh-Hans|zh-Hant|en))?/video/(BV[A-Za-z0-9]{10})/?", u.path)
    if not match:
        return None
    code = match[1]
    part = parse_qs(u.query).get("p", ["1"])[0]
    if not re.fullmatch("[1-9][0-9]{0,3}", part):
        return None
    suffix = "?p=" + part if part != "1" else ""
    return code + suffix, "https://www.bilibili.com/video/" + code + suffix


def shortcut(topic):
    return "https://search.bilibili.com/all?" + urlencode(dict(keyword=topic))


PROVIDER = Platform("bili", "哔哩哔哩", parse=parse, shortcut=shortcut, search=search, one_query=True)
