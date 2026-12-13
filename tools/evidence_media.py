"""Small offline playback samples for cited segments of verified managed downloads."""

import re
import subprocess
import tempfile
import time
from pathlib import Path

from library import fingerprint
from settings import SETTINGS
from storage import write


def fragment(root, name):
    if not re.fullmatch(r"\d+-\d+\.(mp4|m4a)", name):
        raise ValueError("证据编号无效")
    path = root / "evidence" / name
    if path.absolute() != path.resolve() or path.is_symlink():
        raise ValueError("无效证据路径")
    return path


def available(db, sid, root):
    rows = db.execute(
        """SELECT c.* FROM retained_clip c JOIN active_segment a ON a.id=c.segment_id
        WHERE a.source_id=?""",
        (sid,),
    ).fetchall()
    for r in rows:
        if r["mime"] == "video/mp4" and not r["poster"]:
            return False
        path = fragment(root, r["name"])
        if not path.is_file() or path.stat().st_size != r["size"] or fingerprint(path) != r["digest"]:
            return False
    return bool(rows)


def sample(path, root, sid, row, video):
    ext = "mp4" if video else "m4a"
    output = fragment(root, f"{sid}-{row['id']}.{ext}")
    output.parent.mkdir(exist_ok=True)
    if output.exists():
        raise ValueError("片段位置已被占用或内容变化，保留原文件")
    a = row["start_ms"] / 1000
    b = row["end_ms"] / 1000
    start = max(0, (a + b) / 2 - 3)
    with tempfile.TemporaryDirectory(dir=root) as tmp:
        dest = Path(tmp) / output.name
        cmd = [
            "ffmpeg",
            "-nostdin",
            "-v",
            "error",
            "-protocol_whitelist",
            "file",
            "-ss",
            f"{start:.3f}",
            "-i",
            str(path),
            "-t",
            "6",
        ]
        if video:
            cmd += [
                "-map",
                "0:v:0",
                "-map",
                "0:a:0?",
                "-vf",
                "scale=w='min(640,iw)':h=-2:force_divisible_by=2:force_original_aspect_ratio=decrease",
                "-c:v",
                "libx264",
                "-threads",
                "2",
                "-preset",
                "veryfast",
                "-pix_fmt",
                "yuv420p",
                "-crf",
                "25",
            ]
        else:
            cmd += ["-vn", "-map", "0:a:0"]
        cmd += [
            "-c:a",
            "aac",
            "-b:a",
            "64k",
            "-movflags",
            "+faststart",
            "-map_metadata",
            "-1",
            str(dest),
        ]
        subprocess.run(cmd, check=True, timeout=70, stderr=subprocess.PIPE)
        if dest.stat().st_size < 256:
            raise ValueError("证据片段为空")
        poster = None
        if video:
            # Keep the cited frame in SQLite even when the full media expires.
            poster = subprocess.check_output(
                [
                    "ffmpeg",
                    "-nostdin",
                    "-v",
                    "error",
                    "-protocol_whitelist",
                    "file",
                    "-ss",
                    f"{max(0, (a + b) / 2 - 0.05):.3f}",
                    "-i",
                    str(path),
                    "-map",
                    "0:v:0",
                    "-frames:v",
                    "1",
                    "-vf",
                    "scale=w='min(960,iw)':h=-2",
                    "-q:v",
                    "3",
                    "-f",
                    "image2pipe",
                    "-c:v",
                    "mjpeg",
                    "pipe:1",
                ],
                timeout=45,
                stderr=subprocess.PIPE,
            )
            if not poster.startswith(b"\xff\xd8") or len(poster) > 4_000_000:
                raise ValueError("关键帧无法提取，完整媒体已保留")
        dest.rename(output)
    return output, poster


def preserve(db, st, demo):
    import media_cache

    if not st.get("summary"):
        return
    notes = st["summary"]
    ids = set(i for n in notes["notes"] for i in n["ids"])
    priority = set(i for n in notes.get("overview", []) for i in n["ids"])
    limit = SETTINGS.cache.proofs_per_source
    for sid in st["sources"] or st.get("local_ids") or []:
        asset = db.execute(
            "SELECT * FROM managed_file WHERE source_id=? AND state!='released'", (sid,)
        ).fetchone()
        if not asset:
            continue
        root = media_cache.folder(demo)
        path = root / asset["name"]
        if not media_cache.safe_file(path) or fingerprint(path) != asset["digest"]:
            raise ValueError("缓存文件已变化，未提取片段")
        rows = [
            r
            for r in db.execute(
                "SELECT * FROM active_segment WHERE source_id=? AND start_ms IS NOT NULL ORDER BY start_ms",
                (sid,),
            )
            if r["id"] in ids and r["canonical_uri"] == path.as_uri()
        ]
        if not rows:
            continue
        chosen = [r for r in rows if r["id"] in priority]
        remaining = [r for r in rows if r["id"] not in priority]

        def spread(items, n):
            if not n or not items:
                return []
            if len(items) <= n:
                return items
            return [items[round(i * (len(items) - 1) / max(n - 1, 1))] for i in range(n)]

        selected = spread(chosen, limit) + spread(remaining, max(0, limit - len(chosen)))
        for r in selected:
            old = db.execute("SELECT * FROM retained_clip WHERE segment_id=?", (r["id"],)).fetchone()
            if (
                old
                and fragment(root, old["name"]).is_file()
                and fingerprint(fragment(root, old["name"])) == old["digest"]
            ):
                continue
            video = asset["kind"] == "video"
            out, poster = sample(path, root, sid, r, video)
            with write(db):
                db.execute(
                    "INSERT OR REPLACE INTO retained_clip VALUES(?,?,?,?,?,?)",
                    (
                        r["id"],
                        out.name,
                        "video/mp4" if video else "audio/mp4",
                        fingerprint(out),
                        out.stat().st_size,
                        poster,
                    ),
                )
        if available(db, sid, root):
            with write(db):
                db.execute(
                    "UPDATE managed_file SET state='ready',touched=? WHERE source_id=?",
                    (int(time.time()), sid),
                )
