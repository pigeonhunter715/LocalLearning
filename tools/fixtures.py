"""Build entirely synthetic diagnostic fixtures without accessing user media."""

import json
import os
import subprocess
from pathlib import Path

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont

root = Path(__file__).resolve().parents[1]
os.chdir(root)
out = Path("samples")
pic = out / "charts"
pic.mkdir(exist_ok=True)
font = ImageFont.truetype("C:/Windows/Fonts/msyh.ttc", 31)
labels = [
    "文件名称",
    "帧率",
    "白平衡",
    "视频时长",
    "导出设置",
    "参数预览",
    "时间轴",
    "相机位置",
    "渲染队列",
    "学习笔记",
]
strings = []
for k in range(5):
    im = Image.new("RGB", (960, 480), ("#fafafa" if k % 2 == 0 else "#242a36"))
    draw = ImageDraw.Draw(im)
    lines = []
    for j in range(10):
        x = 44 + 460 * (j // 5)
        y = 28 + 86 * (j % 5)
        label = labels[(j + k) % len(labels)] + " " + str(101 + k * 73 + j * 11)
        lines.append(label)
        draw.text((x, y), label, font=font, fill=("#152436" if k % 2 == 0 else "#f1f5ff"))
    path = pic / f"ocr{k}.png"
    im.save(path)
    strings.append(dict(path=str(path), labels=lines))
(out / "ocr.json").write_text(json.dumps(strings, ensure_ascii=False, indent=2), encoding="utf-8")


def frame(i, progress):
    kind = i % 4
    image = np.full((270, 480, 3), (245, 245, 245) if i % 2 == 0 else (64, 44, 24), np.uint8)
    if kind == 0:
        x, y = 70 + 340 * progress, 135
    if kind == 1:
        x, y = 410 - 340 * progress, 135
    if kind == 2:
        x, y = 240, 50 + 170 * progress
    if kind == 3:
        x, y = 240, 220 - 170 * progress
    x, y = int(x), int(y)
    color = (18, 45, 240)
    if i % 3 == 0:
        cv2.circle(image, (x, y), 30, color, -1, cv2.LINE_AA)
    elif i % 3 == 1:
        cv2.rectangle(image, (x - 25, y - 25), (x + 25, y + 25), color, -1)
    else:
        cv2.fillConvexPoly(image, np.array([[x, y - 32], [x - 29, y + 24], [x + 29, y + 24]]), color)
    return image


segments = []
for i in range(30):
    files = []
    for j, t in enumerate([0, 0.5, 1]):
        fn = pic / f"dir_{i}_{j}.png"
        im = frame(i, t)
        if i >= 12:
            im = np.roll(im, ((i * 7) % 41) - 20, axis=0 if i % 4 < 2 else 1)
        cv2.imwrite(str(fn), im)
        files.append(str(fn))
    segments.append(dict(frames=files, expected=["right", "left", "down", "up"][i % 4]))
(out / "directions.json").write_text(json.dumps(segments, indent=2), encoding="utf-8")
# Six 10 second scenes with narration. A ten-minute stress file repeats the short fixture.
fps = 12
args = [
    "ffmpeg",
    "-hide_banner",
    "-loglevel",
    "error",
    "-y",
    "-f",
    "rawvideo",
    "-pixel_format",
    "bgr24",
    "-video_size",
    "480x270",
    "-framerate",
    str(fps),
    "-i",
    "pipe:0",
]
refs = json.loads((out / "speech.json").read_text(encoding="utf-8-sig"))
for r in refs:
    args += ["-i", str(out / (r["id"] + ".wav"))]
filters = (
    ";".join(f"[{i + 1}:a]aresample=16000,apad,atrim=duration=10[a{i}]" for i in range(6))
    + ";"
    + "".join(f"[a{i}]" for i in range(6))
    + "concat=n=6:v=0:a=1[a]"
)
cmd = args + [
    "-filter_complex",
    filters,
    "-map",
    "0:v",
    "-map",
    "[a]",
    "-c:v",
    "libx264",
    "-preset",
    "veryfast",
    "-threads",
    "2",
    "-pix_fmt",
    "yuv420p",
    "-c:a",
    "aac",
    "-b:a",
    "64k",
    str(out / "pilot.mp4"),
]
with subprocess.Popen(cmd, stdin=subprocess.PIPE) as proc:
    for i in range(6):
        for j in range(10 * fps):
            proc.stdin.write(frame(i, j / (10 * fps - 1)).tobytes())
    proc.stdin.close()
if proc.returncode:
    raise RuntimeError("FFmpeg failed")
subprocess.run(
    [
        "ffmpeg",
        "-v",
        "error",
        "-y",
        "-i",
        str(out / "pilot.mp4"),
        "-vf",
        "loop=loop=9:size=720:start=0,setpts=N/(12*TB)",
        "-af",
        "aloop=loop=9:size=960000:start=0,asetpts=N/SR/TB",
        "-t",
        "600",
        "-threads",
        "2",
        "-preset",
        "veryfast",
        "-c:v",
        "libx264",
        "-pix_fmt",
        "yuv420p",
        "-c:a",
        "aac",
        "-b:a",
        "64k",
        str(out / "stress.mp4"),
    ],
    check=True,
)
print("Ready: 50 text fields, 30 motion tests, 1 minute pilot, 10 minute repeat fixture.")
