"""One coordinator. Lock contention retries the DB operation, never the job itself."""

from __future__ import annotations

import json
import logging
import os
import sqlite3
import sys
import threading
import time
from contextlib import suppress

from discovery import clean
from jobs_protocol import parse_event, supervise
from settings import ROOT, SETTINGS

log = logging.getLogger(__name__)
cfg = SETTINGS.queue


class Coordinator:
    def __init__(self):
        self.worker = None
        self.last_tick = 0.0
        self.status = "准备中"

    def tick(self, status):
        self.last_tick = time.monotonic()
        self.status = status

    def health(self):
        ok = self.worker is not None and self.worker.is_alive()
        return dict(
            alive=ok,
            status=self.status if ok else "工作线程未运行",
            delayed=ok
            and self.status != "执行中"
            and time.monotonic() - self.last_tick > max(15, cfg.db_timeout * 3),
        )

    def start(self, store, stop):
        self.worker = threading.current_thread()
        failures = 0
        pending = None
        while not stop.is_set() or pending:
            try:
                if pending:
                    self.tick("保存结果")
                    store.finish(*pending)
                    pending = None
                if stop.is_set():
                    return
                row = store.next_job()
                self.tick("就绪")
                failures = 0
                if not row:
                    stop.wait(cfg.poll_seconds)
                    continue
            except sqlite3.Error as exc:
                failures += 1
                self.tick(
                    "队列数据库忙，正在重试" if "locked" in str(exc) else "队列数据库异常，正在重试"
                )
                if failures in (1, 5):
                    log.warning("%s · %s", self.status, exc)
                if stop.wait(min(cfg.retry_ceiling, 0.25 * 2 ** min(failures, 6))):
                    return
                continue
            self.tick("执行中")
            result = execute(store, row, stop)
            pending = (row["id"], *result)


def execute(store, row, stop):
    phase = tail = ""
    task = source = None
    completed = False

    def receive(line):
        nonlocal phase, task, source, tail, completed
        msg = parse_event(line)
        if msg:
            task = msg.get("task", task)
            source = msg.get("source", source)
            phase = msg.get("phase", phase)
            completed = msg["event"] == "done"
            tail = phase or tail
        else:
            if not line or ".html" in line:
                return
            tail = clean(line, 240)
        # Non-critical progress may be dropped. Final status has a durable retry loop.
        with suppress(sqlite3.OperationalError):
            store.progress(row["id"], tail, task, source)

    try:
        spec = json.loads(row["spec"])
        if (
            not isinstance(spec, list)
            or not spec
            or spec[0] not in ("deep", "link", "add", "study", "notes", "retry")
        ):
            raise ValueError("无法识别任务类型")
        cmd = (
            [sys.executable, "-X", "utf8", "-u", str(ROOT / "learn.py")]
            + (["--demo"] if row["scope"] == "demo" else [])
            + spec
        )
        env = {**os.environ, "ZHIYING_HOME": str(store.FOLDER.parent), "ZHIYING_EVENTS": "1"}
        if store.FOLDER.name != "data":
            raise ValueError("工作目录必须包含独立的 data 子目录。")
        code = supervise(cmd, ROOT, env, stop, cfg.job_timeout, receive)
        if code or not completed:
            return ("失败", tail if code and tail else "没有收到完成事件，请检查日志。", task, source)
        state = "待处理" if phase in ("缺少证据", "可重试", "视频待重试") else "已完成"
        return (state, phase or tail, task, source)
    except InterruptedError as exc:
        return ("中断", str(exc), task, source)
    except Exception as exc:
        log.warning("任务 %s 未能完成 · %s", row["id"], type(exc).__name__)
        return ("失败", clean(exc, 180), task, source)
