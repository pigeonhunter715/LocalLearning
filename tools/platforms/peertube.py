from .base import Platform
from .transport import api, clean, link_ok


def peer(q):
    data = api("https://sepiasearch.org/api/v1/search/videos", dict(search=q, count=8, nsfw="false"))
    return [
        dict(
            provider="peer",
            key=clean(v.get("uuid")),
            title=clean(v.get("name")),
            url=v["url"],
            author=clean((v.get("account") or {}).get("displayName")),
            license="",
        )
        for v in data.get("data", [])
        if not v.get("nsfw") and link_ok(v.get("url", ""))
    ]


PROVIDER = Platform("peer", "PeerTube", search=peer)
