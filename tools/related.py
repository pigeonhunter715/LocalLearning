"""Group matching current statements without changing claim ids, evidence or grants."""

import re
import unicodedata
from collections import defaultdict


def normalize(text):
    text = unicodedata.normalize("NFC", text).translate(str.maketrans("，：；！？", ",:;!?"))
    return " ".join(text.split()).rstrip("。.")


def skeleton(text):
    """A shared sentence with different numbers or negation is a review hint only."""
    text = re.sub(r"[-+]?\d+(?:[.,]\d+)?", "#", text)
    text = re.sub(r"无需|不能|可以|不应|应该|不得|禁止|不可|需要|不|没|无|\b(?:not|never)\b", "", text)
    return "".join(text.split())


def grouped(cards):
    groups = defaultdict(list)
    for card in cards:
        key = normalize(card["text"]) or card["text"]
        groups[key].append(card)
    return groups


def identities(rows):
    # Identical bytes or multiple tracks of the same published URL count once.
    parent = {}

    def root(key):
        trail = []
        while key in parent and parent[key] != key:
            trail.append(key)
            key = parent[key]
        for prior in trail:
            parent[prior] = key
        return key

    sources = {}
    for sid, digest, url in rows:
        sources[sid] = digest
        if url:
            parent[root(digest)] = root(url)
    return {sid: root(digest) for sid, digest in sources.items()}


def evidence_rows(cursor):
    rows = [dict(r) for r in cursor]
    sources = identities((r["source_id"], r["independence_group"], r.pop("origin_key")) for r in rows)
    for row in rows:
        row["independence_group"] = sources[row["source_id"]]
    return rows


def annotate(db, cards):
    sources = identities(
        db.execute("""SELECT s.id,s.independence_group,w.url FROM source s LEFT JOIN web_origin w
        ON w.source_id=s.id WHERE s.access!='revoked'""")
    )
    groups = grouped(cards)
    hints = defaultdict(list)
    for key, batch in groups.items():
        pattern = skeleton(key)
        if len(pattern) >= 6:
            hints[pattern].append(batch[0]["id"])
    for key, batch in groups.items():
        first = batch[0]["id"]
        distinct = {sources[r["source_id"]] for c in batch for r in c["evidence"]}
        compare = [v for v in hints.get(skeleton(key), []) if v != first][:3]
        for card in batch:
            card.update(group=first, independent=len(distinct), compare=compare)
    return cards
