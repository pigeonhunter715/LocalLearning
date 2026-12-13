"""One serial worker for both libraries. Never relaunch a pending web task on restart."""

import contextlib
import json
import re
import sqlite3
import subprocess
import sys
from pathlib import Path

from discovery import clean
from run_queue import Coordinator
from settings import HOME, SETTINGS
from storage import QUEUE, migrate
from synthesis import normalize_query

coordinator = Coordinator()
FOLDER = HOME / "data"


def path(scope):
    if scope not in ("demo", "mine"):
        raise ValueError("资料库无效")
    return FOLDER / ("demo.db" if scope == "demo" else "library.db")


@contextlib.contextmanager
def queue(timeout=None):
    with contextlib.closing(
        sqlite3.connect(
            FOLDER / "desk.db", timeout=SETTINGS.queue.db_timeout if timeout is None else timeout
        )
    ) as db:
        db.row_factory = sqlite3.Row
        with db:
            yield db


def init():
    with queue() as db:
        migrate(db, QUEUE)
        db.execute(
            "UPDATE work SET state='中断',detail='上次未结束，请手动重试' WHERE state IN ('等待中','运行中')"
        )


def enqueue(scope, label, spec):
    with queue() as db:
        db.execute("BEGIN IMMEDIATE")
        info = json.dumps(spec, ensure_ascii=False)
        old = db.execute(
            "SELECT id FROM work WHERE state IN ('等待中','运行中') AND scope=? AND spec=?",
            (scope, info),
        ).fetchone()
        if old:
            return old[0]
        if (
            db.execute("SELECT count(*) FROM work WHERE state='等待中'").fetchone()[0]
            >= SETTINGS.queue.max_pending
        ):
            raise ValueError("队列已满，请稍后提交。")
        return db.execute(
            "INSERT INTO work(scope,label,spec,state) VALUES(?,?,?,'等待中')", (scope, label, info)
        ).lastrowid


def submit(db, scope, cmd, value="", ids=None, refresh=False, url="", mode="auto"):
    if cmd == "link":
        from direct import MODES, parse_link

        c = parse_link(url)
        goal = clean(value, 180) or "按顺序梳理主要知识点和操作步骤"
        if mode not in MODES or goal.startswith("-"):
            raise ValueError("请选择学习方式并检查目标")
        return enqueue(scope, "指定链接 · " + goal, ["link", c["url"], "--goal", goal, "--mode", mode])

    if ids is None:
        ids = []
    if (
        not isinstance(ids, list)
        or len(ids) > 12
        or not all(type(i) is int and 0 < i < 2**31 for i in ids)
    ):
        raise ValueError("来源编号无效")
    if cmd in ("web", "video", "long-video", "smart", "notes"):
        goal = clean(value, 180)
        if not normalize_query(goal) or goal.startswith("-"):
            raise ValueError("请输入学习主题。")
        if cmd != "notes" and re.search(r"://|[\\/]|@|(?:\d[ -]?){9}|sk-[\w-]{10,}", goal, re.I):
            raise ValueError("请用可公开的主题词，移除账号、路径和密钥。")
        if cmd == "notes":
            if not db.execute("SELECT 1 FROM active_segment LIMIT 1").fetchone():
                raise ValueError("当前库没有资料。请先导入，或切换到联网学习。")
            for sid in ids:
                if not db.execute("SELECT 1 FROM active_segment WHERE source_id=?", (sid,)).fetchone():
                    raise ValueError("资料已失效。")
            args = ["notes", goal] + (["--sources", *map(str, ids)] if ids else [])
        else:
            args = (
                ["study", goal]
                + (["--" + cmd] if cmd in ("video", "long-video", "smart") else [])
                + (["--refresh"] if refresh else [])
            )
        return enqueue(scope, goal, args)
    if len(ids) != 1:
        raise ValueError("缺少编号")
    key = ids[0]
    if cmd == "deep":
        r = db.execute(
            "select title from source join active_segment a on source.id=a.source_id where source.id=?",
            (key,),
        ).fetchone()
        if r:
            return enqueue(scope, "镜头深读 · " + r[0], ["deep", str(key)])
    if cmd == "retry":
        r = db.execute("select goal from mission where id=?", (key,)).fetchone()
        if r:
            return enqueue(scope, "重新学习 · " + r[0], ["retry", str(key)])
    if cmd in ("resume", "cancel"):
        with queue() as session:
            item = session.execute("SELECT * FROM work WHERE id=? AND scope=?", (key, scope)).fetchone()
            if item and cmd == "cancel":
                if session.execute(
                    "UPDATE work SET state='已取消' WHERE id=? AND state='等待中'", (key,)
                ).rowcount:
                    return key
            if item and cmd == "resume" and item["state"] in ("中断", "已取消", "失败", "待处理"):
                spec = json.loads(item["spec"])
                if item["task"]:
                    spec = ["retry", str(item["task"])]
                return enqueue(scope, item["label"], spec)
    raise ValueError("操作不可用，请刷新。")


def jobs(scope):
    with queue() as db:
        rows = db.execute(
            """SELECT id,label,detail,state,task,source,created,json_extract(spec,'$[0]') AS kind
                           FROM work WHERE scope=? ORDER BY state='运行中' DESC,state='等待中' DESC,id DESC LIMIT 60""",
            (scope,),
        )
        return list(map(dict, rows))


def next_job():
    with queue() as db:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute("SELECT * FROM work WHERE state='等待中' ORDER BY id LIMIT 1").fetchone()
        if row:
            db.execute("UPDATE work SET state='运行中',detail='正在准备' WHERE id=?", (row["id"],))
        return row


def progress(job, detail, task, source):
    with queue(0.1) as db:
        db.execute(
            "UPDATE work SET detail=?,task=?,source=? WHERE id=? AND state='运行中'",
            (detail, task, source, job),
        )


def finish(job, state, detail, task, source):
    with queue() as db:
        db.execute(
            "UPDATE work SET state=?,detail=?,task=?,source=? WHERE id=? AND state='运行中'",
            (state, detail, task, source, job),
        )


def loop(stop):
    coordinator.start(sys.modules[__name__], stop)


def health():
    return coordinator.health()


def pick(scope, vision):
    script = """import tkinter as t, tkinter.filedialog as d,json
w=t.Tk()
w.withdraw()
w.attributes('-topmost',True)
print(json.dumps(d.askopenfilenames(parent=w,title='选择要加入本地学习库的资料',filetypes=[('可导入资料','*.mp4 *.mkv *.avi *.mov *.m4v *.webm *.mp3 *.flac *.wav *.m4a *.ogg *.aac *.txt *.md *.pdf *.docx *.srt *.vtt *.jpg *.jpeg *.png *.webp *.bmp')])) )"""
    files = json.loads(
        subprocess.check_output(
            [sys.executable, "-X", "utf8", "-c", script], timeout=600, creationflags=0x08000000
        )
    )
    if len(files) > 20:
        raise ValueError("请一次最多选择 20 个文件。")
    n = 0
    for f in files:
        p = Path(f)
        if not p.is_file() or str(p).startswith("\\\\"):
            continue
        enqueue(
            scope,
            "导入 · " + p.name,
            ["add", str(p.resolve())] + (["--vision", "--ocr"] if vision else []),
        )
        n += 1
    return n
