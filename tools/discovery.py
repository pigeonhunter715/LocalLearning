"""Shared search, ranking and link import. Platform details live in platforms/."""

import re
from concurrent.futures import ThreadPoolExecutor, as_completed
from urllib.parse import urlsplit

from platforms import LABELS, enabled, media_for
from platforms.archive import clip_license, ident, pick_file
from platforms.dailymotion import daily
from platforms.transport import CAP, clean, link_ok, permitted
from settings import SETTINGS

# Compatibility imports for the existing CLI, tests and local scripts.
__all__ = [
    "CAP",
    "LABELS",
    "clean",
    "link_ok",
    "permitted",
    "clip_license",
    "ident",
    "pick_file",
    "daily",
    "tokens",
    "rank",
    "platform_link",
    "shortcuts",
    "discover",
]


def tokens(q):
    return set(
        w.casefold()
        for w in re.findall("[a-zA-Z0-9]{2,}|[\u4e00-\u9fff]", q)
        if w.lower() not in {"the", "and", "for", "of", "with", "how", "video", "to"}
    )


def rank(rows, queries):
    unique = {}
    seen = set()
    for c in rows:
        if not c.get("title") or not link_ok(c["url"]):
            continue
        words = tokens(c["title"])
        relevance = max((len(words & tokens(q)) / max(1, len(tokens(q))) for q in queries), default=0)
        usable = bool(c.get("abstract") or (media_for(c["provider"]) and c["license"]))
        small = 0 < int(c.get("size", 0)) <= CAP
        c["score"] = round(
            0.62 * relevance + 0.22 * usable + 0.08 * small + 0.08 * bool(c.get("author")), 3
        )
        c["reason"] = f"标题词重合 {round(relevance * 100)}% · " + (
            "可选摘要" if c.get("abstract") else "可检查视频" if usable else "仅线索"
        )
        c["match"] = round(relevance, 3)
        if c["url"] not in unique or unique[c["url"]]["score"] < c["score"]:
            unique[c["url"]] = c
    out = []
    for c in sorted(unique.values(), key=lambda r: (-r["score"], r.get("size", 0), r["url"])):
        title = re.sub(r"\W", "", c["title"].casefold())
        if not title or title in seen:
            continue
        seen.add(title)
        out.append(c)
    return out[: SETTINGS.search.max_candidates]


def platform_link(line):
    found = re.search(r"https://[^\s]+", line)
    if not found or not link_ok(found[0]):
        raise ValueError("请按行粘贴支持的视频完整链接，可附标题。")
    u = urlsplit(found[0])
    name = clean(line[: found.start()] + " " + line[found.end() :])
    for p in enabled():
        parsed = p.parse(u) if p.parse else None
        if not parsed:
            continue
        code, url = parsed
        if not link_ok(url):
            raise ValueError("无法识别链接。")
        return dict(
            provider=p.code,
            key=code,
            url=url,
            title=name or p.name + " · " + code,
            author="",
            license="",
            reason="手动或 AI 提供的候选，未读取视频内容",
            score=0,
            match=0,
            status="仅线索",
        )
    raise ValueError(
        "当前只接受以下平台的完整视频链接 " + "、".join(p.name for p in enabled() if p.parse)
    )


def shortcuts(queries):
    if not queries:
        return []
    return [(p.name, p.shortcut(p.queries(queries)[0])) for p in enabled() if p.shortcut]


def discover(queries):
    items = []
    errors = []

    def per_provider(p):
        out = []
        problems = []
        for q in p.queries(queries):
            try:
                for item in p.search(q):
                    if (
                        not isinstance(item, dict)
                        or item.get("provider") != p.code
                        or not link_ok(item.get("url", ""))
                    ):
                        continue
                    # Copy declared transport fields only. A provider cannot set task state or evidence IDs.
                    c = {k: clean(item.get(k)) for k in ("key", "title", "author", "license")}
                    if not c["key"] or not c["title"]:
                        continue
                    c.update(provider=p.code, url=item["url"])
                    if p.abstracts and item.get("abstract"):
                        c["abstract"] = clean(item["abstract"], 2400)
                    if p.media:
                        c["size"] = int(item.get("size") or 0)
                    out.append(c)
            except Exception as exc:
                problems.append(p.name + " · " + clean(str(exc), 110))
                if any(x in problems[-1] for x in ("429", "403")):
                    break
        return out, problems

    with ThreadPoolExecutor(max_workers=3) as pool:
        for f in as_completed([pool.submit(per_provider, p) for p in enabled() if p.ready()]):
            a, b = f.result()
            items.extend(a)
            errors.extend(b)
    return rank(items, queries), errors
