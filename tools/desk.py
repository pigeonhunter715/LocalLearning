"""Loopback-only desktop interface. Launch with 工作台.cmd."""

import contextlib
import json
import os
import secrets
import socket
import sqlite3
import sys
import threading
import time
import webbrowser
from functools import lru_cache
from pathlib import Path
from urllib.parse import unquote, urlsplit

import desk_queue as tasks
import media_cache
import preferences
import uvicorn
from discovery import link_ok, shortcuts
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse, Response
from library import ROOT, connect, correct, fingerprint, search
from model_keys import ModelKeys
from platforms import accounts, bili_browser, capabilities, manager, tracks
from platforms import label as platform_label
from settings import HOME, SETTINGS
from study import attach, fresh, init, latest_failure, load
from synthesis import get_rows
from verification import catalog, current, decide, seal

UI = ROOT / "tools/ui"
KEY = secrets.token_urlsafe(32)
PORT = 18136
config = HOME / "data/desktop-session.json"
stop = threading.Event()
maintenance = threading.Lock()


@contextlib.asynccontextmanager
async def lifespan(app):
    stop.clear()
    for scope in ["mine", "demo"]:
        with contextlib.closing(connect(tasks.path(scope))) as db:
            init(db)
    tasks.init()
    worker = threading.Thread(target=tasks.loop, args=(stop,), daemon=True)
    worker.start()
    yield
    stop.set()
    bili_browser.cancel(shutdown=True)
    worker.join(SETTINGS.queue.shutdown_grace)


app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)


@app.middleware("http")
async def guard(req, call_next):
    host = "127.0.0.1:" + str(PORT)
    url = req.url.path
    # Only one-use OAuth callbacks and their inert result page accept cross-site navigations.
    callback = req.method == "GET" and url in {"/oauth/bili", "/oauth/youtube", "/oauth/result"}
    if req.headers.get("host") != host or (
        not callback
        and (
            req.headers.get("origin", "http://" + host) != "http://" + host
            or req.headers.get("sec-fetch-site", "none") not in ("none", "same-origin")
        )
    ):
        return Response(status_code=403)
    if url.startswith("/api/"):
        if not secrets.compare_digest(req.headers.get("x-desk", ""), KEY):
            return Response(status_code=403)
        if req.method == "POST" and (
            req.headers.get("content-type") != "application/json"
            or not req.headers.get("content-length", "").isdigit()
            or int(req.headers["content-length"]) > 70000
        ):
            return Response(status_code=400)
    if url.startswith("/media/") and not secrets.compare_digest(req.cookies.get("desk", ""), KEY):
        return Response(status_code=403)
    reply = await call_next(req)
    if url == "/api/state" and reply.status_code == 200:
        reply.set_cookie("desk", KEY, httponly=True, samesite="strict", path="/media/")
    reply.headers.update(
        {
            "Cache-Control": "no-store",
            "X-Content-Type-Options": "nosniff",
            "Referrer-Policy": "no-referrer",
            "Content-Security-Policy": "default-src 'self'; style-src 'self' 'unsafe-inline'; object-src 'none'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'",
        }
    )
    return reply


@app.exception_handler(ValueError)
async def value_error(req, exc):
    return JSONResponse({"error": str(exc)}, 400)


@app.get("/")
def home():
    return FileResponse(UI / "index.html")


@app.get("/ui/{name}")
def static(name: str):
    if name not in (
        "desk.css",
        "desk.js",
        "platforms.js",
        "platforms.css",
        "settings.js",
        "settings.css",
        "mountain.svg",
    ):
        raise HTTPException(404)
    return FileResponse(
        UI / name,
        media_type={"css": "text/css", "js": "application/javascript", "svg": "image/svg+xml"}[
            name.rsplit(".", 1)[1]
        ],
    )


@contextlib.contextmanager
def session(scope):
    with contextlib.closing(sqlite3.connect(tasks.path(scope), timeout=10)) as db:
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        yield db


VIDEOS = {".mp4", ".mov", ".webm", ".m4v", ".avi", ".mkv", ".mpeg", ".mpg", ".wmv", ".ts"}
AUDIO = {".weba", ".mp3", ".m4a", ".aac", ".flac", ".wav", ".ogg"}
IMAGES = {".jpg", ".jpeg", ".webp", ".bmp", ".png"}


def media_type(uri):
    if not uri.startswith("file:///"):
        return "摘要"
    ext = Path(unquote(urlsplit(uri).path)).suffix.lower()
    return "视频" if ext in VIDEOS else "音频" if ext in AUDIO else "图片" if ext in IMAGES else "文档"


def sources(db):
    out = []
    released = {r[0] for r in db.execute("SELECT source_id FROM managed_file WHERE state='released'")}
    for r in db.execute(
        """SELECT s.id,s.title,s.canonical_uri,count(*) AS total,max(a.end_ms) AS ms,
                max(a.fingerprint=?) AS deep, substr(s.retrieved_at,1,10) AS date
                FROM source s JOIN active_segment a ON a.source_id=s.id GROUP BY s.id ORDER BY s.id DESC""",
        (ModelKeys.from_config(SETTINGS.models).deep + "-rhythm",),
    ):
        v = dict(r)
        v["kind"] = media_type(v.pop("canonical_uri"))
        if v["kind"] == "摘要" and v["ms"]:
            v["kind"] = "字幕"
        v["released"] = r["id"] in released
        out.append(v)
    return out


def overview(db, scope):
    docs = sources(db)
    history = []
    totals = dict(cards=0, reviewed=0, contested=0, shared=0)
    for task, count, valid, cards in catalog(db):
        stale = bool(task.get("summary") and not valid)
        history.append(
            dict(
                id=task["id"],
                goal=task["goal"],
                mode=task["mode"],
                video=task["video"],
                date=task["started"],
                state="证据已变" if stale else task["state"],
                candidates=count,
                count=len(cards),
                sources=task["sources"] or task.get("local_ids") or [],
            )
        )
        for c in cards:
            totals["cards"] += 1
            totals["reviewed"] += int(c["state"] == "reviewed")
            totals["contested"] += int(c["state"] == "contested")
            totals["shared"] += int(c["shared"])
    # Queue failures should not prevent reading existing notes.
    queue = queue_state(scope)
    return dict(
        history=history,
        docs=docs,
        worker=queue["worker"],
        cache=media_cache.inventory(db),
        jobs=queue.get("jobs", []),
        **totals,
        platform_warnings=manager.warnings(),
        platforms=capabilities(),
        clipMB=SETTINGS.search.max_clip_bytes / 1000000,
        limits={
            "timeout": SETTINGS.queue.job_timeout,
            "pending": SETTINGS.queue.max_pending,
            "candidates": SETTINGS.search.max_candidates,
            "duration": SETTINGS.search.max_clip_seconds,
            "chapter": SETTINGS.chapters.seconds,
            "samples": SETTINGS.chapters.visual_groups,
            "cuda": SETTINGS.models.cuda_min_mib,
        },
    )


@app.get("/api/platforms")
def platform_status():
    return manager.overview(PORT)


@app.post("/api/platforms")
def platform_action(body: dict):
    return manager.act(body, PORT)


@app.get("/api/settings")
def read_settings(group: str):
    return preferences.read(tasks.FOLDER.parent, group)


@contextlib.contextmanager
def exclusive():
    if not maintenance.acquire(blocking=False):
        raise ValueError("另一个操作正在进行，请稍后重试。")
    try:
        yield
    finally:
        maintenance.release()


@app.post("/api/settings")
def update_settings(body: dict):
    import backup
    from jobs_protocol import compute_lock

    home = tasks.FOLDER.parent
    with exclusive():
        with tasks.queue() as db:
            if db.execute("SELECT 1 FROM work WHERE state IN ('运行中','等待中') LIMIT 1").fetchone():
                raise ValueError("请等待两个资料库中的任务都结束后再修改设置或备份。")
        try:
            with compute_lock(tasks.FOLDER):
                if body.get("op") == "backup":
                    target = backup.snapshot(home, locked_desktop=True)
                    return dict(message="已完成备份并校验文件和数据库。", path=str(target))
                return preferences.save(home, body)
        except (OSError, RuntimeError, sqlite3.Error) as exc:
            raise ValueError("请检查是否有任务占用、磁盘空间或目录权限。") from exc


@app.get("/oauth/result")
def result(ok: int = 0):
    title = "已完成授权" if ok == 1 else "未完成授权"
    return HTMLResponse(f"""<!doctype html><html lang="zh-CN"><meta charset="utf-8">
    <meta name="viewport" content="width=device-width,initial-scale=1"><title>知映 · {title}</title>
    <body style="font:16px system-ui;background:#f6f8f7;color:#134a40;margin:15vh auto;text-align:center">
    <h1>{title}</h1><p>可关闭此页，回到知映「平台管理」查看结果。</p></body></html>""")


@app.get("/oauth/{code}")
def callback(code: str, req: Request):
    if code not in accounts.CODES:
        raise HTTPException(404)
    ok = 0
    try:
        params = {k: v for k, v in req.query_params.items() if len(req.query_params.getlist(k)) == 1}
        accounts.complete(code, params)
        ok = 1
    except ValueError:
        pass
    return RedirectResponse(f"/oauth/result?ok={ok}", status_code=303)


@app.get("/api/state")
def state(scope: str):
    with session(scope) as db:
        return overview(db, scope)


@app.get("/api/queue")
def queue_state(scope: str):
    try:
        return dict(jobs=tasks.jobs(scope), worker=tasks.health())
    except sqlite3.OperationalError:
        return dict(worker=dict(tasks.health(), delayed=True, status="队列忙，稍后刷新"))


@app.get("/api/cards")
def cards(scope: str):
    with session(scope) as db:
        from related import annotate

        return annotate(db, [dict(c, seal=seal(c)) for c in current(db)])


@app.get("/api/search")
def find(scope: str, q: str):
    with session(scope) as db:
        return [
            {k: v for k, v in r.items() if k != "canonical_uri"} for r in search(db, q[:160], None, 20)
        ]


@app.get("/api/task/{mid}")
def detail(scope: str, mid: int):
    with session(scope) as db:
        st = load(db, mid)
        summary = st.get("summary") if fresh(db, st) else None
        return dict(
            id=mid,
            target=st.get("target"),
            assessment=st.get("assessment"),
            downloaded=st.get("downloaded", 0),
            goal=st["goal"],
            mode=st["mode"],
            queries=st["queries"],
            started=st["started"],
            errors=st["errors"] + (latest_failure(db, mid) if st.get("summary") else []),
            state="证据已变" if st.get("summary") and not summary else st["state"],
            summary=summary,
            links=shortcuts(st["queries"]) if st["queries"] and st["mode"] == "web" else [],
            refs=[
                {k: r[k] for k in ("id", "source_id", "title", "body", "locator", "start_ms", "kind")}
                for r in get_rows(db, st["matches"])
            ],
            candidates=[
                dict(
                    title=c["title"],
                    url=c["url"],
                    provider=platform_label(c["provider"]),
                    learnable=tracks.supported(c["provider"]),
                    reason=c["reason"],
                    state=c["status"],
                    source=c.get("source"),
                )
                for c in st["candidates"]
                if link_ok(c["url"])
            ],
        )


@app.get("/api/source/{sid}")
def origin(scope: str, sid: int):
    with session(scope) as db:
        s = next((s for s in sources(db) if s["id"] == sid), None)
        if not s:
            raise ValueError("来源已失效。")
        s["items"] = list(
            map(
                dict,
                db.execute(
                    """SELECT a.id,a.kind,a.body,a.locator,a.start_ms,a.end_ms,a.extractor,
            a.fingerprint LIKE ? AS deep FROM active_segment a WHERE a.source_id=?
            ORDER BY a.start_ms,a.id""",
                    (ModelKeys.from_config(SETTINGS.models).deep + "-%", sid),
                ),
            )
        )
        clips = db.execute(
            "SELECT c.segment_id,c.mime FROM retained_clip c JOIN active_segment a ON a.id=c.segment_id WHERE a.source_id=?",
            (sid,),
        ).fetchall()
        s["clips"] = {r[0]: r[1] for r in clips}
        row = db.execute(
            "SELECT url,license,author FROM web_origin WHERE source_id=?", (sid,)
        ).fetchone()
        if row and link_ok(row["url"]):
            s["origin"] = dict(row)
        return s


@lru_cache(25)
def unchanged(p, mtime, size, digest):
    return fingerprint(p) == digest


@lru_cache(40)
def preview(p, mtime, kind):
    import cv2
    import numpy as np

    if kind == "图片":
        im = cv2.imdecode(np.fromfile(p, dtype=np.uint8), cv2.IMREAD_COLOR)
    else:
        cap = cv2.VideoCapture(str(p))
        try:
            cap.set(cv2.CAP_PROP_POS_FRAMES, int(cap.get(cv2.CAP_PROP_FRAME_COUNT) * 0.35))
            ok, im = cap.read()
        finally:
            cap.release()
    if im is None:
        raise HTTPException(404)
    ratio = min(1, 500 / max(im.shape[:2]))
    return cv2.imencode(".jpg", cv2.resize(im, None, fx=ratio, fy=ratio, interpolation=cv2.INTER_AREA))[
        1
    ].tobytes()


@app.get("/media/{scope}/{sid}/{part}")
def media(scope: str, sid: int, part: str):
    with session(scope) as db:
        if part.startswith(("sample-", "poster-")) and part[7:].isdigit():
            from evidence_media import fragment

            item = db.execute(
                """SELECT c.* FROM retained_clip c JOIN active_segment a ON a.id=c.segment_id
                WHERE a.source_id=? AND a.id=?""",
                (sid, int(part[7:])),
            ).fetchone()
            if not item:
                raise HTTPException(404)
            if part.startswith("poster-"):
                if not item["poster"]:
                    raise HTTPException(404)
                return Response(item["poster"], media_type="image/jpeg")
            src = fragment(media_cache.folder(scope == "demo", tasks.FOLDER.parent), item["name"])
            if not src.is_file() or fingerprint(src) != item["digest"]:
                raise HTTPException(404)
            return FileResponse(src, media_type=item["mime"])
        r = db.execute(
            "SELECT canonical_uri,independence_group FROM active_segment WHERE source_id=? LIMIT 1",
            (sid,),
        ).fetchone()
        if not r or media_type(r[0]) not in ("视频", "图片", "音频"):
            raise HTTPException(404)
    p = Path(unquote(urlsplit(r[0]).path).lstrip("/"))
    if not p.is_absolute() or not p.is_file():
        raise HTTPException(404)
    st = p.stat()
    if not unchanged(p, st.st_mtime_ns, st.st_size, r[1]):
        raise HTTPException(409)
    if part == "thumb" and media_type(r[0]) in ("图片", "视频"):
        return Response(preview(p, st.st_mtime_ns, media_type(r[0])), media_type="image/jpeg")
    if part != "play":
        raise HTTPException(404)
    return FileResponse(p, media_type="audio/webm" if p.suffix == ".weba" else None)


@app.post("/api/act")
def act(scope: str, body: dict):
    op = body.get("op")
    with exclusive(), session(scope) as db:
        if op == "stop":
            if any(x["state"] in ("运行中", "等待中") for k in ("mine", "demo") for x in tasks.jobs(k)):
                raise ValueError("仍有任务在处理或等待，请完成任务后再退出。")
            app.state.server.should_exit = True
            return dict(message="本地服务已关闭。")
        if op == "retention":
            media_cache.policy(db, body.get("id"), body.get("policy"))
            return dict(message="保留方式已更新")
        if op == "sweep":
            from jobs_protocol import compute_lock

            try:
                with compute_lock(tasks.FOLDER):
                    count = media_cache.sweep(db, scope == "demo", tasks.FOLDER.parent)
            except (RuntimeError, OSError) as exc:
                raise ValueError("请等待当前任务结束，再清理缓存。") from exc
            return dict(message=f"已释放 {count} 个缓存文件")
        if op == "pick":
            n = tasks.pick(scope, body.get("vision", True))
            return dict(message=f"{n} 项导入已加入队列" if n else "未选择文件")
        if op == "decide":
            if scope != "mine" and body["action"] == "share":
                raise ValueError("演示材料不对 Codex 开放。")
            decide(db, body["mid"], body["cid"], body["action"], body["seal"])
            return dict(message="已更新卡片")
        if op == "correct":
            text = body["text"].strip()
            reason = body["reason"].strip()
            if len(text) > 1800 or len(reason) > 500:
                raise ValueError("修订内容过长")
            correct(db, body["id"], text, reason)
            return dict(message="修订已记录，依赖旧证据的卡片已隐藏")
        if op == "attach":
            if any(j["task"] == body["mid"] and j["state"] == "运行中" for j in tasks.jobs(scope)):
                raise ValueError("请等任务结束后补充链接。")
            n = attach(db, body["mid"], body["links"])
            return dict(message=f"已添加 {n} 条去重候选")
        job = tasks.submit(
            db,
            scope,
            op,
            body.get("goal", ""),
            body.get("ids", []),
            body.get("refresh", False),
            body.get("url", ""),
            body.get("mode", "auto"),
        )
        return dict(message="已取消排队" if op == "cancel" else f"任务 {job} 已加入队列", job=job)


def main():
    import msvcrt
    import urllib.request

    global PORT, KEY
    demo = "--demo" in sys.argv

    def open_desk(k):
        url = f"http://127.0.0.1:{PORT}/#" + k + ("/demo" if demo else "/mine")
        if "--bili" in sys.argv:
            url += "/connections/bili"
        elif "--platforms" in sys.argv:
            url += "/connections"
        if "--headless" not in sys.argv:
            webbrowser.open(url)
        print("工作台已启动。保持窗口开启，按 Ctrl+C 关闭服务。", flush=True)

    (HOME / "data").mkdir(exist_ok=True, parents=True)
    lock = (HOME / "data/desktop.lock").open("a+b")
    lock.seek(0)
    try:
        msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
    except OSError:
        for attempt in range(30):
            if config.exists():
                break
            time.sleep(0.15)
        try:
            prev = json.loads(config.read_text())
            prevport = int(prev["port"])
            if 18136 <= prevport <= 18155:
                req = urllib.request.Request(
                    f"http://127.0.0.1:{prevport}/api/state?scope=mine",
                    headers={"X-Desk": prev["token"]},
                )
                with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(
                    req, timeout=3
                ) as r:
                    if "docs" in json.load(r):
                        PORT = prevport
                        open_desk(prev["token"])
                        return
        except Exception:
            pass
        raise RuntimeError("工作台正在启动或已运行，请稍候再试。")
    sock = socket.socket()
    if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
    for PORT in range(18136, 18156):
        try:
            sock.bind(("127.0.0.1", PORT))
            break
        except OSError:
            continue
    else:
        raise RuntimeError("没有空闲的工作台端口。")
    server = uvicorn.Server(
        uvicorn.Config(
            app,
            loop="asyncio:SelectorEventLoop",
            host="127.0.0.1",
            port=PORT,
            access_log=False,
            log_level="warning",
            proxy_headers=False,
        )
    )
    app.state.server = server

    def ready():
        while not server.started and not server.should_exit:
            time.sleep(0.12)
        if server.started:
            config.write_text(json.dumps({"port": PORT, "token": KEY, "pid": os.getpid()}))
            open_desk(KEY)

    threading.Thread(target=ready, daemon=True).start()
    try:
        server.run(sockets=[sock])
    finally:
        if config.exists() and json.loads(config.read_text()).get("pid") == os.getpid():
            config.unlink()
        sock.close()
        lock.close()


if __name__ == "__main__":
    main()
