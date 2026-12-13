"""Run the real ASR, vision and synthesis engines on an isolated one-hour timing fixture."""

import argparse
import contextlib
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
from pathlib import Path

from settings import ROOT
from timeline import intervals


def fixture(source):
    # Constant bitrate also exercises a >24 MB file. There are only three spoken sentences.
    cmd = [
        "ffmpeg",
        "-nostdin",
        "-hide_banner",
        "-loglevel",
        "error",
        "-stream_loop",
        "-1",
        "-i",
        "samples/pilot.mp4",
    ]
    for j in range(1, 4):
        cmd += ["-i", f"samples/zh{j}.wav"]
    cmd += [
        "-filter_complex",
        "[1:a]aresample=16000,adelay=5000:all=1[a];[2:a]aresample=16000,adelay=1800000:all=1[b];"
        "[3:a]aresample=16000,adelay=3590000:all=1[c];"
        "[a][b][c]amix=inputs=3:normalize=0,apad=whole_dur=3600[speech]",
        "-map",
        "0:v",
        "-map",
        "[speech]",
        "-t",
        "3600",
        "-c:v",
        "libx264",
        "-threads:v",
        "3",
        "-preset",
        "ultrafast",
        "-b:v",
        "160k",
        "-maxrate",
        "160k",
        "-minrate",
        "160k",
        "-bufsize",
        "320k",
        "-x264-params",
        "nal-hrd=cbr:force-cfr=1",
        "-c:a",
        "aac",
        "-b:a",
        "40k",
        str(source),
    ]
    subprocess.run(cmd, cwd=ROOT, check=True, timeout=180)


def verify(home):
    with contextlib.closing(
        sqlite3.connect((home / "data/demo.db").as_uri() + "?mode=ro", uri=True)
    ) as db:
        assert db.execute("pragma integrity_check").fetchone()[0] == "ok"
        state = json.loads(
            db.execute("select payload from study_record where mission_id=1").fetchone()[0]
        )
        assert state["state"] == "草稿完成", state["errors"]
        summary = state["summary"]
        assert len(summary["chapters"]) == len(list(intervals(3600000))) and not summary["missing"]
        spoken = db.execute(
            "select id,start_ms from active_segment where source_id=1 and kind='speech'"
        ).fetchall()
        for group in ("overview", "notes"):
            for ms, keyword in [(5000, "镜头"), (1800000, "分辨率"), (3590000, "报告")]:
                anchors = {i for i, t in spoken if abs(t - ms) < 1500}
                assert any(
                    keyword in n["text"] and anchors.intersection(n["ids"]) for n in summary[group]
                ), (group, keyword)
    print("PASS chapter coverage and citations in both outline and chapter notes")


def export_example(home, dest):
    dest.mkdir(parents=True, exist_ok=False)
    source = home / "hour.mp4"
    shutil.copyfile(source, dest / source.name)
    review = (home / "reports/demo-review-1.html").read_text(encoding="utf8")
    assert source.as_uri() in review
    (dest / "demo-review-1.html").write_text(
        review.replace(source.as_uri(), source.name), encoding="utf8"
    )
    report = (home / "reports/demo-study-1.html").read_text(encoding="utf8")
    notice = '<p class="warn">合成样片 · 画面循环播放，三句旁白独立插入，仅用于检查长视频的时间覆盖和引用。画面与旁白没有对应关系。</p>'
    (dest / "index.html").write_text(report.replace("</header>", notice + "</header>"), encoding="utf8")
    print(dest / "index.html")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--export-to", type=Path, help="保存带回看的测试报告到一个新目录")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as tmp:
        home = Path(tmp).resolve()
        source = home / "hour.mp4"
        fixture(source)
        for command in [
            ["add", str(source), "--vision"],
            ["notes", "按时间梳理旁白提到的镜头、设置操作和报告要求", "--sources", "1"],
        ]:
            subprocess.run(
                [sys.executable, "-B", "-X", "utf8", "-u", "learn.py", "--demo", *command],
                cwd=ROOT,
                env={**os.environ, "ZHIYING_HOME": str(home)},
                check=True,
                timeout=1800,
            )
        verify(home)
        if args.export_to:
            export_example(home, args.export_to)


if __name__ == "__main__":
    main()
