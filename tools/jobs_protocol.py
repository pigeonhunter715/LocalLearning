"""Line-framed, versioned worker events. Free-form stdout is display only."""

from __future__ import annotations

import contextlib
import json
import os
import queue
import subprocess
import threading
import time
from pathlib import Path

import psutil

PREFIX = "@zhiying/1 "


def emit(event, **fields):
    if os.environ.get("ZHIYING_EVENTS") == "1":
        print(PREFIX + json.dumps({"event": event, **fields}, ensure_ascii=False), flush=True)


def parse_event(line):
    if not line.startswith(PREFIX):
        return None
    try:
        msg = json.loads(line[len(PREFIX) :])
    except ValueError:
        return None
    if not isinstance(msg, dict) or msg.get("event") not in ("progress", "done"):
        return None
    for key in ("source", "task"):
        if key in msg and (type(msg[key]) is not int or msg[key] <= 0):
            return None
    if not isinstance(msg.get("phase", ""), str):
        return None
    return msg


@contextlib.contextmanager
def compute_lock(folder: Path):
    """Windows releases the byte-range lock if the owning command exits."""
    import msvcrt

    with (folder / "compute.lock").open("a+b") as lock:
        lock.seek(0)
        try:
            msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError as e:
            raise RuntimeError("其他任务正在使用本地模型，完成后请重试。") from e
        try:
            yield
        finally:
            lock.seek(0)
            msvcrt.locking(lock.fileno(), msvcrt.LK_UNLCK, 1)


def terminate_tree(proc):
    """Cancel only descendants of this job, including the venv launcher and model workers."""
    if proc.poll() is not None:
        return
    try:
        parent = psutil.Process(proc.pid)
        owned = parent.children(recursive=True) + [parent]
    except psutil.NoSuchProcess:
        return
    for child in reversed(owned):
        with contextlib.suppress(psutil.NoSuchProcess):
            child.terminate()
    _, alive = psutil.wait_procs(owned, timeout=1.5)
    for child in alive:
        with contextlib.suppress(psutil.NoSuchProcess):
            child.kill()


def supervise(cmd, cwd, env, stop, timeout, receive):
    """A blocked readline cannot defeat the deadline. Never restart a running job."""
    lines = queue.SimpleQueue()
    with subprocess.Popen(
        cmd,
        cwd=cwd,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        stdin=subprocess.DEVNULL,
        encoding="utf8",
        errors="replace",
        env=env,
        creationflags=0x08000000,
    ) as proc:

        def drain():
            try:
                for line in proc.stdout:
                    lines.put(line.rstrip("\r\n"))
            finally:
                lines.put(None)

        reader = threading.Thread(target=drain, daemon=True)
        reader.start()
        end = time.monotonic() + timeout
        try:
            while True:
                if stop.is_set():
                    raise InterruptedError("工作台正在关闭，请手动重试。")
                if time.monotonic() >= end:
                    raise TimeoutError("处理时间超过工作台任务上限，请检查素材或调整配置。")
                try:
                    line = lines.get(timeout=0.2)
                except queue.Empty:
                    continue
                if line is None:
                    break
                receive(line)
            while proc.poll() is None:
                if stop.wait(0.1):
                    raise InterruptedError("工作台正在关闭，请手动重试。")
                if time.monotonic() >= end:
                    raise TimeoutError("处理超时。")
            return proc.returncode
        finally:
            if proc.poll() is None:
                terminate_tree(proc)
            reader.join(timeout=1)
