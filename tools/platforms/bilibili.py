import re
from urllib.parse import parse_qs, urlencode

from .base import Platform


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


PROVIDER = Platform("bili", "哔哩哔哩", parse=parse, shortcut=shortcut)
