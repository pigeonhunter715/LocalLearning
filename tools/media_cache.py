"""Manage only registered downloads. Keep knowledge, user originals and protected media intact."""

import re
import time

from library import fingerprint
from settings import HOME, SETTINGS
from storage import write

NAME = re.compile(r"(?:[0-9a-f]{40}|[0-9a-f]{64})\.(?:mp4|webm|weba|m4a|mp3|flac|ogg|wav)")
POLICIES = {"normal": "普通", "valuable": "高价值", "keep": "收藏"}


def folder(demo, home=None):
    parent = (home or HOME) / "data" / ("demo-media" if demo else "online-media")
    root = parent / "managed"
    if root.resolve() != root.absolute() or root.is_symlink() or parent.is_symlink():
        raise ValueError("缓存目录不能指向其他位置")
    root.mkdir(parents=True, exist_ok=True)
    return root


def safe_file(path):
    return bool(
        NAME.fullmatch(path.name)
        and path.is_file()
        and not path.is_symlink()
        and path.absolute() == path.resolve()
        and path.stat().st_nlink == 1
    )


def register(db, path, kind, url):
    if not safe_file(path):
        raise ValueError("缓存文件不可登记")
    checksum = fingerprint(path)
    with write(db):
        db.execute(
            """INSERT INTO managed_file(name,url,kind,size,digest,touched,state)
            VALUES(?,?,?,?,?,?,'pending') ON CONFLICT(name) DO UPDATE SET state='pending',
            digest=excluded.digest,touched=excluded.touched,size=excluded.size,url=excluded.url""",
            (path.name, url, kind, path.stat().st_size, checksum, int(time.time())),
        )


def reuse(db, path):
    if not path.exists():
        return False
    row = db.execute("SELECT digest FROM managed_file WHERE name=?", (path.name,)).fetchone()
    if not row or not safe_file(path) or fingerprint(path) != row[0]:
        raise ValueError("发现未登记或已变化的文件，未覆盖。")
    with write(db):
        db.execute(
            "UPDATE managed_file SET touched=?,state='pending' WHERE name=?",
            (int(time.time()), path.name),
        )
    return True


def bind(db, path, sid):
    with write(db):
        db.execute("UPDATE managed_file SET source_id=? WHERE name=?", (sid, path.name))


def policy(db, sid, value):
    if value not in POLICIES:
        raise ValueError("不支持的保留方式")
    with write(db):
        if not db.execute(
            "UPDATE managed_file SET policy=?,touched=? WHERE source_id=? AND state!='released'",
            (value, int(time.time()), sid),
        ).rowcount:
            raise ValueError("此缓存不存在或已经释放")


def inventory(db):
    config = SETTINGS.cache
    now = int(time.time())
    rows = []
    total = 0
    assets = db.execute("""SELECT f.*,s.title FROM managed_file f LEFT JOIN source s ON s.id=f.source_id
                     WHERE f.state!='released' ORDER BY f.touched""")
    for row in assets:
        total += row["size"]
        duration = config.valuable_days if row["policy"] == "valuable" else config.normal_days
        expires = (
            None
            if row["policy"] == "keep" or row["state"] != "ready"
            else row["touched"] + duration * 86400
        )
        rows.append(
            dict(
                sid=row["source_id"],
                title=row["title"] or "导入未完成",
                size=row["size"],
                policy=row["policy"],
                state=row["state"],
                expires=expires,
                reason="到期" if expires and expires <= now else "",
            )
        )
    limit = config.max_gib * 1024**3
    remaining = total - sum(r["size"] for r in rows if r["reason"])
    for row in sorted(rows, key=lambda r: r["policy"] == "valuable"):
        if remaining <= limit:
            break
        if row["expires"] and not row["reason"]:
            row["reason"] = "超过容量"
            remaining -= row["size"]
    proofs = db.execute(
        "SELECT COALESCE(sum(size+coalesce(length(poster),0)),0) FROM retained_clip"
    ).fetchone()[0]
    return dict(
        files=rows,
        total=total,
        limit=limit,
        proofs=proofs,
        normal=config.normal_days,
        valuable=config.valuable_days,
        proposed=total - remaining,
    )


def sweep(db, demo, home=None):
    """Recheck ownership and content at deletion time. Never enumerate or remove arbitrary files."""
    import evidence_media

    count = 0
    for item in inventory(db)["files"]:
        sid = item["sid"]
        if not item["reason"] or not sid:
            continue
        row = db.execute(
            """SELECT f.*,s.canonical_uri,s.independence_group FROM managed_file f JOIN source s ON f.source_id=s.id
            WHERE f.source_id=? AND f.state='ready' AND f.policy!='keep' AND s.access='media'""",
            (sid,),
        ).fetchone()
        if not row or not NAME.fullmatch(row["name"]):
            continue
        path = folder(demo, home) / row["name"]
        if not path.is_file() or path.as_uri() != row["canonical_uri"] or not safe_file(path):
            continue
        before = path.stat()
        if (
            before.st_size != row["size"]
            or row["digest"] != row["independence_group"]
            or fingerprint(path) != row["digest"]
            or not evidence_media.available(db, sid, path.parent)
        ):
            continue
        with write(db):
            fresh = db.execute(
                "SELECT touched,policy,state FROM managed_file WHERE name=?", (row["name"],)
            ).fetchone()
            if not fresh or tuple(fresh) != (row["touched"], row["policy"], "ready"):
                continue
            if not any(r["sid"] == sid and r["reason"] for r in inventory(db)["files"]):
                continue
            if not safe_file(path) or path.stat().st_mtime_ns != before.st_mtime_ns:
                continue
            path.unlink()
            db.execute("UPDATE managed_file SET state='released' WHERE name=?", (row["name"],))
            count += 1
    return count
