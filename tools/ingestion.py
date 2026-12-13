"""Media and document ingestion, independent of the CLI and HTTP server."""

import gc
import hashlib
import json
import re
import subprocess

from library import fingerprint, imported, passages, reusable_audio, store
from settings import HOME, ROOT, SETTINGS


def stamp(ms):
    hh, rest = divmod(ms, 3600000)
    mm, rest = divmod(rest, 60000)
    return f"{hh:02}:{mm:02}:{rest / 1000:06.3f}"


def timed(kind, a, b, text, name):
    return (kind, stamp(a) + " – " + stamp(b), a, b, text, name)


def media(p, args, cached_speech=(), cache=None):
    import cv2
    import numpy as np
    from engines import asr, frames, ocr, scenes, vad
    from inference import Worker, require_memory

    if p.suffix.lower() in {".png", ".jpg", ".jpeg", ".webp", ".bmp"}:
        im = cv2.imdecode(np.fromfile(p, dtype=np.uint8), cv2.IMREAD_COLOR)
        if im is None:
            raise ValueError("图片无法读取")
        lines = ocr()(im)
        if lines:
            yield ("ocr", "图中文字", None, None, "\n".join(lines), "ppocr-v5")
        if args.vision:
            scale = min(1, 640 / max(im.shape[:2]))
            small = cv2.resize(im, None, fx=scale, fy=scale)
            with Worker("vision", args.device) as m:
                desc = m.ask(
                    "请用中文简述可见主体、环境与构图，只记录能直接看到的内容。",
                    [cv2.imencode(".jpg", small)[1].tobytes()],
                )
                if m.truncated:
                    raise RuntimeError("图片描述超出长度限制，未写入不完整描述。")
                if desc:
                    yield ("passage", "画面描述 · 待核实", None, None, desc, "qwen3.5-4b-q4")
        return
    st = json.loads(
        subprocess.check_output(
            [
                "ffprobe",
                "-v",
                "error",
                "-show_entries",
                "stream=codec_type:stream_disposition=attached_pic",
                "-of",
                "json",
                str(p),
            ]
        )
    )["streams"]
    if cached_speech:
        yield from cached_speech
    elif not args.skip_audio and any(v["codec_type"] == "audio" for v in st):
        print("语音分段与转写…", flush=True)
        model = None
        for a, b, audio in vad(p):
            if model is None:
                require_memory(SETTINGS.models.asr_ram_mib)
                model = asr()
            text = model(audio)
            if text:
                yield timed("speech", a, b, text, SETTINGS.models.asr_revision)
        del model
        gc.collect()
    has_video = any(
        v["codec_type"] == "video" and not v.get("disposition", {}).get("attached_pic") for v in st
    )
    if has_video and (args.vision or args.ocr):
        print("检测场景…", flush=True)
        cuts = scenes(p)
        if not cuts:
            raise ValueError("场景检测未能读取视频")
        # Cover long uncut lectures, then distribute the limited budget over the timeline.
        spans = [(t, min(t + 30000, b)) for a, b in cuts for t in range(a, b, 30000)]
        keep = [spans[int(i)] for i in np.linspace(0, len(spans) - 1, min(args.groups, len(spans)))]
        print(f"选中 {len(keep)}/{len(spans)} 个片段，画面结论为抽样结果。", flush=True)
        if args.ocr:
            read = ocr()
            seen_ocr = set()
            for a, b, images in frames(p, keep, 1600):
                text = "\n".join(read(images[len(images) // 2]))
                if text and text not in seen_ocr:
                    seen_ocr.add(text)
                    yield timed("ocr", a, b, text, "ppocr-v5")
            del read
            gc.collect()
        if args.vision:
            cache.mkdir(parents=True, exist_ok=True)
            todo = []
            for a, b in keep:
                stage = cache / f"{a}-{b}.txt"
                if stage.exists() and stage.stat().st_size:
                    yield timed(
                        "frames", a, b, stage.read_text(encoding="utf-8"), "qwen3.5-4b-q4-draft"
                    )
                else:
                    todo.append((a, b))
            print("复用画面片段", len(keep) - len(todo), flush=True)
            if not todo:
                return
            with Worker("vision", args.device) as m:
                print("视觉处理", m.device, flush=True)
                for a, b, images in frames(p, todo):
                    if len(images) < 2:
                        prompt = "仅描述这张图片中可见的内容，不推测运动。"
                    else:
                        prompt = "按时间顺序对比图像。只输出一个不超过35字的中文句子，内容限于可见的主体、外观和主要运动方向。不要描述起点终点坐标或位置、不要逐帧列举、不要开场白、不要猜测原因。无变化就写静止。"
                    text = m.ask(prompt, images, 128)
                    if m.truncated:
                        text = m.ask("只写15个字以内的中文短语描述可见变化。不要分点。", images, 96)
                        if m.truncated:
                            raise RuntimeError("画面描述超出长度限制，未写入不完整描述。")
                    if text:
                        stage = cache / f"{a}-{b}.txt"
                        tmp = stage.with_suffix(".tmp")
                        tmp.write_text(text, encoding="utf-8")
                        tmp.replace(stage)
                        print(stamp(a), "已保存画面进度", flush=True)
                        yield timed("frames", a, b, text, "qwen3.5-4b-q4-draft")


def ingest(db, p, args):
    p = p.resolve(strict=True)
    if not p.is_file():
        raise ValueError("请指定文件")
    doc = p.suffix.lower() in (".md", ".txt", ".srt", ".vtt", ".docx", ".pdf")
    digest = fingerprint(p)
    cached = [] if doc or args.skip_audio else reusable_audio(db, p, digest)
    config = (
        "pilot-v1-doc"
        if doc
        else f"pilot-v5-{args.skip_audio}-{args.ocr}-{args.vision}-{args.groups}-{SETTINGS.models.asr_revision}"
    )
    if any(r["extractor"] == "reviewed" for r in cached):
        # Switching back to a previously used mode must not resurrect obsolete wording.
        version = json.dumps([tuple(r)[:6] for r in cached], ensure_ascii=False)
        config += "-" + hashlib.sha256(version.encode()).hexdigest()[:20]
    old = imported(db, p, digest, config)
    if (
        not old
        and not doc
        and SETTINGS.models.asr_revision == "qwen3-asr-0.6b-int8"
        and not (ROOT / "config/runtime.local.toml").exists()
    ):
        # A no-op import after the upgrade must not retire the existing annotated v4 source.
        old = imported(
            db, p, digest, f"pilot-v4-{args.skip_audio}-{args.ocr}-{args.vision}-{args.groups}"
        )
    if old:
        print("已索引，跳过重复处理", old[0])
        return old[0]
    if cached:
        print("复用语音片段", len(cached))
    cache = HOME / "data" / "staging" / ("demo" if args.demo else "local") / (digest + "-" + config)
    content = list(passages(p) if doc else media(p, args, [tuple(r)[:6] for r in cached], cache))
    content.sort(key=lambda x: x[2] if x[2] is not None else -1)
    if fingerprint(p) != digest:
        raise RuntimeError("文件已改变，请重试")
    sid, count = store(db, p, content, digest, config, "text" if doc else "media", cached)
    if cache.is_dir():
        for file in cache.glob("*.txt"):
            if re.fullmatch(r"[0-9]+-[0-9]+\.txt", file.name):
                file.unlink()
        if not any(cache.iterdir()):
            cache.rmdir()
    print(f"来源 {sid} · 新增 {count} 个证据片段")
    return sid
