import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import discovery as d
import study as t
import study_report as report
import synthesis as s
from library import connect, correct


def article(url="https://doi.org/test", body="公开摘要说明了画面中云的变化"):
    return dict(
        provider="paper",
        title="Cloud timelapse test",
        url=url,
        author="Tester",
        abstract=body,
        license="CC BY",
        match=1,
        score=0.9,
        reason="test",
        key="key",
    )


class StudyTests(unittest.TestCase):
    def setUp(self):
        self.db = connect(":memory:")
        self.addCleanup(self.db.close)
        self.st = t.create(self.db, "延时摄影", "web", False)

    def test_block(self):
        for bad in (
            "http://archive.org/a",
            "https://127.0.0.1/test",
            "https://archive.org.x.invalid/a",
            "https://archive.org@localhost",
            "file:///c:/windows",
            "https://host:443/",
        ):
            self.assertFalse(d.permitted(bad))
        self.assertTrue(d.permitted("https://dn7.ca.archive.org/file"))
        self.assertFalse(d.link_ok("javascript:alert(1)"))
        self.assertFalse(d.clip_license("https://creativecommons.org/licenses/by-nc-nd/3.0/"))
        self.assertFalse(d.clip_license("https://creativecommons.org.evil.org/licenses/by/2.0/"))
        self.assertFalse(d.ident("../x"))
        with self.assertRaises(ValueError):
            t.create(self.db, "D:/private/video.mp4", "web", True)

    def test_dupes(self):
        x = d.rank(
            [article(), article(), article("https://example.org/duplicate")], ["cloud timelapse"]
        )
        self.assertEqual(len(x), 1)
        t.record_candidates(self.db, self.st, [article()])
        t.record_candidates(self.db, self.st, [article()])
        self.assertEqual(self.db.execute("select count(*) from active_segment").fetchone()[0], 1)

    def test_no_link_as_evidence(self):
        t.record_candidates(self.db, self.st, [article(body="")])
        self.assertFalse(self.st["sources"])
        self.assertEqual(self.db.execute("select count(*) from active_segment").fetchone()[0], 0)

    def test_revoked_and_revised(self):
        t.record_candidates(self.db, self.st, [article()])
        rows = s.choose(self.db, "云", self.st["sources"])
        sid = rows[0]["id"]
        obj = dict(
            notes=[dict(finding="云在变", refs=[1])], comparison="a", application="b", uncertainty="c"
        )
        obj = s.validate(obj, rows)
        obj["model"] = "test"
        self.st.update(
            matches=[sid],
            fingerprint=s.snapshot(rows),
            summary=s.archive_notes(self.db, self.st["id"], obj, rows),
        )
        self.assertTrue(t.fresh(self.db, self.st))
        correct(self.db, sid, "修订文字", "复核测试")
        self.assertFalse(t.fresh(self.db, self.st))
        with self.assertRaises(ValueError):
            s.archive_notes(self.db, self.st["id"], obj, rows)
        self.db.execute("UPDATE source SET access='revoked'")
        self.assertFalse(s.get_rows(self.db, [sid]))
        self.assertEqual(self.db.execute("select count(*) from grounded_claim").fetchone()[0], 0)

    def test_invalid_refs(self):
        for refs in ([0], [100], [], ["1"], [True]):
            with self.assertRaises(ValueError):
                s.validate(dict(notes=[dict(finding="fake", refs=refs)]), [{"id": 1}])

    def test_limits(self):
        row = dict(
            provider="archive", key="demo", license="https://creativecommons.org/licenses/by/2.0/"
        )
        data = dict(
            metadata={"identifier": "demo", "mediatype": "movies", "licenseurl": row["license"]},
            files=[dict(name="a.mp4", size=1800, length=50, sha1="b" * 40)],
        )
        with patch("platforms.archive.api", return_value=data):
            self.assertTrue(d.pick_file(row))
            for key, value in [
                ("size", d.CAP + 1),
                ("length", "03:00:01"),
                ("name", "../movie.mp4"),
                ("sha1", "no"),
            ]:
                f = data["files"][0]
                before = f[key]
                f[key] = value
                self.assertIsNone(d.pick_file(row))
                f[key] = before
            data["metadata"]["licenseurl"] = ""
            self.assertIsNone(d.pick_file(row))

    def test_numbers(self):
        from grounding import checked

        rows = [dict(id=4, kind="frames", locator="0秒", body="远山和云层", independence_group="B")]
        notes = dict(
            notes=[dict(text="看得到远山。", ids=[4]), dict(text="云移动了99米。", ids=[4])],
            comparison="未提供速度。",
            application="每5秒拍摄。",
        )
        got = checked(notes, rows)
        self.assertEqual(len(got["notes"]), 1)
        self.assertNotIn("5", got["application"])
        self.assertEqual(got["filtered"], 2)

    def test_cache(self):
        t.record_candidates(self.db, self.st, [article()])
        rows = s.choose(self.db, "云", self.st["sources"])
        self.st.update(matches=[rows[0]["id"]], summary={"test": True}, fingerprint=s.snapshot(rows))
        t.save(self.db, self.st, "草稿完成")
        self.assertIsNotNone(t.cached(self.db, "延时摄影", False))
        self.assertIsNone(t.cached(self.db, "延时摄影", True))
        correct(self.db, rows[0]["id"], "改变原始段落", "测试")
        self.assertIsNone(t.cached(self.db, "延时摄影", False))

    def test_report(self):
        with (
            TemporaryDirectory() as tmp,
            patch.object(report, "ROOT", Path(tmp)),
            patch.object(report, "HOME", Path(tmp)),
        ):
            p = Path(tmp)
            (p / "reports").mkdir()
            (p / "tools").mkdir()
            (p / "tools/study.css").write_text("")
            self.st["goal"] = '<svg onload="alert(1)">'
            self.assertNotIn("<svg", report.render(self.db, self.st).read_text(encoding="utf-8"))

    def test_offline(self):
        self.st = t.create(self.db, "材料归纳", "local", False)
        with (
            patch.object(t, "discover", side_effect=AssertionError),
            patch.object(t, "choose", return_value=[]),
            patch.object(report, "render", return_value="ok"),
        ):
            self.assertEqual(t.execute(self.db, self.st), "ok")
            self.assertEqual(self.st["state"], "缺少证据")


if __name__ == "__main__":
    unittest.main()
