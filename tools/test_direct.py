"""Offline checks for the link, proof, retention and grouping paths."""

import io
import json
import shutil
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

import captions
import desk_queue
import direct
import evidence_media
import ingestion
import media_cache
import pipeline
import related
import study
import study_report
import verification
from library import ROOT, connect, fingerprint, store
from platforms import tracks

URL = "https://www.youtube.com/watch?v=abcdefghijk"
ARCHIVE = "https://archive.org/details/example-1"
LICENSE = "https://creativecommons.org/licenses/by/4.0/"
VOICE = tracks.Track("audio", "m4a", "https://a.googlevideo.com/f", 100, key="a")
VIDEO = tracks.Track("video", "mp4", "https://v.googlevideo.com/f", 220, key="v")
SUB = tracks.Track("subtitle", "vtt", "https://www.youtube.com/api/timedtext?token=secret")
VTT = "WEBVTT\n\n00:02.100 --> 00:05.000 align:start\n固定三脚架\n\n00:07.200 --> 00:12.000\n使用延时摄影\n".encode()


class Response(io.BytesIO):
    status = 200
    headers = {}


def options(*entries):
    return {k: [e for e in entries if e.kind == k] for k in direct.LABEL}


class Direct(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.home = Path(folder.name)
        (self.home / "reports").mkdir()
        self.db = connect(":memory:")
        self.addCleanup(self.db.close)
        for obj in [media_cache, study_report, ingestion]:
            monkey = patch.object(obj, "HOME", self.home)
            monkey.start()
            self.addCleanup(monkey.stop)

    def target(self, mode="auto"):
        return study.create(
            self.db,
            "延时摄影课程原理" if mode == "visual" else "学习原理",
            "web",
            True,
            target=dict(url=URL, mode=mode),
        )

    def test_urls_and_track_boundaries(self):
        url = "https://www.bilibili.com/video/BV1GJ411x7h7?p=2"
        self.assertEqual(direct.parse_link(url + "&share=secret")["url"], url)
        self.assertEqual(direct.parse_link("https://youtu.be/abcdefghijk?t=200")["url"], URL)
        self.assertEqual(direct.parse_link(ARCHIVE)["key"], "example-1")
        for bad in (
            "http://youtu.be/abcdefghijk",
            URL + " x",
            url + "00x",
            "https://www.youtube.com.example.org/v",
            ARCHIVE + "/clip.mp4",
            "https://archive.org/details/youtube-xxxx",
        ):
            with self.assertRaises(ValueError):
                direct.parse_link(bad)
        for bad in (
            None,
            "http://www.youtube.com/",
            "https://googlevideo.com.other.org/",
            "https://127.0.0.1/",
            "https://user@youtube.com/",
        ):
            self.assertFalse(tracks.permitted("youtube", bad))
        self.assertTrue(tracks.permitted("youtube", VOICE.url))
        self.assertFalse(tracks.permitted("bili", VOICE.url))
        with patch.object(desk_queue, "enqueue", return_value=7) as enqueue:
            self.assertEqual(
                desk_queue.submit(self.db, "demo", "link", url=url + "&token=secret", mode="inspect"), 7
            )
            self.assertEqual(enqueue.call_args.args[-1][1], url)
            with self.assertRaises(ValueError):
                desk_queue.submit(self.db, "demo", "link", url=url, mode="other")
            enqueue.assert_called_once()

    def test_formats_and_timing(self):
        for fmt, raw in [
            ("vtt", VTT),
            ("srt", b"1\n00:00:02,100 --> 00:00:05,000\nhello"),
            ("json3", b'{"events":[{"tStartMs":2100,"dDurationMs":2900,"segs":[{"utf8":"hello"}]}]}'),
            ("json", b'{"body":[{"from":2.1,"to":5,"content":"hello"}]}'),
        ]:
            self.assertEqual(captions.parse(raw, fmt, 4100)[0][2:4], (2100, 4100))
        for raw in (b"WEBVTT", b"00:00:05,000 --> 00:00:01,000\nX", b"bad"):
            with self.assertRaises(ValueError):
                captions.parse(raw, "vtt")
        p = self.home / "time.vtt"
        p.write_bytes(VTT)
        sid = ingestion.ingest(self.db, p, SimpleNamespace(skip_audio=False, demo=True))
        self.assertEqual(
            self.db.execute(
                "SELECT max(end_ms) FROM active_segment WHERE source_id=?", (sid,)
            ).fetchone()[0],
            12000,
        )

    def test_only_public_direct_tracks(self):
        fmt = dict(
            ext="m4a", protocol="https", vcodec="none", acodec="aac", url=VOICE.url, filesize=100
        )
        info = dict(
            duration=40,
            title="tutorial",
            formats=[
                fmt,
                dict(fmt, has_drm=True),
                dict(fmt, fragments=[{}]),
                dict(fmt, url="https://other.org/1"),
            ],
            subtitles={"en": [dict(ext="vtt", url=SUB.url)]},
            automatic_captions={"zh": [dict(ext="json3", url=SUB.url)]},
        )
        with patch.object(tracks, "metadata", return_value=info):
            ms, available = tracks.inspect(direct.parse_link(URL))
        self.assertEqual(ms, 40000)
        self.assertEqual(len(available["audio"]), 1)
        self.assertTrue(available["subtitle"][0].auto)
        self.assertNotIn("secret", repr(available))

    def test_duplicate_archive_episodes_refused(self):
        meta = dict(identifier="example-1", licenseurl=LICENSE, mediatype="movies")
        row = dict(source="original", name="a.mp4", length="20", size="10000", sha1="1" * 40)
        with patch.object(
            tracks, "api", return_value={"metadata": meta, "files": [row, dict(row, name="b.mp4")]}
        ):
            with self.assertRaisesRegex(ValueError, "多部"):
                tracks.inspect(direct.parse_link(ARCHIVE))

    def test_inspect_stops_before_download_and_does_not_search(self):
        st = self.target("inspect")
        with (
            patch.object(tracks, "inspect", return_value=(60000, options(SUB, VOICE, VIDEO))),
            patch.object(direct, "stream") as get,
            patch.object(study, "discover") as search,
        ):
            report = study.execute(self.db, st, True)
        self.assertEqual(st["state"], "预判完成")
        self.assertIn("标题与目标", report.read_text(encoding="utf-8"))
        self.assertEqual(st["assessment"]["choice"], "字幕")
        self.assertEqual(st["sources"], [])
        get.assert_not_called()
        search.assert_not_called()
        self.assertNotIn("secret", json.dumps(st))

    def test_timed_subtitles_do_not_download_the_movie(self):
        st = self.target()
        with (
            patch.object(tracks, "inspect", return_value=(60000, options(SUB, VOICE, VIDEO))),
            patch.object(tracks, "open_track", side_effect=lambda *a: Response(VTT)) as get,
            patch.object(direct, "download_media") as media,
        ):
            for _ in range(2):
                self.assertTrue(direct.acquire(self.db, st, True, study.save, study.announce))
        self.assertEqual(get.call_count, 2)
        self.assertEqual(self.db.execute("select count(*) from active_segment").fetchone()[0], 2)
        self.assertEqual(len(st["sources"]), 1)
        media.assert_not_called()
        self.assertNotIn("secret", json.dumps(study.load(self.db, st["id"])))
        self.assertEqual(st["downloaded"], len(VTT))

    def test_strict_modes_no_video_fallback(self):
        for mode in ("audio", "subtitle"):
            st = self.target(mode)
            with (
                patch.object(tracks, "inspect", return_value=(60000, options(SUB, VIDEO))),
                patch.object(tracks, "open_track", return_value=Response(b"bad")),
                patch.object(direct, "download_media") as media,
            ):
                with self.assertRaises(ValueError):
                    direct.acquire(self.db, st, True, study.save, study.announce)
                media.assert_not_called()
        data = options(SUB, VOICE, VIDEO)
        self.assertEqual(direct.assess({"title": "摄影"}, "构图", 60000, data, "auto")[1][0], "video")
        self.assertEqual(direct.assess({"title": "历史"}, "历史", 60000, data, "audio")[1], ["audio"])

    def test_smart_keeps_abstracts_and_correct_role(self):
        st = study.create(self.db, "学习历史", "web", True, smart=True)
        c = dict(direct.parse_link(ARCHIVE), match=0.8, score=0.75, license=LICENSE)
        st.update(candidates=[c], sources=[55])

        def inspect(c):
            c["license"] = LICENSE
            return 60000, options(SUB, VOICE)

        with (
            patch.object(tracks, "inspect", side_effect=inspect),
            patch.object(tracks, "open_track", return_value=Response(VTT)),
        ):
            direct.smart_clip(self.db, st, True, study.save, study.announce)
        self.assertEqual(st["sources"][0], 55)
        self.assertEqual(len(st["sources"]), 2)
        self.assertEqual(c["status"], "已读字幕")
        self.assertEqual(c["score"], 0.75)

    def test_transfer_budget_and_truncation(self):
        t = tracks.Track("audio", "m4a", VOICE.url, 3)
        with patch.object(tracks, "open_track", return_value=Response(b"hi")):
            with self.assertRaises(ValueError):
                direct.stream(direct.parse_link(URL), t, self.home / "short", 5)
        with patch.object(tracks, "open_track") as get:
            with self.assertRaises(ValueError):
                direct.stream(direct.parse_link(URL), t, self.home / "cap", 1)
            get.assert_not_called()
        with pipeline.Speech(60000) as p:
            p.feed(b"0000ftyp0000mdat")
        self.assertFalse(p.verified())
        self.assertIsNone(p.proc)

    def test_transcript_reuse(self):
        args = SimpleNamespace(
            skip_audio=False, vision=False, ocr=False, precomputed=captions.parse(VTT, "vtt")
        )
        with patch("engines.vad") as vad:
            self.assertEqual(
                list(
                    ingestion.media(Path("audio.m4a"), args, info=([dict(codec_type="audio")], 45000))
                ),
                args.precomputed,
            )
            vad.assert_not_called()

    def asset(self, key):
        src = ROOT / "samples/pilot.mp4"
        path = media_cache.folder(True) / (key * 64 + ".mp4")
        shutil.copyfile(src, path)
        media_cache.register(self.db, path, "video", URL)
        sid = store(
            self.db,
            path,
            [ingestion.timed("frames", 3200, 7300, "sample", "test")],
            fingerprint(path),
            "sample",
            "media",
        )[0]
        media_cache.bind(self.db, path, sid)
        rid = self.db.execute("select id from active_segment where source_id=?", (sid,)).fetchone()[0]
        return path, sid, rid

    def test_retention_after_evidence_only_and_verified(self):
        path, sid, rid = self.asset("a")
        local = path.parent.parent / "user.mp4"
        local.write_bytes(b"keep")
        pending, _, _ = self.asset("b")
        st = dict(summary=dict(notes=[dict(ids=[rid])]), sources=[sid])
        evidence_media.preserve(self.db, st, True)
        info = media_cache.inventory(self.db)
        self.assertGreater(info["proofs"], 0)
        clip = self.db.execute("select name,poster from retained_clip").fetchone()
        self.assertTrue(clip[1].startswith(b"\xff\xd8"))
        sample = evidence_media.fragment(path.parent, clip[0])
        for label in ["keep", "valuable", "normal"]:
            media_cache.policy(self.db, sid, label)
            with self.db:
                self.db.execute("UPDATE managed_file SET touched=unixepoch()-5*86400")
            if label != "normal":
                self.assertEqual(media_cache.sweep(self.db, True), 0)
        raw = path.read_bytes()
        path.write_bytes(raw[::-1])
        self.assertEqual(media_cache.sweep(self.db, True), 0)
        path.write_bytes(raw)
        original = sample.read_bytes()
        sample.write_bytes(b"broken")
        self.assertEqual(media_cache.sweep(self.db, True), 0)
        sample.write_bytes(original)
        self.assertEqual(media_cache.sweep(self.db, True), 1)
        self.assertFalse(path.exists())
        self.assertTrue(local.is_file() and pending.is_file() and sample.is_file())
        self.assertIsNotNone(
            self.db.execute("select id from active_segment where id=?", (rid,)).fetchone()
        )
        self.assertEqual(media_cache.sweep(self.db, True), 0)

    def test_capacity_never_expires_pending_and_pinned(self):
        for k in "abc":
            _, sid, _ = self.asset(k)
        with self.db:
            self.db.execute("update managed_file set size=40*1024*1024*1024")
            self.db.execute("update managed_file set state='ready' where source_id in (1,2)")
        media_cache.policy(self.db, 1, "keep")
        self.assertEqual(
            [r["sid"] for r in media_cache.inventory(self.db)["files"] if r["reason"]], [2]
        )

    def test_origin_and_fingerprint_unify_without_exposing_urls(self):
        rows = related.evidence_rows(
            [
                dict(source_id=i, independence_group=g, origin_key=url)
                for i, g, url in [
                    (1, "audio", URL),
                    (2, "movie", URL),
                    (3, "movie", ARCHIVE),
                    (4, "speech", None),
                ]
            ]
        )
        self.assertEqual(len(set(r["independence_group"] for r in rows)), 2)
        self.assertNotIn("origin_key", rows[0])

    def test_only_requested_bili_episode(self):
        item = direct.parse_link("https://www.bilibili.com/video/BV1GJ411x7h7?p=2")
        output = SimpleNamespace(returncode=0, stdout=b'{"id":"BV1GJ411x7h7_p1"}', stderr=b"")
        with patch("shutil.which", return_value="test"), patch("subprocess.run", return_value=output):
            with self.assertRaises(ValueError):
                tracks.metadata(item)
            output.stdout = b'{"id":"BV1GJ411x7h7_p2"}'
            self.assertTrue(tracks.metadata(item))
            output.returncode = 1
            output.stderr = b"HTTP 412"
            with self.assertRaisesRegex(RuntimeError, "412"):
                tracks.metadata(item)

    def test_equivalent_claims_keep_all_reviews(self):
        _, sid, rid = self.asset("c")
        _, other, rid2 = self.asset("d")
        items = [
            dict(
                id=i,
                text=t,
                evidence=[dict(id=rid if i == 1 else rid2, source_id=sid if i == 1 else other)],
            )
            for i, t in enumerate(
                ["延时拍摄间隔为2秒。", "延时拍摄间隔为2秒", "延时拍摄间隔为3秒", "延时拍摄间隔为-2秒"],
                1,
            )
        ]
        result = related.annotate(self.db, items)
        self.assertEqual([c["group"] for c in result], [1, 1, 3, 4])
        self.assertEqual(result[0]["independent"], 1)
        self.assertEqual(result[0]["compare"], [3, 4])
        self.assertNotEqual(related.normalize("需要打开"), related.normalize("不需要打开"))
        self.assertEqual(list(verification.current(self.db)), [])
