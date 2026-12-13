import re
from urllib.parse import urlencode

from .base import Platform


def parse(u):
    if u.hostname not in ("www.bilibili.com", "m.bilibili.com", "bilibili.com"):
        return None
    if not re.fullmatch("/video/BV[A-Za-z0-9]{10}/?", u.path):
        return None
    code = u.path.split("/")[2]
    return code, "https://www.bilibili.com/video/" + code


def shortcut(topic):
    return "https://search.bilibili.com/all?" + urlencode(dict(keyword=topic))


PROVIDER = Platform("bili", "哔哩哔哩", parse=parse, shortcut=shortcut)
