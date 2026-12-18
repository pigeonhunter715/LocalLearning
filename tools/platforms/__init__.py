from settings import SETTINGS

from . import archive, bilibili, custom, dailymotion, openalex, peertube, vault, youtube
from .base import Platform as Platform
from .extensions import PLUGINS


def registry(providers):
    result = {}
    for p in providers:
        if not p.code or p.code in result or p.code.startswith("custom_"):
            raise ValueError(f"平台编号无效或重复 {p.code}")
        result[p.code] = p
    return result


ALL = registry(
    [m.PROVIDER for m in (archive, openalex, peertube, dailymotion, bilibili, youtube)] + list(PLUGINS)
)
LABELS = {k: p.name for k, p in ALL.items()}
if set(SETTINGS.search.enabled) - set(ALL):
    raise ValueError("配置包含未注册的检索平台。")


def providers(items=None):
    items = custom.entries() if items is None else items
    return ALL | {k: custom.adapter(k, spec) for k, spec in items.items()}


def label(code):
    if code.startswith("custom_"):
        return custom.entries().get(code, {}).get("name", "已移除的自定义平台")
    return LABELS.get(code, code)


def enabled(items=None):
    return [p for k, p in providers(items).items() if vault.active(k)]


def capabilities():
    from . import bili_browser
    from .tracks import supported

    items = custom.entries()
    account = bili_browser.status()["account"]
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
            **({"revision": custom.revision(items[p.code])} if p.code in items else {}),
            **(
                {"revision": account.get("session", "")}
                if p.code == "bili" and account and p.ready()
                else {}
            ),
        )
        for p in enabled(items)
    ]


def media_for(code):
    if code not in ALL or not vault.active(code):
        return None
    return ALL[code].media
