"""Local text and timed evidence library. Embeddings are optional."""

import hashlib
import json
import re
import sqlite3
import unicodedata
from pathlib import Path

from model_keys import KEYS
from settings import HOME, SETTINGS
from settings import ROOT as ROOT
from storage import migrate, write


def get_rows(db, ids):
    # Keep caller order, including repeated references, with a single SQLite statement.
    from related import evidence_rows

    return evidence_rows(
        db.execute(
            """SELECT a.*,s.title,s.policy_note,(SELECT url FROM web_origin WHERE source_id=a.source_id) AS origin_key FROM json_each(?) AS j
        JOIN active_segment a ON a.id=j.value JOIN source s ON s.id=a.source_id
        ORDER BY j.key""",
            (json.dumps(list(ids)),),
        )
    )


def snapshot(rows):
    return hashlib.sha256(
        json.dumps([(r["id"], r["body"], r["extractor"]) for r in rows], ensure_ascii=False).encode()
    ).hexdigest()


def pieces(t):
    for w in re.findall(r"[\u3400-\u9fff]+|[a-z0-9]+", unicodedata.normalize("NFKC", t).lower()):
        if len(w) > 1 and ord(w[0]) >= 0x3400:
            yield from (w[i : i + 2] for i in range(len(w) - 1))
        else:
            yield w


def terms(s):
    return " ".join(pieces(s))


def keyword(s):
    return " OR ".join('"' + k + '"' for k in list(dict.fromkeys(pieces(s)))[:64]) or '"_"'


def connect(path=None):
    db = sqlite3.connect(path or HOME / "data/library.db", timeout=15)
    try:
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("PRAGMA journal_mode=WAL")
        migrate(db)
        return db
    except BaseException:
        db.close()
        raise


def fresh(db, st):
    return bool(st.get("summary") and st.get("fingerprint") == snapshot(get_rows(db, st["matches"])))


def fingerprint(path):
    with Path(path).open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def split_text(s):
    s = s.strip()
    for start in range(0, len(s), 320):
        chunk = s[start : start + 360].strip()
        if chunk:
            yield chunk
        if start + 360 >= len(s):
            break


def passages(path):
    if path.suffix.lower() == ".pdf":
        import pypdf

        doc = pypdf.PdfReader(path)
        for i, page in enumerate(doc.pages):
            for j, c in enumerate(split_text(page.extract_text() or "")):
                yield ("passage", f"第{i + 1}页 · {j + 1}", None, None, c, "pypdf")
    elif path.suffix.lower() == ".docx":
        import docx

        for i, para in enumerate(docx.Document(path).paragraphs):
            for j, c in enumerate(split_text(para.text)):
                yield ("passage", f"段落{i + 1} · {j + 1}", None, None, c, "docx")
    elif path.suffix.lower() in (".md", ".txt", ".srt", ".vtt"):
        s = path.read_text(encoding="utf-8-sig")
        for i, c in enumerate(split_text(s)):
            yield ("passage", f"文本块{i + 1}", None, None, c, "utf8")
    else:
        raise ValueError("不支持的文件类型")


def reusable_audio(db, p, digest):
    # Capture the full ordered set (including human edits), or reuse none of it.
    rows = db.execute(
        """SELECT a.kind,a.locator,a.start_ms,a.end_ms,a.body,a.extractor,a.id
 FROM active_segment a JOIN source s ON s.id=a.source_id
 WHERE a.canonical_uri=? AND s.independence_group=? AND a.kind='speech'
 AND (s.revision LIKE '%:pilot-v3-%' OR s.revision LIKE '%:pilot-v4-%' OR s.revision LIKE '%:pilot-v5-%')
 ORDER BY a.start_ms,a.id""",
        (p.resolve().as_uri(), digest),
    ).fetchall()
    if not rows:
        return []
    model = KEYS.audio
    for r in rows:
        origin = r["extractor"]
        if origin == "reviewed":
            old = db.execute(
                "SELECT previous_extractor FROM correction WHERE segment_id=? ORDER BY id LIMIT 1",
                (r["id"],),
            ).fetchone()
            origin = old[0] if old else None
        if origin != model:
            return []
    return rows


def store(db, path, content, digest, config, access="text", cached_audio=()):
    key = digest + ":" + config
    uri = path.resolve().as_uri()
    old = db.execute(
        "SELECT id,access,superseded FROM source WHERE canonical_uri=? AND revision=?", (uri, key)
    ).fetchone()
    if old and old["access"] != "revoked":
        return old["id"], 0
    items = list(content)
    if not items:
        raise ValueError("没有可索引的信息，未写入。")
    with write(db):
        if cached_audio and [tuple(r) for r in cached_audio] != [
            tuple(r) for r in reusable_audio(db, path, digest)
        ]:
            raise ValueError("转写已在导入过程中发生变化，请重新导入。")
        if old and not old["superseded"]:
            raise ValueError("该版本已撤销，不能自动恢复。")
        db.execute(
            "UPDATE source SET access='revoked',superseded=1 WHERE canonical_uri=? AND access IN ('text','media')",
            (uri,),
        )
        if old:
            db.execute("UPDATE source SET access=?,superseded=0 WHERE id=?", (access, old["id"]))
            return old["id"], 0
        sid = db.execute(
            "INSERT INTO source(canonical_uri,revision,title,independence_group,access,policy_note) VALUES(?,?,?,?,?,?)",
            (uri, key, path.name, digest, access, "local-only"),
        ).lastrowid
        audio = iter(cached_audio)
        for i, seg in enumerate(items):
            kind, loc, start, end, body, model = seg
            new_id = db.execute(
                "INSERT INTO segment(source_id,kind,locator,start_ms,end_ms,body,terms,extractor,fingerprint) VALUES(?,?,?,?,?,?,?,?,?)",
                (sid, kind, loc, start, end, body, terms(body), model, str(i)),
            ).lastrowid
            if cached_audio and kind == "speech":
                original = next(audio)
                if model == "reviewed":
                    db.execute(
                        """INSERT INTO correction(segment_id,previous_body,previous_extractor,reason,created_at)
      SELECT ?,previous_body,previous_extractor,reason,created_at FROM correction WHERE segment_id=? ORDER BY id""",
                        (new_id, original["id"]),
                    )
    return sid, len(items)


def imported(db, p, digest, config):
    return db.execute(
        "SELECT id FROM source WHERE canonical_uri=? AND revision=? AND access!='revoked'",
        (p.resolve().as_uri(), digest + ":" + config),
    ).fetchone()


REV = KEYS.embedding


def vectorize(db, m):
    todo = db.execute(
        "SELECT a.id,a.body FROM active_segment a WHERE NOT EXISTS (SELECT 1 FROM embedding e WHERE e.segment_id=a.id AND e.model_rev=?)",
        (REV,),
    ).fetchall()
    inserted = 0
    for i in range(0, len(todo), 4):
        batch = todo[i : i + 4]
        vectors = m.embed([r["body"][:360] for r in batch])
        with write(db):
            for r, v in zip(batch, vectors, strict=True):
                if len(v) != SETTINGS.models.embedding_dims:
                    raise ValueError("向量维度不匹配")
                inserted += db.execute(
                    """INSERT OR IGNORE INTO embedding(segment_id,model_rev,dims,vector_f32)
       SELECT id,?,?,? FROM active_segment WHERE id=? AND body=?""",
                    (REV, len(v), v.astype("<f4").tobytes(), r["id"], r["body"]),
                ).rowcount
    return inserted


def rank_candidates(f, d):
    rr = {k: sum(1 / (61 + lst.index(k)) for lst in (f, d) if k in lst) for k in set(d + f)}
    return sorted(rr, key=lambda i: (bool(d) and i != d[0], -rr[i], i))


def search(db, query, m=None, limit=6):
    f = [
        r[0]
        for r in db.execute(
            "SELECT a.id FROM passage_fts JOIN active_segment a ON a.id=passage_fts.rowid WHERE passage_fts MATCH ? ORDER BY bm25(passage_fts) LIMIT 30",
            (keyword(query),),
        )
    ]
    d = []
    if m is not None:
        import numpy as np

        q = m.embed([query[:360]], True)[0]
        cursor = db.execute(
            "SELECT e.segment_id,e.vector_f32 FROM embedding e JOIN active_segment a ON e.segment_id=a.id WHERE e.model_rev=? AND e.dims=?",
            (REV, SETTINGS.models.embedding_dims),
        )
        best = []
        while batch := cursor.fetchmany(2048):
            scores = (
                np.frombuffer(b"".join(v[1] for v in batch), dtype="<f4").reshape(
                    -1, SETTINGS.models.embedding_dims
                )
                @ q
            )
            best = sorted(best + [(float(s), r[0]) for r, s in zip(batch, scores)], reverse=True)[:30]
        d = [i for score, i in best]
    res = []
    seen = {}
    for k in rank_candidates(f, d):
        r = db.execute(
            "SELECT s.title,a.canonical_uri,a.locator,a.kind,a.body,a.start_ms,a.end_ms,a.source_id,a.id,a.extractor FROM active_segment a JOIN source s ON s.id=a.source_id WHERE a.id=?",
            (k,),
        ).fetchone()
        if not r or seen.get(r["source_id"], 0) >= 2:
            continue
        seen[r["source_id"]] = seen.get(r["source_id"], 0) + 1
        res.append(dict(r))
        if len(res) >= limit:
            break
    return res


def correct(db, segment_id, body, reason):
    if not body.strip() or not reason.strip():
        raise ValueError("需要修正内容和依据")
    with db:
        db.execute("BEGIN IMMEDIATE")
        prior = db.execute("SELECT * FROM active_segment WHERE id=?", (segment_id,)).fetchone()
        if prior is None:
            raise ValueError("编号不存在或已失效")
        if prior["body"] == body.strip():
            return
        db.execute(
            "INSERT INTO correction(segment_id,previous_body,previous_extractor,reason) VALUES(?,?,?,?)",
            (segment_id, prior["body"], prior["extractor"], reason.strip()),
        )
        db.execute(
            "UPDATE segment SET body=?,terms=?,extractor='reviewed' WHERE id=?",
            (body.strip(), terms(body), segment_id),
        )
        db.execute("DELETE FROM embedding WHERE segment_id=?", (segment_id,))
        db.execute(
            "UPDATE claim SET state='draft' WHERE state='reviewed' AND id IN (SELECT claim_id FROM evidence WHERE segment_id=?)",
            (segment_id,),
        )
