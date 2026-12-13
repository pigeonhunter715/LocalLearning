import json
import os
import re
import statistics
import time

import psutil
from engines import ROOT, frames, ocr, scenes, vad

os.chdir(ROOT)


def timed(f):
    t = time.perf_counter()
    data = f()
    return data, round(time.perf_counter() - t, 4)


def clean(text):
    return re.sub(r"\s", "", text)


def run():
    tests = json.loads((ROOT / "samples/ocr.json").read_text(encoding="utf-8-sig"))
    engine, load = timed(ocr)
    durations = []
    for _ in range(4):
        output, when = timed(lambda: [engine(r["path"]) for r in tests])
        durations.append(when)
    errors = []
    for t, o in zip(tests, output):
        for line in t["labels"]:
            if clean(line) not in {clean(x) for x in o}:
                errors.append(line)
    report = dict(
        ocr_load_s=load,
        ocr_time_s=durations,
        ocr_s_per_image=round(statistics.median(durations[1:]) / len(tests), 4),
        ocr_correct=50 - len(errors),
        ocr_errors=errors,
        ocr_predictions=output,
    )
    path = "samples/stress.mp4"
    scene, when = timed(lambda: scenes(path))
    print(len(scene), when, flush=True)
    report.update(
        scene_count=len(scene),
        scene_s=when,
        cuts_within_100ms=sum(abs(a - 10000 * i) < 100 for i, (a, b) in enumerate(scene)),
    )
    times, when = timed(lambda: [(a, b) for a, b, _ in vad(path)])
    report.update(vad_count=len(times), vad_s=when, vad_intervals=times)
    cnt, when = timed(lambda: sum(len(x[2]) for x in frames(path, scene)))
    report.update(
        sample_count=cnt,
        sample_s=when,
        peak_MiB=round(psutil.Process().memory_info().peak_wset / 1048576, 1),
    )
    (ROOT / "reports/media.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print({k: v for k, v in report.items() if k not in ("vad_intervals", "ocr_predictions")})


if __name__ == "__main__":
    run()
