"""Full-duration media analysis. Checkpoint only completed work, never partial evidence."""

import hashlib
import json
import math
import subprocess

from settings import SETTINGS

SPAN = SETTINGS.chapters.seconds * 1000


def probe(path):
    data = json.loads(
        subprocess.check_output(
            [
                "ffprobe",
                "-v",
                "error",
                "-show_entries",
                "format=duration:stream=codec_type,duration:stream_disposition=attached_pic",
                "-of",
                "json",
                str(path),
            ],
            timeout=45,
        )
    )
    values = [r.get("duration") for r in [data.get("format", {}), *data["streams"]]]
    seconds = max((float(v) for v in values if v and v != "N/A"), default=0)
    if not math.isfinite(seconds) or seconds < 0:
        raise ValueError("无法确定媒体时长")
    return data["streams"], round(seconds * 1000)


def intervals(duration):
    for start in range(0, duration, SPAN):
        yield start, min(duration, start + SPAN)


def windows(duration, minimum):
    """Use bounded seeks, avoiding a full frame-by-frame scene scan on long videos."""
    per = max(SETTINGS.chapters.visual_groups, math.ceil(minimum / math.ceil(duration / SPAN)))
    result = []
    for start, stop in intervals(duration):
        length = stop - start
        n = min(per, math.ceil(length / 10000))
        for j in range(n):
            offset = round((length - 10000) * j / (n - 1)) if n > 1 else max(0, (length - 10000) // 2)
            result.append((start + offset, min(start + offset + 10000, stop)))
    return result


def checkpoint(path, data):
    path.parent.mkdir(exist_ok=True, parents=True)
    tmp = path.with_suffix(".tmp")
    text = json.dumps(data, ensure_ascii=False)
    tmp.write_text(hashlib.sha256(text.encode()).hexdigest() + "\n" + text, encoding="utf-8")
    tmp.replace(path)


def restore(path):
    if not path.is_file():
        return None
    try:
        digest, raw = path.read_text(encoding="utf-8").split("\n", 1)
        if digest == hashlib.sha256(raw.encode()).hexdigest():
            return json.loads(raw)
    except ValueError:
        pass
    return None


def speech(path, duration, cache):
    """Keep VAD continuous. A boundary belongs to the segment's start, not its end."""
    from engines import asr, vad
    from inference import require_memory

    count = math.ceil(duration / SPAN)
    index = offset = 0

    def filename():
        return cache / f"speech-{index}.json"

    while index < count:
        entry = restore(filename())
        if entry is None or entry["offset"] != offset:
            break
        yield from entry["rows"]
        offset = entry["next"]
        index += 1
    if index:
        print(f"复用转写 {index}/{count} 章", flush=True)
    if index == count:
        return
    model = None
    rows = []

    def seal(seek):
        nonlocal index, offset, rows
        checkpoint(filename(), dict(offset=offset, next=seek, rows=rows))
        rows = []
        index += 1
        offset = seek
        print(f"已保存转写 {index}/{count} 章", flush=True)

    print(f"正在转写第 {index + 1}/{count} 章", flush=True)
    for a, b, audio in vad(path, offset):
        while index < count - 1 and a >= (index + 1) * SPAN:
            # Seek back to the pre-roll of the first unprocessed utterance on restart.
            seal(a)
        if model is None:
            require_memory(SETTINGS.models.asr_ram_mib)
            model = asr()
        text = model(audio)
        if text:
            rows.append((a, b, text))
            yield a, b, text
    while index < count:
        seal(duration)


def read_ocr(path, spans, cache):
    from engines import frames, ocr

    read = None
    for i, (a, b) in enumerate(spans, 1):
        marker = cache / f"ocr-{a}-{b}.json"
        text = restore(marker)
        if text is None:
            if read is None:
                read = ocr()
            sample = next(frames(path, [(a, b)], 1600), None)
            if not sample:
                continue
            images = sample[2]
            text = "\n".join(read(images[len(images) // 2]))
            checkpoint(marker, text)
        if text:
            yield a, b, text
        if i % 10 == 0:
            print(f"画面文字 {i}/{len(spans)}", flush=True)
