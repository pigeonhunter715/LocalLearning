"""Offline data snapshot & non-destructive restore drill. Never overwrite a live store."""

from __future__ import annotations

import argparse
import contextlib
import datetime
import hashlib
import json
import shutil
import sqlite3
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DB_NAMES = ("library.db", "demo.db", "desk.db")


def digest(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def check_db(path):
    with contextlib.closing(
        sqlite3.connect(path.resolve().as_uri() + "?mode=ro&immutable=1", uri=True)
    ) as db:
        if (
            db.execute("PRAGMA integrity_check").fetchall() != [("ok",)]
            or db.execute("PRAGMA foreign_key_check").fetchone()
        ):
            raise ValueError(f"数据库完整性检查未通过 {path.name}")


def check(path):
    path = path.resolve()
    manifest = json.loads((path / "manifest.json").read_text(encoding="utf8"))
    if manifest.get("format") != 1 or not manifest.get("files"):
        raise ValueError("缺少有效备份清单")
    for name, expected in manifest["files"].items():
        p = (path / name).resolve()
        if (
            not p.is_relative_to(path)
            or p.relative_to(path).as_posix() != name
            or digest(p) != expected
        ):
            raise ValueError("备份校验失败 " + name)
        if p.suffix == ".db":
            check_db(p)
    return manifest


def snapshot(root=ROOT, *, locked_desktop=False):
    source = root / "data"
    if not locked_desktop and (source / "desktop-session.json").exists():
        raise RuntimeError("请退出工作台并等命令行任务完成后备份。")
    target = root / "backups" / datetime.datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    target.mkdir(parents=True)
    for name in DB_NAMES:
        dbfile = source / name
        if not dbfile.is_file():
            continue
        dst = target / "data" / name
        dst.parent.mkdir(exist_ok=True)
        with (
            contextlib.closing(
                sqlite3.connect(dbfile.resolve().as_uri() + "?mode=ro", uri=True)
            ) as live,
            contextlib.closing(sqlite3.connect(dst)) as out,
        ):
            live.backup(out)
        check_db(dst)
    for folder in [
        "data/online-media",
        "data/demo-media",
        "data/staging",
        "config",
        "samples",
        "reports",
    ]:
        for src in (root / folder).rglob("*"):
            if (
                not src.is_file()
                or src.is_symlink()
                or not src.resolve().is_relative_to(root.resolve())
            ):
                continue
            if src.suffix in {".part", ".tmp"} or ".local." in src.name:
                continue
            dst = target / src.relative_to(root)
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dst)
    files = {p.relative_to(target).as_posix(): digest(p) for p in target.rglob("*") if p.is_file()}
    (target / "manifest.json").write_text(
        json.dumps(dict(format=1, files=files), ensure_ascii=False, indent=2), encoding="utf8"
    )
    check(target)
    return target


def restore(src, dest):
    manifest = check(src)
    dest.mkdir(parents=True, exist_ok=False)
    for name in manifest["files"]:
        dst = dest / name
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src / name, dst)
    shutil.copy2(src / "manifest.json", dest / "manifest.json")
    check(dest)


def drill(src):
    with tempfile.TemporaryDirectory() as temp:
        dest = Path(temp) / "restore"
        restore(src, dest)
        print("已在临时目录还原并校验", len(check(dest)["files"]), "个文件")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="备份本机资料，默认同时做恢复演练。")
    parser.add_argument("--from", dest="src", type=Path)
    parser.add_argument("--restore-to", type=Path, help="只允许写入不存在的新目录")
    args = parser.parse_args()
    src = args.src or snapshot()
    print(src)
    if args.restore_to:
        restore(src, args.restore_to)
    else:
        drill(src)
