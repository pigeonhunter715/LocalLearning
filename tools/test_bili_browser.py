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
        self.assertEqual(urlsplit(browser.HOME).hostname, "www.bilibili.com")

    def test_direct_edge_waits_for_close_before_verification(self):
        with (
            patch.object(browser, "_edge", return_value="edge-test.exe"),
            patch.object(browser.subprocess, "Popen") as spawn,
            patch.object(browser, "_window") as window,
            patch.object(browser, "_profile_child", return_value=None),
        ):
            proc = spawn.return_value
            proc.pid = 12345
            proc.returncode = 0
            proc.poll.side_effect = [None, 0]
            page = window.return_value.__enter__.return_value
            page.url = browser.HOME
            page.goto.return_value.status = 200
            page.evaluate.return_value = "已确认"
            with patch.object(
                browser.psutil, "Process", side_effect=browser.psutil.NoSuchProcess(12345)
            ):
                self.act("web_login")
                self.wait_finish()
            argv = spawn.call_args.args[0]
            self.assertEqual(argv[0], "edge-test.exe")
            self.assertEqual(argv[-1], browser.HOME)
            self.assertIn("--user-data-dir=" + str(browser._root()), argv)
            self.assertFalse(any("debugging" in a or "automation" in a for a in argv))
            self.assertEqual(proc.poll.call_count, 2)
            window.assert_called_once_with()
            self.assertEqual(browser.status()["account"]["name"], "已确认")

    def test_edge_handoff_tracks_only_matching_browser_until_close(self):
        path = browser._root()
        path.mkdir(parents=True)
        marker = path / ".native-pid"
        marker.write_text("12345")

        def edge(pid, parent, root, *args):
            proc = MagicMock(pid=pid, info={"ppid": parent, "name": "msedge.exe"})
            proc.cmdline.return_value = ["msedge.exe", f"--user-data-dir={root}", *args]
            return proc

        other = edge(11, 999, path)
        children = [
            other,
            edge(12, 12345, path / "other"),
            edge(13, 12345, path, "--type=renderer"),
            edge(14, 12345, path),
        ]
        with (
            patch.object(browser.psutil, "Process", side_effect=browser.psutil.NoSuchProcess(12345)),
            patch.object(browser.psutil, "process_iter", return_value=children),
        ):
            with self.assertRaises(browser.BrowserError):
                browser._require_closed(path)
            self.assertEqual(marker.read_text(), "14")
            other.cmdline.assert_not_called()
            self.assertFalse(browser._native_running(path))

    def test_recheck_cannot_start_verification_while_window_open(self):
        attempt = browser.Attempt(verify_only=True)
        attempt.check.set()
        with (
            patch.object(browser, "_native_running", return_value=True),
            patch.object(browser, "_window") as window,
            patch.object(browser, "_open_home") as launch,
            patch.object(attempt.stop, "wait", side_effect=[False, True]),
        ):
            self.assertEqual(browser._interactive(attempt), "")
            self.assertIn("请先关闭", attempt.message)
            window.assert_not_called()
            launch.assert_not_called()

    def test_reopen_always_uses_home_and_rechecks_existing_profile(self):
        self.login()
        previous = browser.status()["account"]["session"]
        root = browser._root()
        (root / "keep").write_text("test")
        with (
            patch.object(browser, "_edge", return_value="edge-test.exe"),
            patch.object(browser.subprocess, "Popen") as spawn,
            patch.object(browser, "_native_running", return_value=False),
            patch.object(browser, "_window") as window,
        ):
            proc = spawn.return_value
            proc.pid, proc.returncode = 12345, 0
            proc.poll.return_value = 0
            page = window.return_value.__enter__.return_value
            page.url = browser.HOME
            page.goto.return_value.status = 200
            page.evaluate.return_value = "核对完成"
            self.act("web_reopen")
            self.wait_finish()
            args = spawn.call_args.args[0]
            self.assertEqual(args[-1], "https://www.bilibili.com/")
            self.assertIn(f"--user-data-dir={root}", args)
            self.assertEqual(browser.status()["account"]["name"], "核对完成")
            self.assertNotEqual(browser.status()["account"]["session"], previous)
            page.evaluate.return_value = False
            self.act("web_reopen")
            self.wait_finish()
            self.assertTrue(browser.status()["pending_profile"])
            self.assertIsNone(browser.status()["account"])
            self.assertTrue((root / "keep").is_file())

    def test_reopen_launch_failure_preserves_login(self):
        self.login()
        with patch.object(browser, "_open_home", side_effect=OSError):
            self.act("web_reopen")
            self.wait_finish()
        self.assertEqual(browser.status()["account"]["name"], "测试用户")
        self.assertTrue(browser._owned(browser._root()))

    def test_failure_keeps_profile_for_explicit_recheck(self):
        def failed(_):
            (browser._root() / ".native-pid").write_text("12345")
            raise browser.BrowserError("暂时无法验证")

        with patch.object(browser, "_interactive", side_effect=failed):
            self.act("web_login")
            self.wait_finish()
        self.assertTrue(browser.status()["pending_profile"])
        self.assertIsNone(browser.status()["account"])
        with (
            patch.object(browser, "_open_home") as launch,
            patch.object(browser, "_window") as window,
            patch.object(browser, "_profile_child", return_value=None),
            patch.object(browser.psutil, "Process", side_effect=browser.psutil.NoSuchProcess(12345)),
        ):
            page = window.return_value.__enter__.return_value
            page.url = browser.HOME
            page.goto.return_value.status = 200
            page.evaluate.return_value = "重试成功"
            self.act("web_check")
            self.wait_finish()
            launch.assert_not_called()
        self.assertEqual(browser.status()["account"]["name"], "重试成功")

    def test_owned_native_window_prevents_concurrent_cleanup(self):
        path = browser._root()
        path.mkdir(parents=True)
        (path / ".owner").write_text(browser.OWNER)
        (path / ".native-pid").write_text("12345")
        with patch.object(browser.psutil, "Process") as process:
            process.return_value.name.return_value = "msedge.exe"
            process.return_value.cmdline.return_value = ["msedge.exe", f"--user-data-dir={path}"]
            with self.assertRaises(browser.BrowserError):
                self.act("web_forget")
            self.assertTrue(path.is_dir())
            process.return_value.cmdline.return_value = ["msedge.exe", "--user-data-dir=other"]
            with patch.object(browser, "_profile_child", return_value=None):
                self.assertFalse(browser._native_running(path))

    def test_guest_search_does_not_open_a_saved_profile(self):
        with (
            patch.object(browser, "_window") as window,
            patch.object(browser, "_identity") as identity,
            patch.object(bilibili, "find_spec", return_value=True),
        ):
            page = window.return_value.__enter__.return_value
            page.url = "https://search.bilibili.com/all?keyword=example"
            page.goto.return_value.status = 200
            page.locator.return_value.evaluate_all.return_value = [
                dict(
                    href="https://www.bilibili.com/zh-Hans/video/BV1GJ411x7h7/?ref=sample", title="视频"
                )
            ]
            result = self.act("test", kind="search")
            self.assertIn("免登录公开搜索返回 1 条", result["message"])
            window.assert_called_once_with(guest=True)
            identity.assert_not_called()
            self.assertFalse(browser._root().exists())
            self.assertFalse(manager.describe("bili", desk.PORT)["automatic"])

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
            window.assert_called_once_with()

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
