"""A user-selected link is never substituted with a search result."""

import hashlib
import json
import re
import subprocess
import tempfile
import time
from http.client import HTTPException
from pathlib import Path
from types import SimpleNamespace

import captions
from discovery import platform_link, tokens
from ingestion import ingest
from library import terms
from platforms import tracks
from platforms.download import BLOCK, reserve
from platforms.transport import CAP
from settings import SETTINGS
from storage import write

MODES = {
    "auto": "自动选择",
    "subtitle": "仅字幕",
    "audio": "仅音频",
    "video": "视频与画面",
    "inspect": "只做预判",
}
LABEL = {"subtitle": "字幕", "audio": "音频", "video": "视频"}


def parse_link(url):
    if not isinstance(url, str) or not re.fullmatch(r"https://[^\s]{1,2000}", url.strip()):
        raise ValueError("请填写一条完整的 HTTPS 视频链接")
    c = platform_link(url.strip())
    if not tracks.supported(c["provider"]):
        raise ValueError("此平台只支持保存候选")
    return c


def assess(c, goal, duration, options, mode):
    visual = bool(
        re.search(
            "画面|运镜|摄影|剪辑|光影|分镜|构图|动作|绘画|演示|录屏|visual|cinematography|motion",
            goal,
            re.I,
        )
    )
    order = ["video", "subtitle", "audio"] if visual else ["subtitle", "audio", "video"]
    if mode not in ("auto", "inspect"):
        order = [mode]
    choices = [k for k in order if options[k]]
    words = tokens(goal)
    overlap = round(100 * len(words & tokens(c["title"])) / max(1, len(words)))
    reason = (
        ("目标涉及画面，优先视频" if visual else "优先使用字幕，其次独立音轨")
        if mode in ("auto", "inspect")
        else "按指定方式处理"
    )
    if not choices:
        reason = "当前没有符合要求的轨道，可尝试其他方式或导入本地文件"
    size = options[choices[0]][0].size if choices else 0
    if choices and choices[0] == "video" and options["video"][0].silent and options["audio"]:
        extra = options["audio"][0].size
        size = size + extra if extra and size else 0
    return dict(
        title=c["title"],
        visual=visual,
        duration=duration,
        overlap=overlap,
        tracks=[LABEL[k] for k, v in options.items() if v],
        mode=MODES[mode],
        reason=reason,
        choice=LABEL[choices[0]] if choices else "",
        size=size,
    ), choices


def describe(x):
    tracks = "、".join(x["tracks"]) or "无"
    size = f"{x['size'] / 1e6:.2f} MB" if x["size"] else "大小未知"
    return (
        x.get("advice", "")
        + " · "
        + f"{x['title']} · {x['duration'] / 60000:.1f} 分钟 · 标题与目标词重合度 {x['overlap']}% · 可选 {tracks} · {x['reason']} · {x['choice']} {size}"
    )


def stream(c, t, output, limit, listener=None):
    if t.size and t.size > limit:
        raise ValueError("轨道超过剩余大小预算")
    count = 0
    deadline = time.monotonic() + SETTINGS.search.download_timeout
    sha = hashlib.sha1()
    try:
        with tracks.open_track(c["provider"], t) as response:
            if (
                response.status != 200
                or response.headers.get("Content-Encoding", "identity") != "identity"
            ):
                raise ValueError("平台响应不可用")
            size = int(response.headers.get("Content-Length", 0))
            if size > limit or size < 0 or (size and t.size and size != t.size):
                raise ValueError("轨道大小超限或与平台记录不一致")
            tick = 0
            with output.open("xb") as target:
                while chunk := response.read(min(BLOCK, limit - count + 1)):
                    count += len(chunk)
                    if count > limit or time.monotonic() > deadline:
                        raise ValueError("媒体大小或时间超过预算")
                    if tick <= time.monotonic():
                        reserve(output.parent, max(0, (size or t.size) - count) + len(chunk))
                        tick = time.monotonic() + 3
                        print(f"正在获取{LABEL[t.kind]} · {count / 1e6:.2f} MB", flush=True)
                    target.write(chunk)
                    sha.update(chunk)
                    if listener:
                        listener(chunk)
    except (OSError, HTTPException, UnicodeError):
        raise ValueError("平台轨道获取失败，请稍后重试或导入本地文件。") from None
    if (
        not count
        or (size and count != size)
        or (t.size and count != t.size)
        or (t.sha1 and sha.hexdigest() != t.sha1)
    ):
        raise ValueError("轨道长度或校验值不符")
    return count


def subtitle_source(db, c, rows, duration):
    revision = (
        "caption-v1-"
        + hashlib.sha256(json.dumps([duration, rows], ensure_ascii=False).encode()).hexdigest()
    )
    with write(db):
        prior = db.execute(
            "SELECT id,access FROM source WHERE canonical_uri=? AND revision=?", (c["url"], revision)
        ).fetchone()
        if prior:
            if prior["access"] == "revoked":
                raise ValueError("此字幕已被撤销")
            return prior["id"]
        db.execute(
            """UPDATE source SET access='revoked',superseded=1 WHERE canonical_uri=?
            AND revision LIKE 'caption-v1-%' AND access='text'""",
            (c["url"],),
        )
        sid = db.execute(
            """INSERT INTO source(canonical_uri,revision,title,independence_group,access,policy_note)
            VALUES(?,?,?,?,'text',?)""",
            (c["url"], revision, c["title"], c["url"], c["license"]),
        ).lastrowid
        db.executemany(
            """INSERT INTO segment(source_id,kind,locator,start_ms,end_ms,body,terms,extractor,fingerprint)
            VALUES(?,?,?,?,?,?,?,?,?)""",
            [
                (sid, k, loc, a, b, t, terms(t), engine, str(i))
                for i, (k, loc, a, b, t, engine) in enumerate(rows)
            ],
        )
        db.execute("INSERT INTO media_info VALUES(?,?)", (sid, duration))
    return sid


def validate_media(path, kind, expected):
    data = json.loads(
        subprocess.check_output(
            [
                "ffprobe",
                "-v",
                "error",
                "-protocol_whitelist",
                "file",
                "-format_whitelist",
                "mov,matroska,webm,mp3,ogg,wav,flac",
                "-show_entries",
                "format=duration:stream=codec_type,width,height,duration",
                "-of",
                "json",
                str(path),
            ],
            timeout=30,
        )
    )
    duration = float(data["format"]["duration"])
    if not 0 < duration <= SETTINGS.search.max_clip_seconds or abs(duration - expected / 1000) > max(
        3, duration * 0.03
    ):
        raise ValueError("实际媒体时长不符合元数据或超过上限")
    streams = data["streams"]
    if any(
        not 0 <= float(s["duration"]) <= SETTINGS.search.max_clip_seconds
        for s in streams
        if s.get("duration") not in ("N/A", None)
    ):
        raise ValueError("轨道时长超限")
    videos = [s for s in streams if s["codec_type"] == "video"]
    if kind == "video" and (
        len(videos) != 1 or not 0 < videos[0]["width"] * videos[0]["height"] <= 2100000
    ):
        raise ValueError("视频分辨率超限或缺少有效画面")
    if kind == "audio" and videos:
        raise ValueError("音轨包含额外视频，已停止")
    if kind == "audio" and not any(s["codec_type"] == "audio" for s in streams):
        raise ValueError("未找到可读取音轨")
    return round(duration * 1000)


def download_media(db, c, st, folder, kind, options, duration, demo):
    import media_cache

    t = options[kind][0]
    audio = options["audio"][0] if kind == "video" and t.silent and options["audio"] else None
    if t.size + (audio.size if audio else 0) > CAP:
        raise ValueError("合计下载量超过设置上限")
    key = hashlib.sha256(
        json.dumps([c["url"], kind, t.key, audio.key if audio else None, duration]).encode()
    ).hexdigest()
    ext = "mp4" if audio else t.ext
    if kind == "audio" and ext == "webm":
        ext = "weba"
    dst = folder / (key + "." + ext)
    speech = []
    if not media_cache.reuse(db, dst):
        with tempfile.TemporaryDirectory(dir=folder) as tmp:
            video = Path(tmp) / ("main." + t.ext)
            from pipeline import Speech

            with Speech(duration) as pipe:
                if audio:
                    aux = Path(tmp) / ("sound." + audio.ext)
                    count = stream(c, audio, aux, CAP, pipe.feed)
                    validate_media(aux, "audio", duration)
                elif c["provider"] == "archive" and t.sha1 and t.size:
                    from platforms.download import transfer

                    partial = dst.with_suffix(".part")
                    transfer(t.url, partial, t.size, t.sha1, pipe.feed)
                    partial.rename(video)
                    count = t.size
                else:
                    count = stream(c, t, video, CAP, None if t.silent else pipe.feed)
            if audio:
                count += stream(c, t, video, CAP - count)
            actual = validate_media(video, kind, duration)
            if audio:
                reserve(folder, count)
                mux = Path(tmp) / "paired.mp4"
                subprocess.run(
                    [
                        "ffmpeg",
                        "-nostdin",
                        "-v",
                        "error",
                        "-protocol_whitelist",
                        "file",
                        "-i",
                        str(video),
                        "-protocol_whitelist",
                        "file",
                        "-i",
                        str(aux),
                        "-map",
                        "0:v:0",
                        "-map",
                        "1:a:0",
                        "-c",
                        "copy",
                        str(mux),
                    ],
                    timeout=600,
                    check=True,
                )
                actual = validate_media(mux, kind, duration)
                video = mux
            speech = pipe.verified(actual)
            st["assessment"]["parallel"] = bool(speech)
            video.rename(dst)
            st["downloaded"] += count
        media_cache.register(db, dst, kind, c["url"])
    args = SimpleNamespace(
        skip_audio=False,
        ocr=False,
        vision=kind == "video",
        groups=4,
        device="auto",
        demo=demo,
        precomputed=speech,
    )
    sid = ingest(db, dst, args)
    media_cache.bind(db, dst, sid)
    return sid


def smart_clip(db, st, demo, save, announce):
    from platforms.archive import clip_license

    prior = next((c for c in st["candidates"] if c.get("selected")), None)
    candidates = (
        [prior]
        if prior
        else sorted(
            [
                c
                for c in st["candidates"]
                if c["provider"] == "archive"
                and c.get("match", 0) >= 0.6
                and c["status"] != "来源已撤销"
                and clip_license(c.get("license"))
            ],
            key=lambda c: -c["match"],
        )[:5]
    )
    for c in candidates:
        if c.get("source") and c.get("status") in ("已读字幕", "已读视频", "已读音频"):
            return
        try:
            fresh = parse_link(c["url"])
            duration, options = tracks.inspect(fresh)
            if c.get("license") != fresh["license"] or not any(options.values()):
                c.update(status="缺少匹配许可或轨道")
                continue
        except (ValueError, RuntimeError, OSError):
            c.update(status="元数据获取失败")
            continue
        c.update(
            title=fresh["title"],
            author=fresh["author"],
            selected=True,
            status="已选中",
            reason="开放许可与主题匹配，自动选轨",
        )
        return read_tracks(db, st, demo, c, "auto", duration, options, save, announce)
    st["errors"].append("未找到主题、授权和轨道均合适的开放媒体。")


def acquire(db, st, demo, save, announce):
    target = st["target"]
    c = parse_link(target["url"])
    mode = target["mode"]
    st.update(candidates=[c], sources=[], matches=[], downloaded=0, assessment=None)
    c.update(reason="指定链接，仅处理该视频", status="检查公开信息", score=1, selected=True)
    save(db, st, "检查指定链接")
    duration, options = tracks.inspect(c)
    return read_tracks(db, st, demo, c, mode, duration, options, save, announce)


def read_tracks(db, st, demo, c, mode, duration, options, save, announce):
    st["assessment"], choices = assess(c, st["goal"], duration, options, mode)
    info = st["assessment"]
    known = db.execute(
        """SELECT max(a.source_id) FROM active_segment a JOIN web_origin o ON o.source_id=a.source_id
                          WHERE o.url=?""",
        (c["url"],),
    ).fetchone()[0]
    info["known"] = known
    info["advice"] = (
        "该链接已有证据，可先在资料库查阅"
        if known
        else "当前没有适用的轨道"
        if not choices
        else "只有文字或声音，无法核实画面"
        if info["visual"] and choices[0] != "video"
        else "标题与目标用词重合较少，建议先核对主题"
        if info["overlap"] < 20
        else "标题用词与目标匹配，可按推荐方式学习"
    )
    print(describe(info), flush=True)
    if mode == "inspect":
        c.update(status="仅预判")
        save(db, st, "预判完成")
        return False
    if not choices:
        raise ValueError(st["assessment"]["reason"])
    import media_cache

    folder = media_cache.folder(demo)
    sid = None
    if choices[0] == "subtitle":
        save(db, st, "读取定时字幕")
        for t in options["subtitle"][:3]:
            try:
                with tempfile.TemporaryDirectory(dir=folder) as tmp:
                    track = Path(tmp) / "captions"
                    st["downloaded"] += stream(c, t, track, min(CAP, captions.LIMIT))
                    rows = captions.parse(track.read_bytes(), t.ext, duration)
            except (ValueError, UnicodeError):
                continue
            sid = subtitle_source(db, c, rows, duration)
            st["assessment"]["automatic"] = t.auto
            break
        if sid is None:
            choices.pop(0)
            if not choices:
                raise ValueError("字幕不可用或时间轴无效，未下载媒体。")
            st["errors"].append("字幕不可用，已按自动模式改用" + LABEL[choices[0]])
    kind = choices[0]
    if mode == "auto" and info["visual"] and kind != "video":
        st["errors"].append("未取得视频轨，本次只能根据字幕或声音归纳，不能核实画面。")
    if sid is None:
        if st["assessment"]["choice"] != LABEL[kind]:
            st["assessment"].update(choice=LABEL[kind], size=options[kind][0].size)
        save(db, st, "获取并分析" + LABEL[kind])
        sid = download_media(db, c, st, folder, kind, options, duration, demo)
    st["assessment"]["choice"] = LABEL[kind]
    c.update(status="已读" + LABEL[kind], source=sid)
    with write(db):
        db.execute(
            "UPDATE source SET title=?,policy_note=? WHERE id=?",
            (c["title"], c["url"] + " · " + c["license"], sid),
        )
        announce(db, st, c, sid)
    save(db, st, "指定材料已入库")
    return True
