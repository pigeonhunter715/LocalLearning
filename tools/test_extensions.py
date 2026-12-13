"""Contracts for future search providers, configuration, migration and catalog growth."""

import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

import desk
import discovery
import platforms
import settings
import study
from library import connect, get_rows, snapshot, store
from platforms import Platform
from storage import migrate


class Extensions(unittest.TestCase):
    def test_new_provider_does_not_acquire_evidence_or_media_implicitly(self):
        def search(query):
            return [
                dict(
                    provider="fixture",
                    key="1",
                    title=query,
                    url="https://example.org/video",
                    abstract="Cannot trust unadvertised capability",
                    license="CC0",
                    source=9,
                    selected=True,
                    status="已分析视频",
                )
            ]

        adapter = Platform("fixture", "示例", search=search)
        with (
            patch.dict(platforms.ALL, fixture=adapter),
            patch.dict(platforms.LABELS, fixture=adapter.name),
            patch.object(settings.SETTINGS.search, "enabled", ["fixture"]),
        ):
            items, errors = discovery.discover(["video title"])
            self.assertFalse(errors)
            self.assertEqual(len(items), 1)
            self.assertNotIn("source", items[0])
            self.assertNotIn("selected", items[0])
            with closing(connect(":memory:")) as db:
                st = study.create(db, "test", "web", True)
                study.record_candidates(db, st, items)
                self.assertEqual(st["sources"], [])
                self.assertIsNone(study.select_clip(st))
                self.assertEqual(db.execute("SELECT count(*) FROM active_segment").fetchone()[0], 0)

    def test_provider_failures_are_isolated(self):
        def fail(query):
            raise TimeoutError("fixture")

        def match(query):
            return [dict(provider="ok", key="1", title=query, url="https://example.org/item")]

        with patch.object(
            discovery,
            "enabled",
            return_value=[Platform("bad", "bad", search=fail), Platform("ok", "ok", search=match)],
        ):
            rows, errors = discovery.discover(["sample"])
            self.assertEqual(len(rows), 1)
            self.assertIn("fixture", errors[0])

    def test_duplicate_rejected(self):
        p = Platform("one", "One")
        with self.assertRaises(ValueError):
            platforms.registry([p, p])

    def test_invalid_setting_rejected(self):
        with tempfile.TemporaryDirectory() as td:
            dst = Path(td)
            (dst / "runtime.toml").write_bytes((settings.ROOT / "config/runtime.toml").read_bytes())
            override = dst / "runtime.local.toml"
            for content in [
                "[queue]\nmisspelt=2",
                "[models]\nembedding_dims=-1",
                '[queue]\njob_timeout="infinite"',
            ]:
                override.write_text(content)
                with self.assertRaises(ValueError):
                    settings.load(dst)

    def test_v1_upgrade_is_repeatable(self):
        with closing(sqlite3.connect(":memory:")) as db:
            db.executescript((settings.ROOT / "design/schema.sql").read_text(encoding="utf-8-sig"))
            db.execute("INSERT INTO mission(goal,project,config_json) VALUES('old','study','{}')")
            db.commit()
            migrate(db)
            migrate(db)
            self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], 2)
            self.assertEqual(db.execute("SELECT goal FROM mission").fetchone()[0], "old")
            self.assertEqual(db.execute("PRAGMA foreign_key_check").fetchall(), [])

    def test_overview_is_batched_and_stale_entries_hidden(self):
        with closing(connect(":memory:")) as db, patch.object(desk.tasks, "jobs", return_value=[]):
            sid = store(
                db, Path("test.txt"), [("passage", "x", None, None, "text", "utf8")], "sample", "test"
            )[0]
            rows = get_rows(db, [1])
            for i in range(32):
                state = study.create(db, "goal", "local", False, [sid])
                notes = dict(notes=[dict(text="text", ids=[1])], model="test")
                state.update(
                    matches=[1],
                    fingerprint=snapshot(rows),
                    summary=study.archive_notes(db, state["id"], notes, rows),
                )
                study.save(db, state, "草稿完成")
            calls = []
            db.set_trace_callback(calls.append)
            data = desk.overview(db, "mine")
            db.set_trace_callback(None)
            self.assertEqual(data["cards"], 32)
            self.assertLessEqual(len(calls), 8)
            db.execute("UPDATE segment SET body='changed'")
            self.assertEqual(desk.overview(db, "mine")["cards"], 0)


if __name__ == "__main__":
    unittest.main()
