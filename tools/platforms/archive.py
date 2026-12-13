import hashlib
import json
import os
import re
import shutil
import subprocess
from urllib.parse import quote

from settings import SETTINGS

from .base import MediaAccess, Platform
from .transport import CAP, api, clean, fetch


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
            or not 2 <= seconds(f.get("length")) <= SETTINGS.search.max_clip_seconds
            or not re.fullmatch("[0-9a-f]{40}", f.get("sha1", ""))
        ):
            continue
        options.append(
            dict(name=name, size=int(f["size"]), duration=seconds(f["length"]), sha1=f["sha1"])
        )
    return min(options, key=lambda a: a["size"]) if options else None


def materialize(c, folder):
    f = c["file"]
    if (
        not ident(c["key"])
        or not clip_license(c["license"])
        or not re.fullmatch(r"[\w .()\-]{1,220}\.mp4", f["name"], re.I)
        or not re.fullmatch("[0-9a-f]{40}", f["sha1"])
        or not 0 < f["size"] <= CAP
    ):
        raise ValueError("素材记录无效")
    folder.mkdir(exist_ok=True, parents=True)
    dst = folder / (f["sha1"] + ".mp4")
    if dst.is_file():
        if dst.stat().st_size != f["size"] or hashlib.sha1(dst.read_bytes()).hexdigest() != f["sha1"]:
            raise ValueError("本地缓存校验失败")
        return dst
    if shutil.disk_usage(folder).free < SETTINGS.search.disk_reserve_gib * 1024**3:
        raise ValueError("磁盘保留空间不足")
    url = "https://archive.org/download/" + c["key"] + "/" + quote(f["name"], safe="")
    buf = fetch(url, f["size"], 150)
    if len(buf) != f["size"] or hashlib.sha1(buf).hexdigest() != f["sha1"] or buf[4:8] != b"ftyp":
        raise ValueError("视频长度、容器或校验值不符")
    t = dst.with_suffix("." + str(os.getpid()) + ".part")
    try:
        t.write_bytes(buf)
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
                "format=duration:stream=codec_type,width,height,avg_frame_rate,codec_name",
                "-of",
                "json",
                str(t),
            ],
            capture_output=True,
            check=True,
            timeout=15,
        )
        info = json.loads(result.stdout)
        if not 2 <= float(info["format"]["duration"]) <= SETTINGS.search.max_clip_seconds:
            raise ValueError("时长超限")
        streams = [s for s in info["streams"] if s["codec_type"] == "video"]
        if (
            len(streams) != 1
            or streams[0].get("codec_name") not in ("h264", "hevc", "mpeg4")
            or not 0 < streams[0]["width"] * streams[0]["height"] <= 2100000
        ):
            raise ValueError("视频规格超限")
        t.replace(dst)
    finally:
        t.unlink(missing_ok=True)
    return dst


def cached(c, folder):
    f = c["file"]
    if (
        not clip_license(c["license"])
        or not re.fullmatch("[0-9a-f]{40}", f["sha1"])
        or not 0 < f["size"] <= CAP
    ):
        raise ValueError("素材记录无效")
    dst = folder / (f["sha1"] + ".mp4")
    if not dst.is_file():
        return None
    if dst.stat().st_size != f["size"] or hashlib.sha1(dst.read_bytes()).hexdigest() != f["sha1"]:
        raise ValueError("本地缓存校验失败")
    return dst


PROVIDER = Platform(
    "archive", "Internet Archive", search=archive, media=MediaAccess(pick_file, materialize, cached)
)
