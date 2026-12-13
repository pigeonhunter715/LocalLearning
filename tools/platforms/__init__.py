from settings import SETTINGS

from . import archive, bilibili, dailymotion, openalex, peertube, vault, youtube
from .base import Platform as Platform


def registry(providers):
    result = {}
    for p in providers:
        if not p.code or p.code in result:
            raise ValueError(f"平台编号无效或重复 {p.code}")
        result[p.code] = p
    return result


ALL = registry(m.PROVIDER for m in (archive, openalex, peertube, dailymotion, bilibili, youtube))
LABELS = {k: p.name for k, p in ALL.items()}
if set(SETTINGS.search.enabled) - set(ALL):
    raise ValueError("配置包含未注册的检索平台。")


def enabled():
    return [p for k, p in ALL.items() if vault.active(k)]


def capabilities():
    from .tracks import supported

    return [
        dict(
            code=p.code,
            name=p.name,
            search=p.ready(),
            links=bool(p.parse),
            direct=supported(p.code),
            media=bool(p.media),
            abstracts=p.abstracts,
            shortcut=bool(p.shortcut),
            needs_key=bool(p.required_env and not p.configured()),
        )
        for p in enabled()
    ]


def media_for(code):
    if code not in ALL or not vault.active(code):
        return None
    return ALL[code].media
