import concurrent.futures
import hashlib
import json
import shutil
import sys
import tarfile
import time
import urllib.request as u
import zipfile
from pathlib import Path

root = Path(__file__).resolve().parents[1]
cfg = json.loads((root / "design/resources.json").read_text(encoding="utf-8-sig"))
rows = cfg["default_models"] + cfg["runtime"]


def check(p, row):
    if not p.exists() or p.stat().st_size != row["bytes"]:
        return False
    with p.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest() == row["sha256"]


def download(i):
    row = rows[i]
    p = root / row["path"]
    p.parent.mkdir(parents=True, exist_ok=True)
    if check(p, row):
        return p
    if p.exists():
        raise ValueError(f"Check existing file {p}")
    tmp = p.with_suffix(p.suffix + ".part")
    for n in range(5):
        try:
            start = tmp.stat().st_size if tmp.exists() else 0
            if start < row["bytes"]:
                print("download", i, p.name, start, flush=True)
                req = u.Request(
                    row["url"],
                    headers={"User-Agent": "LocalLearning/1.0", "Range": f"bytes={start}-"}
                    if start
                    else {"User-Agent": "LocalLearning/1.0"},
                )
                with u.urlopen(req, timeout=50) as resp:
                    if resp.status == 206 and not resp.headers["content-range"].startswith(
                        f"bytes {start}-"
                    ):
                        raise ValueError("Unexpected range")
                    with tmp.open("ab" if resp.status == 206 else "wb") as f:
                        shutil.copyfileobj(resp, f, 1024 * 512)
            if check(tmp, row):
                tmp.rename(p)
                print("verified", i, p.name, flush=True)
                return p
            if tmp.stat().st_size >= row["bytes"]:
                raise RuntimeError("invalid hash")
        except (OSError, ValueError) as e:
            print(i, type(e).__name__, str(e)[:100], flush=True)
            time.sleep(2 + n)
    raise RuntimeError("incomplete " + p.name)


def install(i):
    p = download(i)
    if p.suffix == ".zip":
        with zipfile.ZipFile(p) as z:
            for f in z.infolist():
                if f.is_dir():
                    continue
                dest = p.parent / "bin" / Path(f.filename).name
                dest.parent.mkdir(exist_ok=True)
                if not dest.exists() or dest.stat().st_size != f.file_size:
                    with dest.open("wb") as out, z.open(f) as inp:
                        shutil.copyfileobj(inp, out, 1024 * 1024)
    elif p.name.endswith("tar.bz2"):
        dest = p.parent / p.name.removesuffix(".tar.bz2")
        if not (dest / ".complete").exists():
            with tarfile.open(p, mode="r|bz2") as t:
                for f in t:
                    if f.isfile() and (p.parent / f.name).resolve().is_relative_to(dest.resolve()):
                        t.extract(f, p.parent, filter="data")
            (dest / ".complete").touch()
    print("ready", i, flush=True)


if __name__ == "__main__":
    tasks = list(map(int, sys.argv[1:])) or [0, 8, 4, 2, 1, 7, 3, 5, 6]
    failed = []
    with concurrent.futures.ThreadPoolExecutor(5) as pool:
        for f in concurrent.futures.as_completed([pool.submit(install, i) for i in tasks]):
            if f.exception():
                print(f.exception(), flush=True)
                failed.append(f)
    sys.exit(1 if failed else 0)
