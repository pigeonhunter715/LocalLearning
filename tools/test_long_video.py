"""Offline timeline, citation integrity and resumable transfer checks."""

import hashlib
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import chapters
import desk_queue
import study
import timeline
from ingestion import timed
from library import connect, correct, fresh, store
from platforms import archive, download
from settings import SETTINGS
from verification import current


class Model:
    device = "fixture"
    truncated = False

    def __init__(self, kind="text"):
        self.kind = kind

    def __enter__(self):
        return self

    def __exit__(self, *args):
        pass

    def ask(self, prompt, **kwargs):
        # Deliberately prefer a frame when one is first.
        return json.dumps({"notes": [{"finding": "抽样图形", "refs": [1]}]})


class LongVideo(unittest.TestCase):
    def setUp(self):
        self.db = connect(":memory:")
        self.addCleanup(self.db.close)
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)

    def material(self, rows, length):
        sid = store(self.db, self.folder / "test.mp4", rows, "fixture", "v1", "media")[0]
        with self.db:
            self.db.execute("insert into media_info values(?,?)", (sid, length))
        return sid

    def test_unlimited_library_search_never_scans_whole_sources(self):
        self.assertFalse(chapters.plan(self.db, "test", None))
        self.assertFalse(chapters.plan(self.db, "test", []))

    def test_long_video_job_keeps_selection(self):
        with patch.object(desk_queue, "enqueue", return_value=3) as send:
            desk_queue.submit(self.db, "demo", "long-video", "lecture", refresh=True)
        self.assertEqual(send.call_args.args[2], ["study", "lecture", "--long-video", "--refresh"])

    def test_coverage_and_empty_periods(self):
        span = timeline.SPAN
        sid = self.material(
            [
                timed("frames", 0, 5000, "红色", "visual"),
                timed("speech", 5100, 9000, "保留这句旁白", "speech"),
                timed("speech", 2 * span - 100, 2 * span + 2000, "保留最后一句", "speech"),
            ],
            3 * span,
        )
        st = study.create(self.db, "按顺序记录旁白", "local", False, [sid])
        with patch.object(chapters, "Worker", Model), patch("study_report.HOME", self.folder):
            (self.folder / "reports").mkdir()
            report = study.execute(self.db, st)
        self.assertEqual(st["state"], "部分章节缺少证据", st["errors"])
        self.assertEqual([c["count"] for c in st["summary"]["chapters"]], [2, 0, 1])
        self.assertEqual(st["summary"]["missing"], 1)
        self.assertEqual({i for n in st["summary"]["overview"] for i in n["ids"]}, {2, 3})
        self.assertTrue(fresh(self.db, st))
        self.assertIn("缺少证据，未覆盖", report.read_text(encoding="utf8"))
        self.assertEqual(len(list(current(self.db))), 3)
        self.assertFalse(list(current(self.db, True)))
        correct(self.db, 2, "correction", "test")
        self.assertFalse(fresh(self.db, st))
        self.assertFalse(list(current(self.db)))

    def test_reuse_only_completed_unchanged_chapters(self):
        span = timeline.SPAN
        sid = self.material(
            [timed("speech", k * span, k * span + 1000, f"句子{k}", "speech") for k in range(3)],
            span * 3,
        )
        st = study.create(self.db, "主题", "local", False, [sid])
        ok = chapters.section_notes
        with (
            patch.object(chapters, "Worker", Model),
            patch("study_report.render", return_value="report"),
            patch.object(
                chapters,
                "section_notes",
                side_effect=[
                    [{"text": "句子0", "ids": [1]}],
                    [{"text": "句子1", "ids": [2]}],
                    MemoryError("fixture"),
                ],
            ),
        ):
            study.execute(self.db, st)
        self.assertEqual(st["state"], "可重试")
        self.assertFalse(list(current(self.db)))
        self.assertEqual(self.db.execute("select count(*) from chapter_cache").fetchone()[0], 2)
        correct(self.db, 2, "修订版本", "fixture")
        retry = study.load(self.db, st["id"])
        with (
            patch.object(chapters, "Worker", Model),
            patch("study_report.render", return_value="report"),
            patch.object(chapters, "section_notes", wraps=ok) as calls,
        ):
            study.execute(self.db, retry, redo=True)
        self.assertEqual(calls.call_count, 2)
        self.assertEqual(retry["summary"]["reused"], 1)
        self.assertEqual(self.db.execute("select count(*) from chapter_cache").fetchone()[0], 0)
        self.assertEqual(len(list(current(self.db))), 3)

    def test_audio_resume_after_speech_boundary(self):
        span = timeline.SPAN

        def sound(path, offset):
            for pos in [1200, span + 1200, 2 * span + 1200]:
                if pos >= offset:
                    yield pos, pos + 800, pos

        seen = []

        def recognize(pos):
            seen.append(pos)
            if len(seen) == 2:
                raise MemoryError("fixture")
            return str(pos)

        with (
            patch("engines.vad", side_effect=sound) as vad,
            patch("engines.asr", return_value=recognize),
            patch("inference.require_memory"),
        ):
            with self.assertRaises(MemoryError):
                list(timeline.speech("clip", 3 * span, self.folder))
            done = list(timeline.speech("clip", 3 * span, self.folder))
            self.assertEqual(vad.call_args.args[1], span + 1200)
            self.assertEqual([row[0] for row in done], [1200, span + 1200, 2 * span + 1200])
            self.assertEqual(seen.count(1200), 1)
            self.assertEqual(
                [r[0] for r in timeline.speech("clip", 3 * span, self.folder)],
                [1200, span + 1200, 2 * span + 1200],
            )
            self.assertEqual(vad.call_count, 2)

    def test_dense_30_60_120_minute_timelines(self):
        for minutes in (30, 60, 120):
            length = minutes * 60000
            with self.subTest(minutes=minutes):
                # A synthetic speech entry every three seconds, independent of the CPU ASR runtime.
                rows = [
                    timed("speech", k, k + 3000, "连续讲解的段落", "speech")
                    for k in range(0, length, 3000)
                ]
                sid = store(self.db, self.folder / f"{minutes}.mp4", rows, str(minutes), "v1", "media")[
                    0
                ]
                sections = chapters.plan(self.db, "课程", [sid])
                self.assertEqual(len(sections), (length + timeline.SPAN - 1) // timeline.SPAN)
                inputs = [dict(text=r["body"], id=r["id"]) for *_, block in sections for r in block]
                self.assertEqual(len(inputs), len(rows))
                self.assertEqual(len({r["id"] for r in inputs}), len(rows))
                self.assertEqual(sum(len(b) for b in chapters.batches(inputs)), len(inputs))
                st = study.create(self.db, "课程", "local", False, [sid])
                with (
                    patch.object(chapters, "Worker", Model),
                    patch("study_report.render", return_value="fixture"),
                ):
                    study.execute(self.db, st)
                self.assertEqual(st["state"], "草稿完成", st["errors"])
                self.assertTrue(fresh(self.db, st))
                self.assertEqual(len(st["matches"]), len(rows))
                self.assertEqual(st["summary"]["missing"], 0)
                self.assertEqual(sum(c["count"] for c in st["summary"]["chapters"]), len(rows))
                windows = timeline.windows(length, 8)
                for a, b in timeline.intervals(length):
                    self.assertTrue(any(a <= x < y <= b for x, y in windows))
                self.assertEqual(windows[-1][1], length)

    def test_truncated_generation_splits_batch(self):
        rows = [
            {
                "id": i,
                "kind": "speech",
                "body": "语音原文",
                "locator": "test",
                "independence_group": "demo",
            }
            for i in range(2)
        ]
        model = Model()

        def answer(prompt, **kw):
            model.truncated = (
                kw["schema"]["properties"]["notes"]["items"]["properties"]["refs"]["items"]["maximum"]
                > 1
            )
            return Model().ask(prompt)

        model.ask = answer
        notes = chapters.section_notes(model, "test", rows)
        self.assertEqual([n["ids"] for n in notes], [[0], [1]])

    def test_bad_reference_not_published(self):
        row = {"id": 3, "kind": "speech", "body": "原文"}
        model = Model()
        model.ask = lambda *a, **kw: '{"notes":[{"finding":"a","refs":[2]}]}'
        with self.assertRaises(ValueError):
            chapters.section_notes(model, "goal", [row])


class Response(io.BytesIO):
    url = "https://archive.org/download/demo/test.mp4"

    def __init__(self, body, status=200, cr=None):
        super().__init__(body)
        self.status = status
        self.headers = {"Content-Range": cr}
        self.reads = []

    def read(self, n=-1):
        self.reads.append(n)
        return super().read(n)


class Streaming(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.part = Path(tmp.name) / "video.part"
        self.body = b"test" * 140000
        self.sha = hashlib.sha1(self.body).hexdigest()
        reserve = patch.object(SETTINGS.search, "disk_reserve_gib", 0)
        reserve.start()
        self.addCleanup(reserve.stop)

    def fetch(self):
        download.transfer(Response.url, self.part, len(self.body), self.sha)

    def test_interruption_and_bounded_resume(self):
        n = len(self.body)
        first = Response(self.body[:300000])
        last = Response(self.body[300000:], 206, f"bytes 300000-{n - 1}/{n}")
        with patch.object(download, "connect", side_effect=[first, last]) as connect:
            with self.assertRaisesRegex(RuntimeError, "续传"):
                self.fetch()
            self.assertEqual(self.part.stat().st_size, 300000)
            self.fetch()
            self.assertEqual(connect.call_args.args[1], 300000)
            self.assertTrue(all(0 < n <= download.BLOCK for n in first.reads + last.reads))
        self.assertEqual(self.part.read_bytes(), self.body)

    def test_server_ignores_range(self):
        self.part.write_bytes(b"bad prefix")
        with patch.object(download, "connect", return_value=Response(self.body)):
            self.fetch()
        self.assertEqual(self.part.read_bytes(), self.body)

    def test_wrong_range_never_appended(self):
        self.part.write_bytes(b"test")
        with patch.object(download, "connect", return_value=Response(b"abc", 206, "bytes 5-8/9")):
            with self.assertRaises(ValueError):
                self.fetch()
        self.assertEqual(self.part.read_bytes(), b"test")

    def test_corrupt_file_not_kept(self):
        with patch.object(download, "connect", return_value=Response(b"x" * len(self.body))):
            with self.assertRaisesRegex(ValueError, "校验"):
                self.fetch()
        self.assertFalse(self.part.exists())

    def test_disk_budget_before_network(self):
        with (
            patch.object(download.shutil, "disk_usage") as usage,
            patch.object(download, "connect") as connect,
        ):
            usage.return_value.free = 10
            with self.assertRaisesRegex(ValueError, "空间不足"):
                self.fetch()
            connect.assert_not_called()

    def test_large_video_limits_and_short_exclusion(self):
        c = dict(
            provider="archive",
            key="demo",
            license="https://creativecommons.org/licenses/by/4.0/",
            long_only=True,
        )
        meta = dict(
            metadata=dict(identifier="demo", mediatype="movies", licenseurl=c["license"]),
            files=[
                dict(name="s.mp4", length="1:22", size=10000, sha1="a" * 40),
                dict(name="l.mp4", length="01:02:31", size=500000000, sha1="b" * 40),
            ],
        )
        with patch.object(archive, "api", return_value=meta):
            self.assertEqual(archive.pick_file(c)["name"], "l.mp4")
            meta["files"][1]["size"] = archive.CAP + 1
            self.assertIsNone(archive.pick_file(c))
            c["long_only"] = False
            self.assertEqual(archive.pick_file(c)["name"], "s.mp4")
