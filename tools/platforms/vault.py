"""Local provider preferences shared by the workbench, CLI and isolated workers.

Only current-user DPAPI ciphertext goes into the two credential columns. This database
is separate from user libraries, the queue and the backup allowlist.
"""

import contextlib
import json
import os
import sqlite3
import time
from pathlib import Path

from settings import HOME, SETTINGS

FIELDS = {"enabled", "automatic", "api_key", "account", "expires", "renewable", "generation"}


def path():
    return HOME / "data" / "platforms.local.db"


def protect(code, kind, value):
    try:
        import win32crypt

        return win32crypt.CryptProtectData(
            json.dumps(value).encode(), "Zhiying", f"zhiying/{code}/{kind}".encode(), None, None, 1
        )
    except Exception:
        raise ValueError("Windows 加密不可用，未保存凭据。") from None


def reveal(code, kind, blob):
    if not blob:
        return None
    try:
        import win32crypt

        raw = win32crypt.CryptUnprotectData(blob, f"zhiying/{code}/{kind}".encode(), None, None, 1)[1]
        return json.loads(raw)
    except Exception:
        raise ValueError("当前 Windows 用户无法读取凭据，请重新配置。") from None


@contextlib.contextmanager
def connection(file: Path, writing=False):
    if writing:
        file.parent.mkdir(parents=True, exist_ok=True)
    if file.is_symlink() or file.resolve() != file.absolute():
        raise ValueError("平台配置目录无效")
    try:
        with (
            contextlib.closing(
                sqlite3.connect(
                    file if writing else file.as_uri() + "?mode=ro", uri=not writing, timeout=3
                )
            ) as db,
            db,
        ):
            db.row_factory = sqlite3.Row
            if writing:
                db.execute("PRAGMA secure_delete=ON")
                db.execute("BEGIN IMMEDIATE")
                db.execute("""CREATE TABLE IF NOT EXISTS preference(
                    code TEXT PRIMARY KEY, enabled INTEGER NOT NULL DEFAULT 1, automatic INTEGER,
                    api_key BLOB, account BLOB, expires INTEGER DEFAULT 0,renewable INTEGER DEFAULT 0,
                    generation INTEGER NOT NULL DEFAULT 0)""")
            yield db
    except (sqlite3.Error, OSError):
        raise ValueError("无法读写本机平台配置，请检查目录权限和磁盘。") from None


def read(code):
    file = path()
    if file.exists():
        with connection(file) as db:
            row = db.execute("SELECT * FROM preference WHERE code=?", (code,)).fetchone()
            if row:
                return dict(row)
    return dict(
        enabled=1, automatic=None, api_key=None, account=None, expires=0, renewable=0, generation=0
    )


def save(code, *, expected=None, **changes):
    if not changes or not changes.keys() <= FIELDS:
        raise ValueError("无效的平台配置")
    with connection(path(), True) as db:
        db.execute("INSERT OR IGNORE INTO preference(code) VALUES(?)", (code,))
        if (
            expected is not None
            and db.execute("SELECT generation FROM preference WHERE code=?", (code,)).fetchone()[0]
            != expected
        ):
            raise ValueError("授权状态已变化，请刷新后重试。")
        fields = ",".join(k + "=?" for k in changes)
        db.execute("UPDATE preference SET " + fields + " WHERE code=?", (*changes.values(), code))


def allowed(code):
    if code.startswith("custom_"):
        return SETTINGS.search.allow_custom
    return code in SETTINGS.search.enabled


def active(code):
    if not allowed(code):
        return False
    if code.startswith("custom_"):
        row = read(code)
        return bool(row["enabled"] and row["automatic"] is not None)
    return bool(read(code)["enabled"])


def automatic(code, row):
    return (
        bool(row["automatic"])
        if row["automatic"] is not None
        else code != "bili" and not code.startswith("custom_")
    )


def key_source(row):
    if row["api_key"]:
        return "local"
    return "env" if os.environ.get("YOUTUBE_API_KEY", "").strip() else ""


def youtube_key(row):
    if row["api_key"]:
        return reveal("youtube", "key", row["api_key"])
    return os.environ.get("YOUTUBE_API_KEY", "").strip()


def can_search(code, row):
    if code == "youtube":
        return bool(
            key_source(row)
            or (row["account"] and (row["renewable"] or row["expires"] > time.time() + 60))
        )
    return True


def account_save(code, value, generation):
    save(
        code,
        expected=generation,
        account=protect(code, "oauth", value) if value else None,
        expires=value["expires"] if value else 0,
        renewable=bool(value and value.get("refresh_token")),
        generation=generation + 1,
    )
