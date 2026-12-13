import hashlib
import json
import re
import subprocess
from urllib.parse import quote

from settings import SETTINGS

from .base import MediaAccess, Platform
from .download import transfer
from .transport import CAP, api, clean


def clip_license(s):
    if not isinstance(s, str):
        return ""
    if re.fullmatch(
        r"https?://creativecommons\.org/(?:publicdomain/(?:zero|mark)/1\.0|licenses/by/(?:2\.0|2\.5|3\.0|4\.0))/?",
        s,
    ):
        return s.replace("http://", "https://")
    return ""


def ident(s):
    return bool(re.fullmatch("[A-Za-z0-9][A-Za-z0-9_.-]{0,150}", str(s or "")))


def archive(q):
    words = [
        w
        for w in re.findall(r"[\w]+", q)
        if w.casefold() not in ("and", "of", "for", "in", "the", "how", "a", "to", "with", "video")
    ][:5]
    if not words:
        return []
    expr = (
        "title:("
        + " AND ".join('"' + x + '"' for x in words)
        + ") AND mediatype:movies AND licenseurl:*"
    )
    params = {
        "q": expr,
        "fl[]": ["title", "licenseurl", "creator", "identifier", "description", "item_size"],
        "rows": 22,
        "output": "json",
    }
    docs = api("https://archive.org/advancedsearch.php", params)["response"]["docs"]
    out = []
    for row in docs:
        iid = row.get("identifier")
        if not ident(iid):
            continue
        out.append(
            dict(
                provider="archive",
                key=iid,
                title=clean(row.get("title")),
                url="https://archive.org/details/" + iid,
                author=clean(row.get("creator")),
                license=clip_license(row.get("licenseurl")),
                size=int(row.get("item_size") or 0),
            )
        )
    return out


def seconds(v):
    try:
        parts = str(v).split(":")
        return sum(float(p) * (60**i) for i, p in enumerate(reversed(parts)))
    except (TypeError, ValueError):
        return 0


def allowed_duration(c, value):
    return 2 <= value <= SETTINGS.search.max_clip_seconds and (
        not c.get("long_only") or value > SETTINGS.chapters.seconds
    )


def pick_file(c):
    if (
        c["provider"] != "archive"
        or c["key"].startswith("youtube-")
        or not ident(c["key"])
        or not clip_license(c["license"])
    ):
        return None
    obj = api("https://archive.org/metadata/" + c["key"])
    md = obj.get("metadata") or {}
    if (
        md.get("identifier") != c["key"]
        or md.get("mediatype") != "movies"
        or md.get("access-restricted-item")
        or clip_license(md.get("licenseurl")) != c["license"]
        or obj.get("is_dark")
    ):
        return None
    options = []
    for f in obj.get("files", []):
        name = f.get("name", "")
        if (
            not re.fullmatch(r"[\w .()\-]{1,220}\.mp4", name, re.I)
            or f.get("private")
            or not str(f.get("size", "")).isdigit()
            or not 1000 < int(f["size"]) <= CAP
            or not allowed_duration(c, seconds(f.get("length")))
            or not re.fullmatch("[0-9a-f]{40}", f.get("sha1", ""))
        ):
            continue
        options.append(
            dict(name=name, size=int(f["size"]), duration=seconds(f["length"]), sha1=f["sha1"])
        )
    return min(options, key=lambda a: a["size"]) if options else None


def validate(c):
    f = c["file"]
    if (
        c["provider"] != "archive"
        or c["key"].startswith("youtube-")
        or not ident(c["key"])
        or not clip_license(c["license"])
        or not re.fullmatch(r"[\w .()\-]{1,220}\.mp4", f["name"], re.I)
        or not re.fullmatch("[0-9a-f]{40}", f["sha1"])
        or not 0 < f["size"] <= CAP
        or not allowed_duration(c, f["duration"])
    ):
        raise ValueError("素材记录无效")


def probe(path, c):
    with path.open("rb") as stream:
        if stream.read(8)[4:] != b"ftyp":
            raise ValueError("视频容器不符")
    result = subprocess.run(
        [
            "ffprobe",
            "-v",
            "error",
            "-protocol_whitelist",
            "file",
            "-format_whitelist",
            "mov",
            "-show_entries",
            "format=duration:stream=duration,codec_type,width,height,codec_name",
            "-of",
            "json",
            str(path),
        ],
        capture_output=True,
        check=True,
        timeout=30,
    )
    info = json.loads(result.stdout)
    streams = [s for s in info["streams"] if s["codec_type"] == "video"]
    if (
        len(streams) != 1
        or streams[0].get("codec_name") not in ("h264", "hevc", "mpeg4")
        or not 0 < streams[0]["width"] * streams[0]["height"] <= 2100000
    ):
        raise ValueError("视频规格超限")
    if not allowed_duration(c, float(info["format"]["duration"])) or any(
        float(s["duration"]) > SETTINGS.search.max_clip_seconds
        for s in info["streams"]
        if s.get("duration") not in ("N/A", None)
    ):
        raise ValueError("视频实际时长不符合本次任务范围")


def materialize(c, folder, listener=None):
    validate(c)
    f = c["file"]
    folder.mkdir(exist_ok=True, parents=True)
    dst = folder / (f["sha1"] + ".mp4")
    if dst.exists():
        return cached(c, folder)
    url = "https://archive.org/download/" + c["key"] + "/" + quote(f["name"], safe="")
    part = dst.with_suffix(".part")
    transfer(url, part, f["size"], f["sha1"], listener)
    try:
        probe(part, c)
        part.replace(dst)
    finally:
        part.unlink(missing_ok=True)
    return dst


def cached(c, folder):
    validate(c)
    f = c["file"]
    dst = folder / (f["sha1"] + ".mp4")
    if not dst.is_file():
        return None
    with dst.open("rb") as stream:
        if (
            dst.stat().st_size != f["size"]
            or hashlib.file_digest(stream, "sha1").hexdigest() != f["sha1"]
        ):
            raise ValueError("本地缓存校验失败")
    probe(dst, c)
    return dst


def parse(u):
    if u.hostname not in ("archive.org", "www.archive.org"):
        return None
    parts = u.path.strip("/").split("/")
    if (
        len(parts) == 2
        and parts[0] == "details"
        and ident(parts[1])
        and not parts[1].startswith("youtube-")
    ):
        return parts[1], "https://archive.org/details/" + parts[1]


PROVIDER = Platform(
    "archive",
    "Internet Archive",
    search=archive,
    parse=parse,
    media=MediaAccess(pick_file, materialize, cached, progressive=materialize),
)
