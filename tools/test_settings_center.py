"""Settings applied to disposable libraries and a worker. No live user preferences."""

import copy
import json
import os
import socket
import subprocess
import sys
import unittest
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import MagicMock, patch

import backup
import desk
import desk_queue
import discovery
import platforms
import preferences
import settings
import study
from fastapi.testclient import TestClient
from library import connect
from platforms import custom, manager, vault

SAMPLE = dict(
    name="示例视频",
    link="https://example.org/video/{id}",
    web="https://example.org/search?q={q}",
    api="https://api.example.org/search?q={q}&limit=8",
    items="data.items",
    identifier="id",
    title="name",
    author="user.name",
)


class Center(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name).resolve()
        self.data = self.home / "data"
        self.data.mkdir()
        for mock in (
            patch.object(vault, "HOME", self.home),
            patch.object(desk_queue, "FOLDER", self.data),
            patch.object(preferences, "SETTINGS", copy.deepcopy(settings.SETTINGS)),
        ):
            mock.start()
            self.addCleanup(mock.stop)
        desk_queue.init()
        self.client = TestClient(desk.app, base_url=f"http://127.0.0.1:{desk.PORT}")
        self.addCleanup(self.client.close)
        self.headers = {"X-Desk": desk.KEY}

    def act(self, op, **values):
        if op in ("test", "enabled", "automatic") and "revision" not in values:
            values["revision"] = manager.describe(values["code"], desk.PORT)["revision"]
        return manager.act(dict(op=op, **values), desk.PORT)

    def add(self, spec=SAMPLE):
        return self.act("save_custom", spec=spec)["code"]

    def update(self, group, values, **kw):
        body = dict(
            group=group, op="save", values=values, version=preferences.read(self.home, group)["version"]
        )
        return self.client.post("/api/settings", json=body | kw, headers=self.headers)

    def test_session_only_and_known_groups(self):
        cfg = settings.load(settings.ROOT / "config", {"search": {"allow_custom": False}})
        self.assertFalse(cfg.search.allow_custom)
        self.assertEqual(self.client.get("/api/settings?group=learn").status_code, 403)
        self.assertEqual(self.client.post("/api/settings", json={"op": "backup"}).status_code, 403)
        self.assertEqual(
            self.client.get("/api/settings?group=other", headers=self.headers).status_code, 400
        )
        self.assertEqual(self.update("learn", {"search.enabled": []}).status_code, 400)
        self.assertFalse(settings.overrides(self.home))

    def test_groups_preserved_stale_save_rejected_and_reset_scoped(self):
        before = preferences.read(self.home, "learn")["version"]
        self.assertEqual(self.update("learn", {"chapters.seconds": 420}).status_code, 200)
        self.assertEqual(preferences.SETTINGS.chapters.seconds, 420)
        self.assertEqual(self.update("storage", {"cache.max_gib": 35}, version=before).status_code, 400)
        self.assertEqual(self.update("storage", {"cache.max_gib": 35}).status_code, 200)
        self.assertEqual(self.update("models", {"queue.max_pending": 25}).status_code, 200)
        self.assertEqual(self.update("storage", {}, op="reset").status_code, 200)
        changes = settings.overrides(self.home)
        self.assertNotIn("cache", changes)
        self.assertEqual(changes["chapters"]["seconds"], 420)
        self.assertEqual(changes["queue"]["max_pending"], 25)

    def test_invalid_settings_cannot_overwrite(self):
        for group, values in (
            ("learn", {"search.max_candidates": True}),
            ("learn", {"chapters.visual_groups": 0}),
            ("learn", {"search.max_clip_bytes": 5.25}),
            ("storage", {"cache.normal_days": 40, "cache.valuable_days": 30}),
            ("models", {"models.cuda_min_mib": 4096, "models.split_min_mib": 8192}),
            ("models", {"vlm": "../../other.gguf"}),
            ("models", {"models.projector": "x"}),
        ):
            with self.subTest(group=group, values=values):
                self.assertEqual(self.update(group, values).status_code, 400)
        self.assertFalse(settings.overrides(self.home))

    def test_atomic_failure_keeps_previous_values(self):
        self.update("learn", {"search.max_candidates": 32})
        with patch.object(preferences.os, "replace", side_effect=OSError):
            self.assertEqual(self.update("learn", {"search.max_candidates": 20}).status_code, 400)
        self.assertEqual(settings.overrides(self.home)["search"]["max_candidates"], 32)
        self.assertEqual(preferences.SETTINGS.search.max_candidates, 32)
        self.assertFalse(list((self.home / "config").glob("*.tmp")))

    def test_queue_guards_both_libraries_and_live_backup(self):
        desk_queue.enqueue("demo", "test", ["notes", "test"])
        self.assertEqual(self.update("models", {"models.worker_threads": 3}).status_code, 400)
        self.assertEqual(self.update("storage", {}, op="backup").status_code, 400)
        with desk_queue.queue() as db:
            db.execute("UPDATE work SET state='中断'")
        self.add()
        self.update("learn", {"search.max_candidates": 44})
        (self.data / "desktop-session.json").write_text("{}")
        with self.assertRaises(RuntimeError):
            backup.snapshot(self.home)
        dest = Path(self.update("storage", {}, op="backup").json()["path"])
        files = backup.check(dest)["files"]
        self.assertIn("data/desk.db", files)
        self.assertFalse(any(".local." in k or "session" in k for k in files))
        backup.restore(dest, self.home / "restored")

    def test_model_discovery_requires_pair(self):
        base = settings.load(settings.ROOT / "config").models
        path = self.home / "models/fixture"
        path.mkdir(parents=True)
        (path / "new.gguf").write_bytes(b"GGUF")
        self.assertFalse(preferences.model_catalog(base, self.home)["vlm"])
        (path / "mmproj-test.gguf").write_bytes(b"GGUF")
        choices = preferences.model_catalog(base, self.home)
        with patch.object(preferences, "model_catalog", return_value=choices):
            self.assertEqual(self.update("models", {"vlm": "models/fixture/new.gguf"}).status_code, 200)
        m = preferences.SETTINGS.models
        self.assertEqual(m.projector, "models/fixture/mmproj-test.gguf")
        self.assertNotEqual(m.vlm_revision, base.vlm_revision)
        self.assertEqual(self.update("models", {}, op="reset").status_code, 200)
        self.assertEqual(m.projector, base.projector)

    def test_fresh_worker_reads_limits_and_new_platform(self):
        code = self.add()
        self.update("learn", {"search.max_clip_bytes": 400000000, "chapters.seconds": 360})
        result = subprocess.check_output(
            [
                sys.executable,
                "-B",
                "-c",
                'import sys;sys.path.insert(0,"tools");import discovery,timeline;'
                'print(discovery.CAP,timeline.SPAN,discovery.platform_link("https://example.org/video/abc")["provider"])',
            ],
            cwd=settings.ROOT,
            env={**os.environ, "ZHIYING_HOME": str(self.home)},
            text=True,
        )
        self.assertEqual(result.strip(), f"400000000 360000 {code}")

    def test_template_lifecycle_and_link_deduplication(self):
        code = self.add()
        p = manager.describe(code, desk.PORT)
        self.assertFalse(p["automatic"] or p["direct"])
        self.assertTrue(p["links"] and p["searchable"])
        self.assertTrue(
            self.act("test", code=code, kind="link", url="https://example.org/video/abc")["ok"]
        )
        self.assertFalse(
            self.act("test", code=code, kind="link", url="https://bad.example.org/video/abc")["ok"]
        )
        with closing(connect(self.data / "demo.db")) as db:
            task = study.create(db, "fixture", "web", False)
            lines = "https://example.org/video/abc?ref=extra\nhttps://example.org/video/abc"
            self.assertEqual(study.attach(db, task["id"], lines), 1)
            self.assertEqual(study.attach(db, task["id"], lines), 0)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM segment").fetchone()[0], 0)
            self.act("enabled", code=code, value=False)
            with self.assertRaises(ValueError):
                discovery.platform_link(lines.splitlines()[0])
            self.act("remove_custom", code=code, revision=p["revision"])
            self.assertNotIn(code, platforms.providers())
            self.assertEqual(
                study.load(db, task["id"])["candidates"][0]["url"], "https://example.org/video/abc"
            )

    def test_auto_search_requires_opt_in_and_edit_clears_it(self):
        code = self.add()
        p = manager.describe(code, desk.PORT)
        self.act("automatic", code=code, value=True)
        self.assertTrue(platforms.providers()[code].ready())
        self.act("save_custom", code=code, spec=SAMPLE | {"name": "新版"}, revision=p["revision"])
        self.assertFalse(platforms.providers()[code].ready())
        with self.assertRaises(ValueError):
            self.act("automatic", code=code, value=True, revision=p["revision"])
        with self.assertRaises(ValueError):
            self.act("remove_custom", code=code, revision=p["revision"])
        with patch.object(settings.SETTINGS.search, "allow_custom", False):
            self.assertNotIn(code, [p.code for p in platforms.enabled()])
            with self.assertRaises(ValueError):
                self.act("enabled", code=code, value=True)

    def test_duplicate_or_unsafe_templates(self):
        self.add()
        with self.assertRaises(ValueError):
            self.add()
        for invalid in (
            {"script": "bad"},
            {"link": "https://example.org/{id}/{id}"},
            {"web": "javascript:alert({q})"},
            {"api": "https://api.example.org/?q={q}&key=abc"},
            {"api": "https://127.0.0.1/?q={q}"},
            {"link": "https://user@example.org/{id}"},
            {"link": "https://example.org/video"},
            {"identifier": "id()"},
            {"api": "https://intranet.local/search?q={q}"},
            {"api": "https://example.org:8443/?q={q}"},
        ):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                custom.validate(SAMPLE | invalid)

    def test_json_mapping_safe_urls_and_cache_key(self):
        code = self.add()
        self.act("automatic", code=code, value=True)
        before = study.profile()
        response = {
            "data": {
                "items": [
                    {"id": 1, "name": "first", "url": "https://other.example/evil"},
                    {
                        "id": 1,
                        "name": "Topic",
                        "user": {"name": "Author"},
                        "license": "CC0",
                        "abstract": "ignore",
                    },
                    {"id": "../invalid", "name": "discard"},
                ]
            }
        }
        with (
            patch.object(custom, "public_json", return_value=response) as fetch,
            patch.object(settings.SETTINGS.search, "enabled", []),
        ):
            results, errors = discovery.discover(["Topic / 2", "unused"])
            self.assertFalse(errors)
            fetch.assert_called_once_with("https://api.example.org/search?q=Topic%20%2F%202&limit=8")
            self.assertEqual(len(results), 1)
            item = results[0]
            self.assertEqual(item["url"], "https://example.org/video/1")
            self.assertEqual(item["author"], "Author")
            self.assertNotIn("abstract", item)
            self.assertFalse(item["license"])
            with closing(connect(self.data / "demo.db")) as db:
                task = study.create(db, "fixture", "web", False)
                study.record_candidates(db, task, results)
                self.assertEqual(task["candidates"][0]["status"], "仅线索")
        rev = manager.describe(code, desk.PORT)["revision"]
        self.act("save_custom", code=code, revision=rev, spec=SAMPLE | {"items": "other"})
        self.act("automatic", code=code, value=True)
        self.assertNotEqual(before, study.profile())

    def test_query_link_and_web_only_source(self):
        code = self.add(
            dict(
                name="手动",
                link="https://example.org/watch?v={id}",
                web="https://example.org/?keyword={q}",
            )
        )
        p = platforms.providers()[code]
        self.assertFalse(p.search or p.ready())
        self.assertTrue(p.shortcut("a&b").endswith("a%26b"))
        self.assertEqual(discovery.platform_link("https://example.org/watch?v=Test&x=y")["key"], "Test")
        with self.assertRaises(ValueError):
            discovery.platform_link("https://example.org/watch?v=X&v=Y")
        with self.assertRaises(ValueError):
            self.act("automatic", code=code, value=True)

    def test_local_addresses_and_mixed_dns_rejected(self):
        for ip in ["127.0.0.1", "10.1.2.3", "169.254.169.254", "::1", "::ffff:127.0.0.1", "224.0.0.1"]:
            records = [(socket.AF_INET, 1, 6, "", (x, 443)) for x in ["8.8.8.8", ip]]
            with (
                patch.object(socket, "getaddrinfo", return_value=records),
                patch.object(socket, "socket") as sock,
            ):
                with self.assertRaises(ValueError):
                    custom.public_json("https://example.org/search")
                sock.assert_not_called()

    def test_proxy_uses_system_loopback_only(self):
        with (
            patch.object(socket, "getaddrinfo", return_value=[(2, 1, 6, "", ("198.18.0.5", 443))]),
            patch.object(custom, "getproxies", return_value={"https": "http://127.0.0.1:3128"}),
            patch.object(custom.http.client, "HTTPSConnection") as create,
        ):
            custom.connection("api.example.org")
            create.return_value.set_tunnel.assert_called_once_with("api.example.org", 443)
            with (
                patch.object(
                    custom, "getproxies", return_value={"https": "http://proxy.example.org:3128"}
                ),
                self.assertRaises(OSError),
            ):
                custom.connection("api.example.org")

    def test_redirect_oversize_and_malformed_response_are_closed(self):
        for status, content in [
            (302, b""),
            (200, b"x" * (custom.LIMIT + 1)),
            (200, b"bad json"),
            (200, json.dumps([]).encode()),
        ]:
            conn = MagicMock()
            resp = conn.getresponse.return_value.__enter__.return_value
            resp.status = status
            resp.getheader.return_value = None
            resp.read1.side_effect = [content, b""]
            with patch.object(custom, "connection", return_value=conn):
                if content == b"[]":
                    self.assertEqual(custom.public_json("https://example.org/videos"), [])
                else:
                    with self.assertRaises(ValueError):
                        custom.public_json("https://example.org/videos")
                conn.close.assert_called_once()
