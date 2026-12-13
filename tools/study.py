"""Persistent, bounded learning tasks. Only a deliberate online command can initiate discovery."""

import hashlib
import json
import re
import subprocess
import time
from types import SimpleNamespace

import chapters
from discovery import CAP, clean, discover
from jobs_protocol import emit
from library import fresh, terms
from platforms import ALL, capabilities, label, media_for
from settings import HOME, SETTINGS
from storage import migrate as init
from storage import write
from synthesis import archive_notes, choose, distill, get_rows, plan, snapshot

VERSION = "study-6"


def profile():
    return hashlib.sha256(
        json.dumps(
            [capabilities(), vars(SETTINGS.search), vars(SETTINGS.models), vars(SETTINGS.chapters)],
            sort_keys=True,
        ).encode()
    ).hexdigest()


def create(db, goal, mode, video, local_ids=None, long_only=False, target=None, smart=False):
    init(db)
    goal = clean(goal, 180)
    if not goal:
        raise ValueError("请填写学习主题")
    if (
        mode == "web"
        and not target
        and (re.search(r"://|[\\/]|@|(?:\d[ -]?){9}|sk-[\w-]{10,}", goal, re.I))
    ):
        raise ValueError("请用公开主题词检索，不要填写路径、账号、网址或长数字。")
    st = dict(
        goal=goal,
        target=target,
        smart=smart,
        mode=mode,
        version=VERSION,
        profile=profile(),
        video=video,
        long_only=long_only,
        local_ids=local_ids,
        candidates=[],
        errors=[],
        started=time.strftime("%Y-%m-%d %H:%M:%S"),
        sources=[],
        downloaded=0,
        queries=[],
        matches=[],
    )
    with write(db):
        st["id"] = db.execute(
            "INSERT INTO mission(goal,project,config_json) VALUES(?,?,?)",
            (goal, "learning", json.dumps(dict(mode=mode, video=video, cap=CAP, cloud=False))),
        ).lastrowid
        save(db, st, "待处理")
    return st


def begin_attempt(db, st):
    with write(db):
        row = db.execute("SELECT payload FROM study_record WHERE mission_id=?", (st["id"],)).fetchone()
        if row is None:
            raise ValueError("任务不存在")
        st["_has_published"] = bool(json.loads(row[0]).get("summary"))
        st["_run"] = db.execute(
            """INSERT INTO study_run(mission_id,state,payload)
            VALUES(?,'准备中',?)""",
            (st["id"], row[0]),
        ).lastrowid


def save(db, st, state):
    st["state"] = state
    if st.get("_run"):
        emit("progress", task=st["id"], phase=state)
    body = json.dumps({k: v for k, v in st.items() if not k.startswith("_")}, ensure_ascii=False)
    with write(db):
        if st.get("_run"):
            changed = db.execute(
                """UPDATE study_run SET state=?,payload=?,updated_at=CURRENT_TIMESTAMP
                WHERE id=? AND id=(SELECT max(id) FROM study_run WHERE mission_id=?)""",
                (state, body, st["_run"], st["id"]),
            ).rowcount
            if not changed:
                raise RuntimeError("任务已有更新的运行记录，旧进度不会覆盖它。")
            if st["_has_published"] and not st.get("summary"):
                return
        db.execute(
            """INSERT INTO study_record(mission_id,state,payload) VALUES(?,?,?)
          ON CONFLICT(mission_id) DO UPDATE SET state=excluded.state,payload=excluded.payload,updated_at=CURRENT_TIMESTAMP""",
            (st["id"], state, body),
        )


def latest_failure(db, mid):
    row = db.execute(
        "SELECT state,payload FROM study_run WHERE mission_id=? ORDER BY id DESC LIMIT 1", (mid,)
    ).fetchone()
    if not row or row[0] not in ("可重试", "缺少证据"):
        return []
    return ["最近一次处理未完成，当前保留上一版结果。", *json.loads(row[1]).get("errors", [])[-2:]]


def load(db, mid):
    init(db)
    row = db.execute("SELECT payload FROM study_record WHERE mission_id=?", (mid,)).fetchone()
    if not row:
        raise ValueError("未找到该任务")
    return json.loads(row[0])


def history(db):
    init(db)
    for r in db.execute("SELECT payload FROM study_record ORDER BY mission_id DESC LIMIT 30"):
        x = json.loads(r[0])
        state = x["state"]
        if x.get("summary") and not fresh(db, x):
            state = "证据已变 · 待重新归纳"
        print(f"#{x['id']}  {x['started']}  {state}  {x['goal']}")


def abstract_parts(body):
    rest = body.strip()
    while rest:
        if len(rest) <= 355:
            yield rest
            return
        stop = rest.rfind(". ", 190, 355)
        if stop != -1:
            stop += 1
        else:
            stop = rest.rfind(" ", 230, 355)
        if stop <= 0:
            stop = 350
        yield rest[:stop].strip()
        rest = rest[stop:].strip()


def remember(db, c, access, body=""):
    group = c.get("author") or c["url"]
    rev = hashlib.sha256((c["url"] + access + body).encode()).hexdigest()
    if access == "excerpt":
        target = db.execute(
            "SELECT id,access,superseded FROM source WHERE canonical_uri=? AND revision=?",
            (c["url"], rev),
        ).fetchone()
        if target and target["access"] == "revoked" and not target["superseded"]:
            return None
        db.execute(
            "UPDATE source SET access='revoked',superseded=1 WHERE canonical_uri=? AND revision!=? AND access='excerpt'",
            (c["url"], rev),
        )
        if target and target["superseded"]:
            db.execute("UPDATE source SET access='excerpt',superseded=0 WHERE id=?", (target["id"],))
    db.execute(
        """INSERT OR IGNORE INTO source(canonical_uri,revision,title,independence_group,access,policy_note)
        VALUES(?,?,?,?,?,?)""",
        (
            c["url"],
            rev,
            c["title"],
            group,
            access,
            f"{label(c['provider'])} · {c['license']} · {c['author']}",
        ),
    )
    sid = db.execute(
        "SELECT id,access FROM source WHERE canonical_uri=? AND revision=?", (c["url"], rev)
    ).fetchone()
    if sid["access"] == "revoked":
        return None
    if access == "excerpt":
        for j, s in enumerate(abstract_parts(body), 1):
            db.execute(
                """INSERT OR IGNORE INTO segment(source_id,kind,locator,body,terms,extractor,fingerprint)
               VALUES(?,?,?,?,?,?,?)""",
                (sid["id"], "passage", f"公开摘要 · 第{j}段", s, terms(s), "openalex-abstract", str(j)),
            )
    return sid["id"]


def announce(db, st, c, sid):
    if not sid:
        return
    db.execute(
        "INSERT OR REPLACE INTO candidate(mission_id,source_id,score,reason) VALUES(?,?,?,?)",
        (st["id"], sid, c["score"], c["reason"]),
    )
    if c.get("status") in ("已读摘要", "已分析视频", "已读字幕", "已读音频", "已读视频"):
        db.execute(
            "INSERT OR REPLACE INTO web_origin VALUES (?,?,?,?,?,?)",
            (sid, c["provider"], c["url"], c["title"], c["author"], c["license"]),
        )
        if sid not in st["sources"]:
            st["sources"].append(sid)


def record_candidates(db, st, items):
    papers = 0
    with db:
        for c in items:
            body = c.pop("abstract", "")
            c["status"] = "仅线索"
            keep = bool(
                c["provider"] in ALL
                and ALL[c["provider"]].abstracts
                and body
                and c["match"] >= 0.50
                and papers < 2
                and c["license"] in ("CC BY", "CC0")
            )
            sid = remember(db, c, "excerpt" if keep else "link", body if keep else "")
            if keep and sid:
                papers += 1
                c.update(status="已读摘要", source=sid)
            if not sid:
                c["status"] = "来源已撤销"
            announce(db, st, c, sid)
    st["candidates"] = items


def select_clip(st):
    choices = []
    for c in [
        a
        for a in st["candidates"]
        if media_for(a["provider"])
        and a["license"]
        and a["match"] >= 0.60
        and a["status"] != "来源已撤销"
    ][:5]:
        try:
            c["long_only"] = st.get("long_only", False)
            f = media_for(c["provider"]).inspect(c)
            if f and (not c["long_only"] or f["duration"] > SETTINGS.chapters.seconds):
                c["file"] = f
                choices.append(c)
            else:
                c["status"] = "无符合限制的 MP4"
        except Exception as e:
            c["status"] = "元数据获取失败"
            st["errors"].append(clean(e, 95))
    if not choices:
        return None
    return min(choices, key=lambda c: (-c["match"], c["file"]["size"]))


def import_clip(db, st, demo):
    folder = HOME / "data" / ("demo-media" if demo else "online-media")
    c = next((r for r in st["candidates"] if r.get("selected")), None)
    if not c:
        c = select_clip(st)
        if not c:
            st["errors"].append("没有找到主题、授权、格式、大小和时长均合适的视频。")
            return
        c["selected"] = True
        save(db, st, "待下载")
    if c.get("source") and c.get("status") == "已分析视频":
        return
    media = media_for(c["provider"])
    if not media:
        raise ValueError("此平台未启用媒体处理。")
    print(f"获取候选视频 · {c['title']} · {c['file']['size'] / 1e6:.2f} MB", flush=True)
    import media_cache

    cached = media.cached(c, folder)
    c["managed"] = not cached
    if not cached:
        folder = media_cache.folder(demo)
        cached = media.cached(c, folder)
        if cached:
            media_cache.reuse(db, cached)
    speech = []
    path = cached
    if not cached:
        if media.progressive:
            from pipeline import Speech
            from timeline import probe

            with Speech(round(c["file"]["duration"] * 1000)) as pipe:
                path = media.progressive(c, folder, pipe.feed)
            speech = pipe.verified(probe(path)[1])
        else:
            path = media.fetch(c, folder)
        media_cache.register(db, path, "video", c["url"])
        st["downloaded"] += c["file"]["size"]
    c["status"] = "待分析"
    save(db, st, "分析视频")
    from ingestion import ingest

    ingest(
        db,
        path,
        SimpleNamespace(
            skip_audio=False,
            ocr=False,
            vision=True,
            groups=4,
            device="auto",
            demo=demo,
            precomputed=speech,
        ),
    )
    row = db.execute(
        """SELECT a.source_id FROM active_segment a WHERE a.canonical_uri=? AND a.kind='frames' LIMIT 1""",
        (path.as_uri(),),
    ).fetchone()
    if not row:
        raise ValueError("没有获得有效的画面证据")
    sid = row[0]
    if c.get("managed"):
        media_cache.bind(db, path, sid)
    c.update(status="已分析视频", source=sid)
    with db:
        db.execute(
            "UPDATE source SET title=?,policy_note=? WHERE id=?",
            (c["title"], c["url"] + " · " + c["license"] + " · " + c["author"], sid),
        )
        announce(db, st, c, sid)
    print("视频证据已入库 · 来源", sid)


def execute(db, st, demo=False, redo=False):
    from study_report import render

    emit("progress", task=st["id"], phase="准备中")
    print(f"学习任务 #{st['id']} · {st['goal']}", flush=True)
    if fresh(db, st) and not redo:
        print("复用已生成的笔记")
        return render(db, st, demo)
    begin_attempt(db, st)
    st["summary"] = None

    def report():
        old = st.pop("_has_published", False)
        st.pop("_run", None)
        if old and not st.get("summary"):
            prior = load(db, st["id"])
            print("本次未发布，已保留上次成功结果。", flush=True)
            return render(db, prior, demo)
        return render(db, st, demo)

    try:
        if st.get("target"):
            from direct import acquire

            if not acquire(db, st, demo, save, announce):
                return report()
            sources = st["sources"]
        elif st["mode"] == "web":
            if not st["queries"]:
                save(db, st, "制定计划")
                st["queries"], st["focus"], st["planner"] = plan(st["goal"])
            if not st["candidates"]:
                print("公开检索词 · " + " / ".join(st["queries"]), flush=True)
                save(db, st, "联网检索")
                rows, errors = discover(st["queries"])
                st["errors"] = errors
                record_candidates(db, st, rows)
                save(db, st, "候选已保存")
                print("去重后候选", len(rows), "· 已读摘要", len(st["sources"]), flush=True)
            if st["video"]:
                try:
                    if st.get("smart"):
                        from direct import smart_clip

                        smart_clip(db, st, demo, save, announce)
                    else:
                        import_clip(db, st, demo)
                except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as e:
                    st["errors"].append("视频尚未分析 · " + clean(e, 180))
                    for x in st["candidates"]:
                        if x.get("selected"):
                            x["status"] = "待重试"
            for clip in [
                c for c in st["candidates"] if c.get("selected") and c["status"] == "已分析视频"
            ]:
                try:
                    if chapters.duration(db, clip["source"]) > chapters.SPAN:
                        # The import sampled each chapter. Keep whole-file scene detection optional.
                        continue
                    from visual_evidence import focused

                    media = media_for(clip["provider"])
                    folder = HOME / "data" / ("demo-media" if demo else "online-media")
                    if clip.get("managed"):
                        folder = folder / "managed"
                    path = media.cached(clip, folder) if media else None
                    if not path:
                        raise ValueError("原片不存在或内容已变")
                    save(db, st, "按目标复看")
                    focused(db, clip["source"], path, st["goal"])
                    from deep import scan

                    save(db, st, "镜头深读")
                    scan(db, clip["source"])
                except (ValueError, RuntimeError, MemoryError, OSError) as e:
                    st["errors"].append("复看未完成 · " + clean(e, 140))
            save(db, st, "筛选证据")
            sources = st["sources"]
        else:
            print("本地归纳，未联网", flush=True)
            for sid in st.get("local_ids") or []:
                if not db.execute("SELECT 1 FROM active_segment WHERE source_id=?", (sid,)).fetchone():
                    raise ValueError(
                        f"来源 {sid} 已失效。请在工作台重新选择当前版本，新建本地归纳任务。"
                    )
            sources = st.get("local_ids")
        sections = chapters.plan(db, st["goal"], sources)
        rows = (
            [r for *_, chunk in sections for r in chunk]
            if sections
            else choose(db, st["goal"], sources)
        )
        st["matches"] = [x["id"] for x in rows]
        if not rows:
            save(db, st, "缺少证据")
            return report()
        st["fingerprint"] = snapshot(rows)
        save(db, st, "本地归纳")
        print("供归纳的证据", len(rows), flush=True)
        notes = (
            chapters.build(db, st, sections, save)
            if sections
            else distill(st["goal"], rows, st.get("focus", ""))
        )
        with write(db):
            st["summary"] = archive_notes(db, st["id"], notes, rows)
            db.execute("DELETE FROM chapter_cache WHERE mission_id=?", (st["id"],))
            alert = any(p["relation"] == "疑似冲突" for p in notes.get("checks", []))
            save(
                db,
                st,
                "视频待重试"
                if any(c["status"] == "待重试" for c in st["candidates"])
                else (
                    "存在冲突待核"
                    if alert
                    else "部分章节缺少证据"
                    if notes.get("missing")
                    else "草稿完成"
                ),
            )
    except (
        OSError,
        ValueError,
        RuntimeError,
        MemoryError,
        KeyError,
        TypeError,
        subprocess.SubprocessError,
    ) as e:
        st["summary"] = None
        st["errors"].append(clean(str(e), 180))
        save(db, st, "可重试")
    if st.get("summary"):
        import evidence_media
        import media_cache

        try:
            emit("progress", task=st["id"], phase="保留引用片段并检查缓存")
            evidence_media.preserve(db, st, demo)
            media_cache.sweep(db, demo)
        except (ValueError, OSError, RuntimeError, subprocess.SubprocessError) as e:
            st["errors"].append("笔记已发布，缓存维护未完成 · " + clean(str(e), 90))
            save(db, st, st["state"])
    return report()


def cards(db, query):
    init(db)
    hits = 0
    q = clean(query, 130).casefold()
    from verification import current

    for card in current(db):
        goal = db.execute("SELECT goal FROM mission WHERE id=?", (card["task"],)).fetchone()[0]
        if q not in (goal + " " + card["text"]).casefold():
            continue
        label = {"draft": "草稿", "contested": "待核对", "reviewed": "已复核"}[card["state"]]
        print(f"任务 #{card['task']} · {label} · {card['text']}")
        for item in get_rows(db, [r["id"] for r in card["evidence"]]):
            print(f"  [{item['id']}] {item['title']} · {item['locator']}")
        hits += 1
        if hits >= 20:
            return
    if not hits:
        print("未找到匹配的有效笔记。")


def attach(db, mid, lines):
    from discovery import platform_link

    st = load(db, mid)
    if st["mode"] != "web" or st.get("target"):
        raise ValueError("仅可向联网任务补充候选。")
    known = {x["url"] for x in st["candidates"]}
    items = []
    for line in lines.splitlines():
        if not line.strip():
            continue
        c = platform_link(line)
        if c["url"] not in known:
            items.append(c)
            known.add(c["url"])
    if len(items) > 20 or len(items) + len(st["candidates"]) > 100:
        raise ValueError("一次最多补充 20 条，每个任务最多 100 条候选。")
    with db:
        db.execute("BEGIN IMMEDIATE")
        record = db.execute("SELECT payload FROM study_record WHERE mission_id=?", (mid,)).fetchone()
        if not record or json.loads(record[0]) != st:
            raise ValueError("任务已变化，请刷新后操作。")
        for c in items:
            announce(db, st, c, remember(db, c, "link"))
        st["candidates"].extend(items)
        save(db, st, st["state"])
    return len(items)


def cached(db, goal, video, long_only=False, smart=False):
    init(db)
    sql = """SELECT r.payload FROM study_record r JOIN mission m ON m.id=r.mission_id
       WHERE m.goal=? AND r.state IN ('草稿完成','存在冲突待核') AND m.created_at>=datetime('now','-1 day')
       ORDER BY r.mission_id DESC"""
    for record in db.execute(sql, (clean(goal, 180),)):
        prev = json.loads(record[0])
        if (
            prev.get("target")
            or prev.get("version") != VERSION
            or prev.get("profile") != profile()
            or prev["mode"] != "web"
            or prev["video"] != video
            or prev.get("long_only", False) != long_only
            or prev.get("smart", False) != smart
        ):
            continue
        if fresh(db, prev) and (
            not video or any(c.get("status") == "已分析视频" for c in prev["candidates"])
        ):
            return prev
    return None


def dispatch(db, args):
    from study_report import render

    if args.action == "history":
        return history(db)
    if args.action == "cards":
        return cards(db, args.query)
    if args.action == "link":
        from direct import parse_link

        c = parse_link(args.url)
        st = create(db, args.goal, "web", True, target=dict(url=c["url"], mode=args.mode))
        out = execute(db, st, args.demo)
    elif args.action in ("retry", "report"):
        st = load(db, args.task)
        if args.action == "report":
            out = render(db, st, args.demo)
        else:
            st["errors"] = []
            out = execute(db, st, args.demo, redo=True)
    else:
        online = args.action == "study"
        long_only = online and args.long_video
        smart = online and getattr(args, "smart", False)
        video = online and (args.video or long_only or smart)
        prev = cached(db, args.goal, video, long_only, smart) if online and not args.refresh else None
        st = prev or create(
            db,
            args.goal,
            "web" if online else "local",
            video,
            None if online else args.sources,
            long_only=long_only,
            smart=smart,
        )
        out = execute(db, st, args.demo)
    print(f"#{st['id']} · {st['state']} · {out}")
    for e in st["errors"][-3:]:
        print("提示 ·", e)
    if not st.get("summary") and args.action != "report" and st["state"] != "预判完成":
        print("本次没有生成笔记，已有候选与证据已保留。")
    emit("done", task=st["id"], phase=st["state"])
