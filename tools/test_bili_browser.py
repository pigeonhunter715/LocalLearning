"""Bilibili login lifecycle with a disposable profile, no user session or network."""

import contextlib
import json
import os
import subprocess
import sys
import threading
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import MagicMock, patch
from urllib.parse import urlsplit

import backup
import desk
import study
from fastapi.testclient import TestClient
from platforms import bili_browser as browser
from platforms import bilibili, manager, vault
from settings import ROOT


class BrowserLogin(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name).resolve()
        for replacement in (
            patch.object(vault, "HOME", self.home),
            patch.object(browser, "_pending", None),
            patch.object(browser, "_message", ""),
        ):
            replacement.start()
            self.addCleanup(replacement.stop)
        self.addCleanup(browser.cancel, True)

    def act(self, op, **fields):
        return manager.act(dict(code="bili", op=op, **fields), desk.PORT)

    def login(self):
        with patch.object(browser, "_interactive", return_value="测试用户"):
            self.act("web_login")
            self.wait_finish()
        self.assertEqual(browser.status()["account"]["name"], "测试用户")

    def wait_finish(self):
        with browser._lock:
            attempt = browser._pending
        if attempt:
            attempt.worker.join(4)
        self.assertFalse(browser.status()["waiting"])

    def test_desk_guard_and_disabled_platform(self):
        with contextlib.closing(
            TestClient(desk.app, base_url=f"http://127.0.0.1:{desk.PORT}")
        ) as client:
            body = dict(op="web_login", code="bili")
            self.assertEqual(client.post("/api/platforms", json=body).status_code, 403)
            self.assertEqual(
                client.post(
                    "/api/platforms",
                    json=body,
                    headers={"X-Desk": desk.KEY, "Sec-Fetch-Site": "cross-site"},
                ).status_code,
                403,
            )
        self.act("enabled", value=False)
        with self.assertRaises(ValueError):
            self.act("web_login")
        self.assertFalse(browser._root().exists())

    def test_official_site_projection_and_false_positive_denial(self):
        page = MagicMock()
        page.url = "https://www.bilibili.com/"
        page.evaluate.return_value = "<b>测试用户</b>"
        self.assertEqual(browser._identity(page), "测试用户")
        page.evaluate.return_value = False
        self.assertEqual(browser._identity(page), "")
        page.evaluate.return_value = None
        with self.assertRaises(browser.BrowserError):
            browser._identity(page)
        page.evaluate.reset_mock()
        for url in [
            "http://www.bilibili.com/",
            "https://www.bilibili.com.example.com/",
            "https://passport.bilibili.com/login",
        ]:
            page.url = url
            with self.assertRaises(browser.BrowserError):
                browser._identity(page)
        page.evaluate.assert_not_called()
        self.assertEqual(urlsplit(browser.LOGIN).hostname, "passport.bilibili.com")

    def test_window_auto_completion_and_manual_check(self):
        for manual in [False, True]:
            with patch.object(browser, "_window") as window:
                page = window.return_value.__enter__.return_value
                page.is_closed.return_value = False
                page.url = browser.LOGIN if manual else browser.HOME
                page.goto.return_value.status = 200
                page.evaluate.return_value = "已确认"
                probe = page.context.new_page.return_value
                probe.goto.return_value.status = 200
                probe.url = browser.HOME
                probe.evaluate.return_value = "已确认"
                attempt = browser.Attempt()
                if manual:
                    attempt.check.set()
                self.assertEqual(browser._interactive(attempt), "已确认")
                window.assert_called_once_with(True)
                self.assertEqual(page.goto.call_args.args[0], browser.LOGIN)
                if manual:
                    page.evaluate.assert_not_called()
                    probe.close.assert_called_once()
                page.fill.assert_not_called()

    def test_cancel_or_disable_cannot_reactivate_even_after_late_success(self):
        for op in ("web_cancel", "enabled"):
            ready, release = threading.Event(), threading.Event()

            def late(_):
                ready.set()
                release.wait(3)
                return "不应保存"

            with patch.object(browser, "_interactive", side_effect=late):
                self.act("web_login")
                self.assertTrue(ready.wait(3))
                with self.assertRaises(ValueError):
                    self.act("web_login")
                self.act(op, value=False)
                release.set()
                self.wait_finish()
            self.assertIsNone(browser.status()["account"])
            self.assertFalse(browser._root().exists())

    def test_profile_is_local_and_separate_from_developer_grant(self):
        self.act("automatic", value=True)
        before = study.profile()
        self.login()
        saved = study.profile()
        self.assertNotEqual(before, saved)
        self.assertIsNone(vault.read("bili")["account"])
        self.assertNotIn("测试用户".encode(), vault.path().read_bytes())
        (browser._root() / "private-test").write_bytes(b"private")
        (self.home / "samples").mkdir()
        (self.home / "samples" / "hello.txt").write_text("ok")
        destination = backup.snapshot(self.home)
        self.assertFalse(list(destination.rglob("private-test")))
        result = subprocess.check_output(
            [
                sys.executable,
                "-B",
                "-c",
                'import sys;sys.path.insert(0,"tools");from platforms import bili_browser as w;print(bool(w.status()["account"]))',
            ],
            cwd=ROOT,
            env={**os.environ, "ZHIYING_HOME": str(self.home)},
            text=True,
        )
        self.assertEqual(result.strip(), "True")
        self.act("forget")
        self.assertTrue(browser.status()["account"])
        self.act("web_forget")
        self.assertFalse(browser._root().exists())
        self.assertIsNone(browser.status()["account"])
        self.assertEqual(before, study.profile())

    def test_verified_website_search_uses_canonical_bv_only(self):
        self.login()
        self.assertFalse(manager.describe("bili", desk.PORT)["automatic"])
        with (
            patch.object(browser, "_window") as window,
            patch.object(bilibili.accounts, "remote") as api,
        ):
            page = window.return_value.__enter__.return_value
            page.url = "https://search.bilibili.com/all?keyword=example"
            page.goto.return_value.status = 200
            page.evaluate.return_value = "测试用户"
            rows = [
                {
                    "href": "https://www.bilibili.com/zh-Hans/video/BV1GJ411x7h7/?ref=sample",
                    "title": "视频",
                },
                {"href": "https://www.bilibili.com/video/BV1GJ411x7h7", "title": "同一条"},
                {"href": "https://elsewhere.invalid/video/BV1GJ411x7h8", "title": "外站"},
                {"href": "https://www.bilibili.com/video/invalid", "title": "无效编号"},
            ]
            page.locator.return_value.evaluate_all.return_value = rows
            results = bilibili.search("a&b")
            api.assert_not_called()
            self.assertEqual(
                page.goto.call_args.args[0], "https://search.bilibili.com/all?keyword=a%26b"
            )
            self.assertEqual(len(results), 1)
            self.assertEqual(results[0]["url"], "https://www.bilibili.com/video/BV1GJ411x7h7")
            self.assertEqual(results[0]["license"], "")
            window.assert_called_once_with(False)

    def test_expired_session_is_marked_and_transport_error_is_redacted(self):
        self.login()
        with patch.object(browser, "_window") as window:
            page = window.return_value.__enter__.return_value
            page.url = browser.HOME
            page.goto.return_value.status = 200
            page.evaluate.return_value = False
            self.assertFalse(self.act("test", kind="browser")["ok"])
            self.assertTrue(browser.status()["account"]["expired"])
            self.assertIn("bili", manager.warnings())
            page.evaluate.side_effect = RuntimeError("private-fixture")
            result = self.act("test", kind="browser")
            self.assertFalse(result["ok"])
            self.assertNotIn("private-fixture", json.dumps(result))

    def test_timeout_and_failure_clean_up_without_disclosing_page_content(self):
        for error in [RuntimeError("private-fixture"), browser.BrowserError("登录超时")]:
            with patch.object(browser, "_interactive", side_effect=error):
                self.act("web_login")
                self.wait_finish()
            state = browser.status()
            self.assertNotIn("private-fixture", state["message"])
            self.assertFalse(state["account"])
            self.assertFalse(browser._root().exists())

    def test_profile_lock_and_directory_ownership(self):
        with browser._exclusive():
            with self.assertRaises(browser.BrowserError):
                self.act("web_forget")
        root = browser._root()
        root.mkdir()
        unrelated = root / "other.txt"
        unrelated.write_text("keep")
        with self.assertRaises(browser.BrowserError):
            self.act("web_forget")
        self.assertEqual(unrelated.read_text(), "keep")
