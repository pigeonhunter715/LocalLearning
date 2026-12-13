"""Parse locally supplied or explicitly selected subtitle tracks with original timestamps."""

import html
import json
import re

LIMIT = 8_000_000
TIME = r"(?:(?:\d{1,3}):)?\d{2}:\d{2}[.,]\d{1,3}"


def millis(s):
    parts = s.replace(",", ".").split(":")
    return round(sum(float(v) * 60**i for i, v in enumerate(reversed(parts))) * 1000)


def entries(text, fmt):
    if fmt == "json3":
        for row in json.loads(text).get("events", []):
            begin = int(row.get("tStartMs", 0))
            yield (
                begin,
                begin + int(row.get("dDurationMs", 0)),
                "".join(s.get("utf8", "") for s in row.get("segs", [])),
            )
    elif fmt == "json":
        for row in json.loads(text).get("body", []):
            yield round(float(row["from"]) * 1000), round(float(row["to"]) * 1000), row["content"]
    else:
        for block in re.split(r"\n[ \t]*\n", text.replace("\r\n", "\n").replace("\r", "\n")):
            lines = block.strip().splitlines()
            if not lines or lines[0].startswith(("NOTE", "STYLE", "REGION")):
                continue
            for index, line in enumerate(lines[:2]):
                timing = re.fullmatch(rf"({TIME})\s*-->\s*({TIME})(?:\s+.*)?", line.strip())
                if timing:
                    yield millis(timing[1]), millis(timing[2]), " ".join(lines[index + 1 :])
                    break


def parse(raw, fmt, duration=0):
    from ingestion import timed

    if len(raw) > LIMIT:
        raise ValueError("字幕超过 8 MB")
    text = raw.decode("utf-8-sig")
    cues = []
    previous = ""
    try:
        for a, b, body in entries(text, fmt):
            body = " ".join(html.unescape(re.sub(r"<[^>]+>", "", body)).split())
            if not body or not 0 <= a < b or (duration and a >= duration):
                continue
            if duration:
                b = min(duration, b)
            if cues and a <= cues[-1][3] + 100 and body == previous:
                row = cues[-1]
                cues[-1] = timed("subtitle", row[2], max(b, row[3]), body, "timed-" + fmt)
                continue
            if len(body) > 3000 or len(cues) >= 50000:
                raise ValueError("字幕行超出支持的长度或条数")
            cues.append(timed("subtitle", a, b, body, "timed-" + fmt))
            previous = body
    except (KeyError, TypeError, AttributeError, OverflowError) as exc:
        raise ValueError("字幕格式错误") from exc
    if not cues:
        raise ValueError("没有读到有效的字幕时间轴")
    return sorted(cues, key=lambda x: x[2])
