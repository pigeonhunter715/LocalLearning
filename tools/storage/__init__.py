"""Ordered SQLite migrations. No module here imports the UI or model runtime."""

import contextlib
import json
import sqlite3
from pathlib import Path

from settings import ROOT

HERE = Path(__file__).parent


@contextlib.contextmanager
def write(db):
    """A service may join a caller's transaction; the outermost caller commits."""
    if db.in_transaction:
        yield
        return
    with db:
        db.execute("BEGIN IMMEDIATE")
        yield


def repair_projects(db):
    """Recognize legacy misformatted project IDs without parsing Python literals."""
    for mid, raw in db.execute("SELECT mission_id,payload FROM study_record"):
        for n in (json.loads(raw).get("summary") or {}).get("notes", []):
            db.execute(
                "UPDATE claim SET project=? WHERE id=? AND project LIKE 'study:{%' AND statement=?",
                (f"study:{mid}", n.get("claim_id"), n["text"]),
            )
    db.execute("UPDATE claim SET state='retired' WHERE project LIKE 'study:{%' AND state='draft'")


LIBRARY = (
    ROOT / "design/schema.sql",
    HERE / "002_library.sql",
    HERE / "003_library.sql",
    HERE / "004_library.sql",
)
QUEUE = (HERE / "001_queue.sql",)


def migrate(db, scripts=LIBRARY):
    def version():
        v = db.execute("PRAGMA user_version").fetchone()[0]
        if v > len(scripts):
            raise RuntimeError(f"数据库版本 {v} 高于本程序支持的版本，请升级程序。")
        return v

    if version() == len(scripts):
        return
    with write(db):
        for i in range(version(), len(scripts)):
            # executescript() would commit halfway through the upgrade.
            sql = ""
            for line in scripts[i].read_text(encoding="utf-8-sig").splitlines(keepends=True):
                sql += line
                if sqlite3.complete_statement(sql):
                    db.execute(sql)
                    sql = ""
            if sql.strip():
                raise ValueError(f"迁移脚本未完整结束 {scripts[i].name}")
            if scripts[i].name == "002_library.sql":
                repair_projects(db)
            db.execute(f"PRAGMA user_version={i + 1}")
        if db.execute("PRAGMA foreign_key_check").fetchone():
            raise RuntimeError("迁移后发现无效外键，已撤销本次升级。")
