import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import cv2
import deep
import desk_queue as jobs
import discovery as d
import grounding
import numpy as np
import study
import synthesis
import verification as v
from library import connect, store


class Checks(unittest.TestCase):
    def setUp(self):
        self.db = connect(":memory:")
        self.addCleanup(self.db.close)
        self.st = study.create(self.db, "云", "web", False)

    def test_link_import(self):
        st = self.st
        lines = "链接标题 https://youtu.be/abcdefghijk?t=1\nhttps://www.youtube.com/watch?v=abcdefghijk\nhttps://www.bilibili.com/video/BV1ab2CD3eF4/?p=2"
        self.assertEqual(study.attach(self.db, st["id"], lines), 2)
        self.assertEqual(study.attach(self.db, st["id"], lines), 0)
        self.assertEqual(self.db.execute("select count(*) from active_segment").fetchone()[0], 0)
        self.assertEqual(study.load(self.db, st["id"])["sources"], [])
        for bad in [
            "https://www.bilibili.com.evil.com/video/BV1ab2CD3eF4",
            "https://www.youtube.com/watch?v=123",
            "file:///D:/video.mp4",
            "https://youtu.be@evil.test/abcdefghijk",
        ]:
            with self.assertRaises(ValueError):
                study.attach(self.db, st["id"], bad)

    def test_daily(self):
        with patch(
            "platforms.dailymotion.api",
            return_value={
                "list": [
                    {"id": "xabc123", "title": "Cloud test", "owner.screenname": "someone"},
                    {"id": "../attack"},
                ]
            },
        ):
            x = d.daily("cloud")
            self.assertEqual(len(x), 1)
            self.assertEqual(x[0]["url"], "https://www.dailymotion.com/video/xabc123")
            self.assertFalse(d.pick_file(x[0]))

    def test_grant_lifecycle(self):
        db, st = self.db, self.st
        sid, _ = store(
            db,
            Path("my-private-note.txt"),
            [("passage", "第1段", None, None, "云层浓密", "utf8")],
            "digest",
            "test",
        )
        rows = synthesis.choose(db, "云", [sid])
        n = dict(notes=[dict(text="云层浓密", ids=[rows[0]["id"]])], model="test")
        st.update(
            summary=synthesis.archive_notes(db, st["id"], n, rows),
            matches=[rows[0]["id"]],
            fingerprint=synthesis.snapshot(rows),
        )
        study.save(db, st, "草稿完成")
        c = next(v.current(db))

        def change(op):
            v.decide(db, st["id"], c["id"], op, v.seal(c))

        with self.assertRaises(ValueError):
            change("share")
        change("reviewed")
        self.assertFalse(list(v.current(db, shared=True)))
        change("share")
        self.assertEqual(len(list(v.current(db, shared=True))), 1)
        change("contested")
        self.assertFalse(list(v.current(db, shared=True)))
        change("reviewed")
        change("share")
        with db:
            db.execute("update source set access='revoked' where id=?", (sid,))
        self.assertFalse(list(v.current(db, shared=True)))

    def test_stale_number(self):
        with self.assertRaises(ValueError):
            synthesis.archive_notes(self.db, self.st, {}, [])

    def test_compare(self):
        a = dict(
            body="项目测试要求，成片帧率为每秒24帧。",
            id=1,
            source_id=1,
            independence_group="A",
            kind="passage",
            canonical_uri="uri1",
        )
        b = dict(a, body="项目测试要求，成片帧率为每秒30帧。", id=2, source_id=2, canonical_uri="uri2")
        self.assertEqual(list(v.pairs([a, b])), [])
        b["independence_group"] = "B"
        self.assertEqual(v.compare(None, [a, b])[0]["relation"], "疑似冲突")
        self.assertIsNone(v.check_pair(a, b, dict(relation="一致", a=a["body"], b=b["body"])))
        self.assertIsNone(
            v.check_pair(a, b, dict(relation="疑似冲突", a="这是编造的摘录", b=b["body"]))
        )

    def test_cause(self):
        evidence = [
            dict(
                id=1,
                kind="frames",
                locator="0秒",
                body="云层向上移动，画面变暗。",
                independence_group="X",
            )
        ]
        obj = dict(notes=[dict(text="云运动导致曝光异常", ids=[1])], comparison="", application="")
        with self.assertRaises(ValueError):
            grounding.checked(obj, evidence)

    def test_motion(self):
        def dots(x, y):
            g = np.zeros((140, 220), np.uint8)
            cv2.circle(g, (x, y), 13, 240, -1)
            return g

        self.assertIn("向下", deep.motion([dots(60, y) for y in (30, 60, 90)]))
        self.assertIn("向右", deep.motion([dots(x, 40) for x in (25, 85, 130)]))
        self.assertIn("不足", deep.motion([np.zeros((120, 200), np.uint8)] * 3))
        rng = np.random.default_rng(1)
        g = rng.integers(0, 255, (180, 300), np.uint8)
        self.assertIn("向右", deep.motion([np.roll(g, i, axis=1) for i in [0, 5, 10]]))
        self.assertEqual(len(deep.windows([(0, 1000000)])), 8)

    def test_queue_reset(self):
        with TemporaryDirectory() as td, patch.object(jobs, "FOLDER", Path(td)):
            jobs.init()
            spec = ["study", "test"]
            i = jobs.enqueue("mine", "test", spec)
            self.assertEqual(i, jobs.enqueue("mine", "test", spec))
            self.assertEqual(jobs.next_job()["id"], i)
            jobs.init()
            self.assertEqual(jobs.jobs("mine")[0]["state"], "中断")
            self.assertIsNone(jobs.next_job())
            self.assertEqual(jobs.jobs("demo"), [])
            with self.assertRaises(ValueError):
                jobs.submit(self.db, "demo", "resume", ids=[i])
            j = jobs.submit(self.db, "mine", "resume", ids=[i])
            jobs.submit(self.db, "mine", "cancel", ids=[j])
            self.assertIsNone(jobs.next_job())

    def test_private_goal(self):
        with self.assertRaises(ValueError):
            jobs.submit(self.db, "mine", "web", "C:/私人/资料")


if __name__ == "__main__":
    unittest.main()
