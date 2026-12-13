import json
import os
import re
import sqlite3
import statistics
import sys
import time
from pathlib import Path

import numpy as np
from inference import ROOT, Worker, available, vram

os.chdir(ROOT)


def save(name, d):
    p = Path("reports") / (name + ".json")
    part = p.with_suffix(".tmp")
    part.write_text(json.dumps(d, ensure_ascii=False, indent=2), encoding="utf-8")
    part.replace(p)


def retriever():
    rows = [
        v.split("|")
        for v in Path("samples/search.txt").read_text(encoding="utf-8-sig").splitlines()
        if v.strip()
    ]
    from library import keyword, rank_candidates, terms

    db = sqlite3.connect(":memory:")
    db.execute("create virtual table ft using fts5(terms)")
    db.executemany(
        "insert into ft(rowid,terms) values(?,?)", [(i + 1, terms(r[0])) for i, r in enumerate(rows)]
    )
    with Worker("emb") as m:
        start = time.perf_counter()
        corpus = m.embed([a for a, b in rows])
        write_time = time.perf_counter() - start
        queries = []
        times = []
        for a, q in rows:
            t = time.perf_counter()
            queries.append(m.embed([q], True)[0])
            times.append(time.perf_counter() - t)
        scores = np.asarray(queries) @ corpus.T
        ranks = []
        for i, (a, q) in enumerate(rows):
            f = [
                v[0] - 1
                for v in db.execute(
                    "select rowid from ft where ft match ? order by bm25(ft) limit 30", (keyword(q),)
                )
            ]
            d = list(map(int, np.argsort(-scores[i])[:30]))
            rr = {k: sum(1 / (61 + lst.index(k)) for lst in (f, d) if k in lst) for k in set(d + f)}
            h = sorted(rr, key=rr.get, reverse=True)

            def rank(x):
                return x.index(i) + 1 if i in x else None

            ranks.append(
                dict(
                    query=q,
                    dense=rank(d),
                    keyword=rank(f),
                    hybrid=rank(h),
                    selected=rank(rank_candidates(f, d)),
                    best=rows[d[0]][0],
                    score=round(float(scores[i, d[0]]), 4),
                )
            )
        bench = {
            k: {"top1": sum(r[k] == 1 for r in ranks), "top5": sum((r[k] or 999) <= 5 for r in ranks)}
            for k in ("dense", "keyword", "hybrid", "selected")
        }
        rep = dict(
            queries=len(rows),
            benchmark=bench,
            dimensions=corpus.shape[1],
            device=m.device,
            load_s=m.load_s,
            encode_s=round(write_time, 3),
            p50_query_s=round(statistics.median(times), 4),
            peak_MiB=m.peak(),
        )
        print(rep)
        save("embedding", dict(**rep, items=ranks))


def vision(device, number):
    data = json.loads(Path("samples/directions.json").read_text(encoding="utf-8-sig"))[
        int(os.environ.get("TEST_START", "0")) :
    ][:number]
    v0 = vram()
    ram0 = available()
    with Worker("vision", device) as m:
        rep = dict(
            device=m.device, free_vram_before=v0, free_ram_before=ram0, load_s=m.load_s, items=[]
        )
        prompt = "These three frames are in chronological order. Which way did the red shape move in the image? Reply with exactly one English word: left, right, up, or down."
        for i, v in enumerate(data):
            if i and available() < 620:
                print("Paused due to low memory")
                break
            t = time.perf_counter()
            pred = m.ask(prompt, v["frames"], limit=12)
            sec = round(time.perf_counter() - t, 3)
            hit = bool(re.fullmatch(v["expected"], pred.strip(" .!\n").lower()))
            rep["items"].append(
                dict(expected=v["expected"], prediction=pred, correct=hit, seconds=sec, usage=m.usage)
            )
            print(i, pred, sec, hit, flush=True)
            rep.update(
                correct=sum(r["correct"] for r in rep["items"]),
                total=i + 1,
                peak_MiB=m.peak(),
                free_vram_after=vram() if i in [0, number - 1] else rep.get("free_vram_after"),
                median_s=round(statistics.median(r["seconds"] for r in rep["items"]), 3),
            )
            save("vision", rep)
        t = time.perf_counter()
        rep["summary"] = m.ask(
            "只基于下文写一句话，指出条件和结果，不补充新信息。材料：图书馆从周一到周五开放。借阅者一次最多可借五本书，逾期三天后暂停借阅。问题：什么情况会导致暂停借阅？",
            limit=64,
        )
        rep["summary_s"] = round(time.perf_counter() - t, 3)
        rep["summary_usage"] = m.usage
        rep["summary_timings"] = m.timings
        save("vision", rep)
        print({k: v for k, v in rep.items() if k != "items"})


if __name__ == "__main__":
    if sys.argv[1] == "emb":
        retriever()
    else:
        vision(
            sys.argv[2] if len(sys.argv) > 2 else "auto", int(sys.argv[3]) if len(sys.argv) > 3 else 30
        )
