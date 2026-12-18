"""Exercise a disposable desk and a real browser. Existing user libraries remain untouched."""

import contextlib
import os
import socket
import sqlite3
import subprocess
import threading
import time
from pathlib import Path
from tempfile import TemporaryDirectory

import desk
import desk_queue
import uvicorn
from library import ROOT
from platforms import bili_browser, vault


def simulate_login(attempt):
    """Exercise the whole desk lifecycle without opening a live account page."""
    attempt.message = "请在测试窗口确认登录。"
    while not attempt.stop.wait(0.03):
        if attempt.check.is_set():
            return "演示测试用户"
    return ""


if __name__ == "__main__":
    with TemporaryDirectory() as folder:
        bili_browser._interactive = simulate_login
        vault.HOME = Path(folder)
        desk_queue.FOLDER = Path(folder) / "data"
        desk_queue.FOLDER.mkdir()
        with contextlib.closing(
            sqlite3.connect((ROOT / "data/demo.db").as_uri() + "?mode=ro", uri=True)
        ) as original:
            with contextlib.closing(sqlite3.connect(desk_queue.FOLDER / "demo.db")) as copy:
                original.backup(copy)
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            desk.PORT = sock.getsockname()[1]
            srv = uvicorn.Server(
                uvicorn.Config(
                    desk.app,
                    loop="asyncio:SelectorEventLoop",
                    port=desk.PORT,
                    access_log=False,
                    log_level="warning",
                )
            )
            t = threading.Thread(target=srv.run, kwargs={"sockets": [sock]}, daemon=True)
            t.start()
            try:
                for _ in range(120):
                    if srv.started:
                        break
                    time.sleep(0.1)
                assert srv.started
                base = f"http://127.0.0.1:{desk.PORT}/"
                subprocess.run(
                    ["node", "tools/desk_check.cjs"],
                    check=True,
                    cwd=ROOT,
                    timeout=100,
                    env={**os.environ, "DESK_TEST_URL": base + "#" + desk.KEY + "/demo"},
                )
            finally:
                srv.should_exit = True
                t.join(8)
