"""Resolve public metadata into short-lived track descriptors. Never persist signed URLs."""

import json
import math
import re
import shutil
import subprocess
import urllib.request
from dataclasses import dataclass, field
from urllib.parse import quote, urlsplit

from settings import SETTINGS

from . import vault
from .archive import clip_license, seconds
from .transport import api, clean, link_ok

DOMAINS = {
    "bili": ("bilibili.com", "hdslb.com", "bilivideo.com", "bilivideo.cn"),
    "youtube": ("youtube.com", "googlevideo.com"),
    "archive": ("archive.org",),
}


@dataclass
class Track:
    kind: str
    ext: str
    url: str = field(repr=False)
    size: int = 0
    sha1: str = ""
    lang: str = ""
    auto: bool = False
    height: int = 0
    silent: bool = False
    key: str = ""
    headers: dict = field(default_factory=dict, repr=False)


def permitted(provider, url):
    if not isinstance(url, str) or not link_ok(url):
        return False
    host = urlsplit(url).hostname
    return any(host == x or host.endswith("." + x) for x in DOMAINS.get(provider, ()))


def open_track(provider, t):
    if not permitted(provider, t.url):
        raise ValueError("媒体地址不在该平台允许的域名内")

    class Guard(urllib.request.HTTPRedirectHandler):
        max_redirections = 4

        def redirect_request(self, req, fp, code, msg, headers, newurl):
            if not permitted(provider, newurl):
                raise ValueError("平台返回了未授权的跳转地址")
            return super().redirect_request(req, fp, code, msg, headers, newurl)

    headers = {"Accept-Encoding": "identity", "User-Agent": "LocalLearningDesktop/0.4"}
    for k, v in t.headers.items():
        if k.lower() == "user-agent" and isinstance(v, str):
            headers["User-Agent"] = v
    if provider == "bili":
        headers["Referer"] = "https://www.bilibili.com/"
    req = urllib.request.Request(t.url, headers=headers)
    return urllib.request.build_opener(Guard()).open(req, timeout=25)


def archive_tracks(c):
    obj = api("https://archive.org/metadata/" + c["key"])
    info = obj.get("metadata") or {}
    license = clip_license(info.get("licenseurl"))
    if (
        not license
        or info.get("access-restricted-item")
        or obj.get("is_dark")
        or info.get("identifier") != c["key"]
        or info.get("mediatype") not in ("movies", "audio")
    ):
        raise ValueError("条目缺少支持的开放许可，或来源不允许公开获取。")
    c.update(
        title=clean(info.get("title") or c["key"], 160),
        author=clean(info.get("creator")),
        license=license,
    )
    found = []
    lengths = []
    originals = set()
    for f in obj.get("files", []):
        name = f.get("name", "")
        ext = name.split(".")[-1].lower()
        if (
            not re.fullmatch(r"[\w .()\-]{1,220}\.[a-zA-Z0-9]+", name)
            or f.get("private")
            or not re.fullmatch("[0-9a-f]{40}", str(f.get("sha1", "")))
            or not str(f.get("size", "")).isdigit()
        ):
            continue
        if f.get("source") == "original" and ext in (
            "mp4",
            "mov",
            "avi",
            "webm",
            "mkv",
            "mpeg",
            "mpg",
            "wav",
            "m4a",
            "mp3",
            "flac",
            "ogg",
        ):
            originals.add(name.rsplit(".", 1)[0].casefold())
        kind = (
            "subtitle"
            if ext in ("srt", "vtt")
            else "video"
            if ext == "mp4"
            else "audio"
            if ext in ("m4a", "mp3", "ogg", "flac", "wav")
            else None
        )
        duration = seconds(f.get("length"))
        if not kind or int(f["size"]) <= 0:
            continue
        if kind != "subtitle":
            if not 2 <= duration <= SETTINGS.search.max_clip_seconds:
                continue
            lengths.append(duration)
        if int(f["size"]) > SETTINGS.search.max_clip_bytes or (
            kind == "subtitle" and int(f["size"]) > 8_000_000
        ):
            continue
        found.append(
            Track(
                kind,
                ext,
                "https://archive.org/download/" + c["key"] + "/" + quote(name, safe=""),
                int(f["size"]),
                f["sha1"],
                lang=name.lower(),
                key=f["sha1"],
            )
        )
    duration = max(lengths, default=0)
    if len(originals) > 1 or any(abs(d - duration) > max(3, duration * 0.03) for d in lengths):
        raise ValueError("条目包含多部作品，无法可靠配对字幕和音轨。请指定单集或导入本地文件。")
    return duration, found


def metadata(c):
    exe = shutil.which("yt-dlp")
    if not exe:
        raise ValueError("系统未找到 yt-dlp，可先导入有权使用的本地文件。")
    cmd = [
        exe,
        "--ignore-config",
        "--no-plugin-dirs",
        "--no-remote-components",
        "--no-playlist",
        "--no-cache-dir",
        "--no-update",
        "--skip-download",
        "--ignore-no-formats-error",
        "--socket-timeout",
        "12",
        "--retries",
        "1",
        "--extractor-retries",
        "1",
        "--encoding",
        "utf-8",
        "-J",
        "--",
        c["url"] + ("?p=1" if c["provider"] == "bili" and "?p=" not in c["url"] else ""),
    ]
    try:
        result = subprocess.run(cmd, capture_output=True, timeout=75, creationflags=0x08000000)
        if (
            b"sign in to confirm" in result.stderr.lower()
            or b"sign in to prove" in result.stderr.lower()
        ):
            raise RuntimeError(
                "平台要求浏览器登录验证。公开媒体读取不使用账号授权，请导入有权使用的文件。"
            )
        if result.returncode or not result.stdout.strip() or result.stdout.strip() == b"null":
            if b"412" in result.stderr:
                raise RuntimeError("平台拒绝了此次公开访问（HTTP 412），请稍后重试或导入本地材料。")
            if b"sign in" in result.stderr.lower() or b"login" in result.stderr.lower():
                raise RuntimeError("平台要求登录，未读取浏览器凭据。请导入有权使用的本地材料。")
            raise ValueError("无法读取公开信息")
        info = json.loads(result.stdout)
    except (ValueError, OSError, subprocess.SubprocessError):
        raise ValueError("平台未提供公开信息，请检查网络、链接和 yt-dlp 版本。") from None
    if (
        not isinstance(info, dict)
        or info.get("_type") in ("playlist", "multi_video")
        or info.get("is_live")
        or info.get("availability") not in (None, "public", "unlisted")
    ):
        raise ValueError("只支持可公开读取的单集点播，请检查分集链接或导入本地材料。")
    if c["provider"] == "youtube" and info.get("id") != c["key"]:
        raise ValueError("平台响应与指定视频不一致")
    if c["provider"] == "bili":
        bv, _, part = c["key"].partition("?p=")
        actual = str(info.get("id") or "")
        allowed = {prefix + "_p" + (part or "1") for prefix in (bv, bv[2:])}
        if not part or str(info.get("playlist_index")) == part:
            allowed.update((bv, bv[2:]))
        if actual not in allowed:
            raise ValueError("平台响应与指定分集不一致")
    return info


def public_tracks(c):
    info = metadata(c)
    duration = float(info.get("duration") or 0)
    c.update(
        title=clean(info.get("title") or c["key"], 160),
        author=clean(info.get("uploader") or info.get("channel")),
        license=clean(info.get("license") or "指定链接 · 仅限有权使用的材料"),
    )
    found = []
    for auto, group in enumerate(["subtitles", "automatic_captions"]):
        for lang, formats in (info.get(group) or {}).items():
            if lang == "live_chat" or (auto and not re.match("^(zh|en|ai-zh|ai-en)", lang)):
                continue
            for t in formats:
                ext = t.get("ext")
                url = t.get("url", "")
                if ext in ("json", "json3", "vtt", "srt") and permitted(c["provider"], url):
                    found.append(
                        Track(
                            "subtitle",
                            ext,
                            url,
                            lang=lang.lower(),
                            auto=bool(auto),
                            headers=info.get("http_headers") or {},
                        )
                    )
    for f in info.get("formats") or []:
        url = f.get("url", "")
        ext = f.get("ext")
        if (
            f.get("has_drm")
            or f.get("protocol") != "https"
            or not permitted(c["provider"], url)
            or ext not in ("webm", "mp4", "m4a", "mp3")
            or f.get("fragments")
        ):
            continue
        kind = "audio" if f.get("vcodec") == "none" else "video"
        size = int(f.get("filesize") or 0)
        if kind == "audio" and f.get("acodec") == "none":
            continue
        if not 0 <= size <= SETTINGS.search.max_clip_bytes or int(f.get("height") or 0) > 1080:
            continue
        found.append(
            Track(
                kind,
                ext,
                url,
                size,
                height=int(f.get("height") or 0),
                silent=f.get("acodec") == "none",
                key=str(f.get("format_id", "")),
                headers=f.get("http_headers") or {},
            )
        )
    return duration, found


HANDLERS = {"archive": archive_tracks, "bili": public_tracks, "youtube": public_tracks}


def supported(provider):
    return provider in HANDLERS and provider in DOMAINS and vault.active(provider)


def inspect(c):
    if not supported(c["provider"]):
        raise ValueError("当前未启用该平台的指定链接处理")
    duration, tracks = HANDLERS[c["provider"]](c)
    if not math.isfinite(duration) or duration <= 0:
        raise ValueError("平台未提供有效时长。请检查链接或导入有权使用的本地材料。")
    if duration > SETTINGS.search.max_clip_seconds:
        raise ValueError("媒体时长超过本次联网学习上限。")

    def rank(t):
        if t.kind == "subtitle":
            lang = 0 if re.search(r"zh|chi|zho", t.lang) else 1 if "en" in t.lang else 2
            return (lang, t.auto, t.ext not in ("json3", "json", "srt"))
        if t.kind == "audio":
            return (t.ext not in ("m4a", "mp3"), t.size or SETTINGS.search.max_clip_bytes)
        return (t.silent, t.ext != "mp4", abs(t.height - 720), t.size or SETTINGS.search.max_clip_bytes)

    return round(duration * 1000), {
        k: sorted([t for t in tracks if t.kind == k], key=rank) for k in ("subtitle", "audio", "video")
    }
