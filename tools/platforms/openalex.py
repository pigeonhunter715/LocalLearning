from .base import Platform
from .transport import api, clean, link_ok


def known_abstract(d):
    inv = d.get("abstract_inverted_index") or {}
    if not isinstance(inv, dict):
        return ""
    tokens = sorted(
        (pos, word)
        for word, positions in inv.items()
        for pos in positions
        if isinstance(pos, int) and 0 <= pos < 500
    )
    return clean(" ".join(w for i, w in tokens), 2400)


def paper(q):
    data = api(
        "https://api.openalex.org/works",
        {
            "search": q,
            "per_page": 8,
            "filter": "is_oa:true,has_abstract:true,is_retracted:false",
            "select": "id,title,doi,primary_location,abstract_inverted_index,authorships,publication_year",
        },
    )
    result = []
    for d in data.get("results", []):
        loc = d.get("primary_location") or {}
        lic = {"cc-by": "CC BY", "cc0": "CC0"}.get(loc.get("license"), "")
        url = d.get("doi") or d.get("id")
        if not link_ok(url):
            continue
        authors = d.get("authorships") or []
        author = clean((authors[0].get("author") or {}).get("display_name")) if authors else ""
        abstract = known_abstract(d) if lic else ""
        result.append(
            dict(
                provider="paper",
                key=d.get("id"),
                title=clean(d.get("title")),
                url=url,
                author=author,
                license=lic,
                year=d.get("publication_year"),
                abstract=abstract,
            )
        )
    return result


PROVIDER = Platform("paper", "OpenAlex", search=paper, abstracts=True)
