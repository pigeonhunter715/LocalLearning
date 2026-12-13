"""Regression cases from the reliability review, all in temporary stores."""

import sqlite3
import sys
import threading
import unittest
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

import backup
import ingestion
import numpy as np
import study
import study_report
import synthesis
import verification as v
from jobs_protocol import compute_lock, parse_event, supervise
from library import ROOT, connect, correct, snapshot, store, vectorize
from storage import migrate


class Integrity(unittest.TestCase):
    def setUp(self):
        self.db = connect(":memory:")
        self.addCleanup(self.db.close)
        self.dst = TemporaryDirectory()
        self.addCleanup(self.dst.cleanup)
        self.home = Path(self.dst.name)

    def material(self, txt):
        return store(
            self.db,
            self.home / "paper.txt",
            [("passage", "第一段", None, None, txt, "utf8")],
            txt,
            "test",
        )[0]

    def publish(self):
        db = self.db
        sid = self.material("first")
        st = study.create(db, "local test", "local", False, [sid])
        rows = synthesis.choose(db, st["goal"], [sid])
        notes = dict(notes=[dict(text="first", ids=[rows[0]["id"]])], model="fixture")
        st.update(
            summary=synthesis.archive_notes(db, st["id"], notes, rows),
            matches=[rows[0]["id"]],
            fingerprint=snapshot(rows),
        )
        study.save(db, st, "草稿完成")
        card = next(v.current(db))
        for action in ("reviewed", "share"):
            v.decide(db, st["id"], card["id"], action, v.seal(card))
        return st["id"], card["id"]

    def test_failed_retry_keeps_published_grant(self):
        mid, cid = self.publish()
        with (
            patch.object(study, "distill", side_effect=MemoryError("fixture")),
            patch.object(study_report, "render", return_value="test"),
        ):
            study.execute(self.db, study.load(self.db, mid), redo=True)
        self.assertEqual([c["id"] for c in v.current(self.db, True)], [cid])
        self.assertTrue(study.latest_failure(self.db, mid))
        correct(self.db, 1, "changed", "test")
        self.assertFalse(list(v.current(self.db)))

    def test_commit_fails_rolls_back_retirement(self):
        mid, cid = self.publish()
        self.db.execute("""CREATE TRIGGER reject_update BEFORE UPDATE ON study_record
            WHEN NEW.state='草稿完成' BEGIN SELECT RAISE(ABORT,'test'); END;""")
        new = dict(notes=[dict(text="new", ids=[1])], model="fixture")
        with (
            patch.object(study, "distill", return_value=new),
            self.assertRaises(sqlite3.IntegrityError),
        ):
            study.execute(self.db, study.load(self.db, mid), redo=True)
        self.assertEqual([c["id"] for c in v.current(self.db, True)], [cid])
        self.assertEqual(self.db.execute("select count(*) from claim").fetchone()[0], 1)

    def test_source_restore_does_not_reopen_grant(self):
        mid, cid = self.publish()
        self.material("second")
        with patch.object(study_report, "render", return_value="test"):
            study.execute(self.db, study.load(self.db, mid), redo=True)
        self.assertIn("失效", study.latest_failure(self.db, mid)[-1])
        self.material("first")
        self.assertEqual(next(v.current(self.db))["id"], cid)
        self.assertFalse(list(v.current(self.db, True)))

    def test_excerpt_restore_and_explicit_revocation(self):
        c = dict(
            title="Test", provider="paper", url="https://example.org/test", license="CC0", author="a"
        )
        for body in ["A", "B", "A"]:
            with self.db:
                study.remember(self.db, c, "excerpt", body)
            self.assertEqual([r[0] for r in self.db.execute("select body from active_segment")], [body])
        with self.db:
            self.db.execute("update source set access='revoked',superseded=0 where id=2")
        with self.db:
            self.assertIsNone(study.remember(self.db, c, "excerpt", "B"))
        self.assertEqual(self.db.execute("select body from active_segment").fetchone()[0], "A")

    def test_speech_review_survives_mode_switch(self):
        p = ROOT / "samples/pilot.mp4"
        rows = [
            ingestion.timed("speech", ms, ms + 300, str(ms), "qwen3-asr-0.6b-int8") for ms in [0, 900]
        ]
        from library import fingerprint

        store(self.db, p, rows, fingerprint(p), "pilot-v4-False-True-True-8", "media")
        correct(self.db, 1, "corrected", "manual")
        args = SimpleNamespace(
            demo=True, skip_audio=False, vision=False, ocr=False, groups=8, device="auto"
        )
        with patch.object(ingestion, "HOME", self.home):
            for n in [8, 12, 8]:
                args.groups = n
                ingestion.ingest(self.db, p, args)
                visible = list(self.db.execute("select id,body from active_segment order by start_ms"))
                self.assertEqual([r[1] for r in visible], ["corrected", "900"])
                self.assertEqual(
                    self.db.execute(
                        "select reason from correction where segment_id=?", (visible[0][0],)
                    ).fetchone()[0],
                    "manual",
                )

    def test_embedding_matches_revision(self):
        self.material("before")

        def edit(text):
            correct(self.db, 1, "after", "test")
            return [np.zeros(1024)]

        model = SimpleNamespace(embed=edit)
        self.assertEqual(vectorize(self.db, model), 0)
        self.assertEqual(vectorize(self.db, model), 1)

    def test_version_guard_and_migration_rollback(self):
        db = self.db
        bad = self.home / "bad.sql"
        bad.write_text("CREATE TABLE must_rollback(n);\nBROKEN;")
        with self.assertRaises(sqlite3.Error):
            migrate(db, [bad, bad, bad, bad, bad])
        self.assertFalse(
            db.execute("SELECT 1 FROM sqlite_master WHERE name='must_rollback'").fetchone()
        )
        self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], 4)
        db.execute("PRAGMA user_version=1000")
        with self.assertRaises(RuntimeError):
            migrate(db)

    def test_snapshot_and_restore_refuse_overwrite(self):
        d = self.home / "data"
        d.mkdir()
        with closing(connect(d / "library.db")) as db:
            db.execute("select 1")
        src = backup.snapshot(self.home)
        backup.restore(src, self.home / "safe")
        with self.assertRaises(FileExistsError):
            backup.restore(src, d)
        (src / "data/library.db").write_bytes(b"bad snapshot")
        with self.assertRaises(ValueError):
            backup.check(src)


class Coordination(unittest.TestCase):
    def test_busy_recovery_and_exactly_one_execution(self):
        from unittest.mock import Mock

        from run_queue import Coordinator

        row = dict(id=1, spec='["add","unused"]')
        stop = threading.Event()
        finish = Mock()
        store = SimpleNamespace(
            next_job=Mock(side_effect=[sqlite3.OperationalError("locked"), row, None]), finish=finish
        )

        def stop_after(*args):
            if finish.call_count == 1:
                raise sqlite3.OperationalError("busy")
            stop.set()

        finish.side_effect = stop_after
        with patch("run_queue.execute", return_value=("已完成", "", None, 1)) as execute:
            Coordinator().start(store, stop)
        self.assertEqual(execute.call_count, 1)
        self.assertEqual(finish.call_count, 2)

    def test_protocol(self):
        self.assertIsNone(parse_event("学习任务 #90 · mock"))
        self.assertIsNone(parse_event('@zhiying/1 {"event":"done","task":false}'))
        self.assertEqual(parse_event('@zhiying/1 {"event":"done","task":1}')["task"], 1)

    def test_quiet_process_has_deadline(self):
        with TemporaryDirectory() as td:
            with self.assertRaises(TimeoutError):
                supervise(
                    [sys.executable, "-c", "import time;time.sleep(20)"],
                    td,
                    None,
                    threading.Event(),
                    0.4,
                    lambda line: None,
                )

    def test_lock_is_exclusive_and_released(self):
        with TemporaryDirectory() as td:
            d = Path(td)
            with compute_lock(d):
                with self.assertRaises(RuntimeError):
                    with compute_lock(d):
                        pass
            with compute_lock(d):
                pass


if __name__ == "__main__":
    unittest.main()
