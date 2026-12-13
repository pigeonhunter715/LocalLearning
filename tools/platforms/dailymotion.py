import re

from .base import Platform
from .transport import api, clean


def daily(q):
    data = api(
        "https://api.dailymotion.com/videos",
        dict(search=q, limit=8, fields="id,title,owner.screenname,duration"),
    )
    return [
        dict(
            provider="daily",
            key=v["id"],
            title=clean(v.get("title")),
            author=clean(v.get("owner.screenname")),
            url="https://www.dailymotion.com/video/" + v["id"],
            license="",
        )
        for v in data.get("list", [])
        if re.fullmatch("[A-Za-z0-9]{3,20}", str(v.get("id") or ""))
    ]


PROVIDER = Platform("daily", "Dailymotion", search=daily, prefer_english=True)
