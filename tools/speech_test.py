"""Compare offline ASR using the same Windows TTS files. No downloads."""

import json
import os
import re
import statistics
import subprocess
import sys
import time
import unicodedata
from pathlib import Path

root = Path(__file__).resolve().parents[1]
os.chdir(root)
os.environ["HF_HUB_OFFLINE"] = "1"
os.environ["OMP_NUM_THREADS"] = "4"


def norm(text, lang):
    t = unicodedata.normalize("NFKC", text).casefold()
    return re.findall(r"[\u4e00-\u9fff]|[a-z0-9]+", t) if lang == "zh" else re.findall("[a-z0-9]+", t)


def dist(a, b):
    row = list(range(len(b) + 1))
    for i, c in enumerate(a):
        sub = [i + 1]
        for j, d in enumerate(b):
            sub.append(min(row[j] + (c != d), row[j + 1] + 1, sub[-1] + 1))
        row = sub
    return row[-1]


def wav(f):
    import numpy as np

    pcm = subprocess.check_output(
        [
            "ffmpeg",
            "-v",
            "error",
            "-nostdin",
            "-i",
            str(f),
            "-vn",
            "-ar",
            "16000",
            "-ac",
            "1",
            "-f",
            "s16le",
            "-",
        ]
    )
    return np.frombuffer(pcm, dtype="<i2").astype("float32") / 32768


def whisper():
    from faster_whisper import WhisperModel

    m = WhisperModel("small", device="cpu", compute_type="int8", cpu_threads=4, local_files_only=True)

    def recognize(a, lang):
        seg, _ = m.transcribe(
            a, language=lang, beam_size=1, condition_on_previous_text=False, temperature=0
        )
        return "".join(s.text for s in seg).strip()

    return recognize


if __name__ == "__main__":
    from psutil import Process

    mode = sys.argv[1]
    tests = json.loads(Path("samples/speech.json").read_text(encoding="utf-8-sig"))
    audio = [wav("samples/" + r["id"] + ".wav") for r in tests]
    start = time.perf_counter()
    if mode == "whisper":
        model = whisper()
    elif mode == "qwen":
        from engines import asr

        model = asr()
    else:
        raise ValueError(mode)
    load = time.perf_counter() - start
    print(mode, "load", round(load, 2), flush=True)
    results = []
    dur = sum(map(len, audio)) / 16000
    for run in range(4):
        start = time.perf_counter()
        for row, a in zip(tests, audio):
            lang = row["id"][:2]
            t = time.perf_counter()
            pred = model(a, lang)
            ref = norm(row["text"], lang)
            results.append(
                dict(
                    run=run,
                    id=row["id"],
                    ref=row["text"],
                    pred=pred,
                    seconds=round(time.perf_counter() - t, 4),
                    errors=dist(ref, norm(pred, lang)),
                    units=len(ref),
                )
            )
        print("run", run, round(time.perf_counter() - start, 2), "s", flush=True)
    rates = {
        lang: sum(r["errors"] for r in results if r["id"].startswith(lang) and not r["run"])
        / sum(r["units"] for r in results if r["id"].startswith(lang) and not r["run"])
        for lang in ("zh", "en")
    }
    times = [round(sum(r["seconds"] for r in results if r["run"] == n), 3) for n in range(4)]
    report = dict(
        model=mode,
        load_s=round(load, 3),
        audio_s=round(dur, 3),
        times_s=times,
        warm_rtf=round(statistics.median(times[1:]) / dur, 4),
        peak_working_set_MiB=round(Process().memory_info().peak_wset / 1048576),
        error_rates=rates,
        items=results,
    )
    Path("reports/" + mode + ".json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print({k: v for k, v in report.items() if k != "items"})
