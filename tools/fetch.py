"""Parallel, resumable installer for the pinned default resources."""

import concurrent.futures
import os
import shutil
import sys
import threading
import time
import urllib.request as url

from deploy import check, install, root, rows

chunk = 32 * 1024**2
lock = threading.Lock()


def emit(*x):
    with lock:
        print(time.strftime("%H:%M:%S"), *x, flush=True)


def piece(i, lo, hi, name):
    meta = rows[i]
    for n in range(12):
        offset = name.stat().st_size if name.exists() else 0
        begin = lo + offset
        if begin == hi:
            return
        if begin > hi:
            raise ValueError(name)
        src = meta["url"]
        if i in [0, 1, 2] and n % 2 == 1:
            src = (
                "https://www.modelscope.cn/models/"
                + meta["repo"]
                + "/resolve/master/"
                + meta["filename"]
            )
        req = url.Request(
            src,
            headers={
                "User-Agent": "LocalLearning/1.0",
                "Range": f"bytes={begin}-{hi - 1}",
                "Accept-Encoding": "identity",
            },
        )
        try:
            with url.urlopen(req, timeout=35) as r:
                if r.status == 200 and begin == 0 and hi == meta["bytes"]:
                    pass
                elif (
                    r.status != 206
                    or r.headers.get("Content-Range") != f"bytes {begin}-{hi - 1}/{meta['bytes']}"
                ):
                    raise ValueError("range not supported " + str(r.headers.get("Content-Range")))
                with name.open("ab") as fd:
                    while begin < hi:
                        data = r.read(min(1024 * 128, hi - begin))
                        if not data:
                            break
                        fd.write(data)
                        begin += len(data)
            if begin == hi:
                return
        except Exception as e:
            emit("retry", i, lo, n, str(e)[:120])
            time.sleep(min(25, n + 1))
    raise IOError(name)


def finish(i):
    p = root / rows[i]["path"]
    if p.exists():
        return install(i)
    partial = p.with_suffix(p.suffix + ".part")
    folder = p.parent / (p.name + ".chunks")
    merge = p.parent / (p.name + ".assembling")
    with merge.open("wb") as out:
        for path in [partial] + sorted(folder.glob("*.block")):
            if path.exists():
                with path.open("rb") as f:
                    shutil.copyfileobj(f, out, 1024**2)
    if not check(merge, rows[i]):
        raise RuntimeError("Bad combined digest " + str(i))
    merge.rename(p)
    for path in [partial] + list(folder.glob("*.block")):
        if path.is_file():
            path.unlink()
    folder.rmdir()
    install(i)


def main():
    pending = {}
    issues = set()
    order = [5, 6, 3, 8, 7, 2, 4, 0, 1]
    if len(sys.argv) > 1:
        order = [int(k) for k in sys.argv[1:]]
    blocks = {}
    for i in order:
        m = rows[i]
        p = root / m["path"]
        p.parent.mkdir(parents=True, exist_ok=True)
        if p.exists():
            install(i)
            continue
        partial = p.with_suffix(p.suffix + ".part")
        folder = p.parent / (p.name + ".chunks")
        folder.mkdir(exist_ok=True)
        start = partial.stat().st_size if partial.exists() else 0
        blocks[i] = [
            (i, a, min(m["bytes"], a + chunk), folder / f"{a:012}.block")
            for a in range(start, m["bytes"], chunk)
        ]
        pending[i] = len(blocks[i])
        if pending[i] == 0:
            finish(i)
    jobs = []
    while any(blocks.values()):
        for i in blocks:
            if blocks[i]:
                jobs.append(blocks[i].pop(0))
    with concurrent.futures.ThreadPoolExecutor(int(os.environ.get("LL_CONNECTIONS", 10))) as pool:
        futures = {pool.submit(piece, *j): j[0] for j in jobs}
        for f in concurrent.futures.as_completed(futures):
            i = futures[f]
            pending[i] -= 1
            if f.exception():
                issues.add(i)
                emit(i, "ERROR", str(f.exception())[:140])
            else:
                emit("segment", i, "remaining", pending[i])
            if not pending[i] and i not in issues:
                try:
                    finish(i)
                except Exception as e:
                    issues.add(i)
                    emit(i, "error", str(e)[:140])
    if issues:
        sys.exit("failed " + str(issues))


if __name__ == "__main__":
    main()
