"""Platform management uses disposable stores and synthetic OAuth responses only."""

import base64
import hashlib
import hmac
import io
import json
import os
import subprocess
import sys
import time
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.parse import parse_qs, urlsplit

import backup
import desk
import discovery
import platforms
from fastapi.testclient import TestClient
from platforms import accounts, manager, tracks, vault, youtube
from settings import ROOT

SECRET = "placeholder-client-secret"
ACCESS = "placeholder-access-token"
REFRESH = "placeholder-refresh-token"
KEY = "fixture-api-key-not-for-network"
TOKEN = dict(access_token=ACCESS, refresh_token=REFRESH, expires_in=3600)
APP = dict(client="demo.apps.googleusercontent.com", secret=SECRET)
CHANNEL = {"items": [{"snippet": {"title": "测试频道"}}]}


class PlatformSettings(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        for mock in (
            patch.object(vault, "HOME", self.home),
            patch.dict(os.environ, YOUTUBE_API_KEY=""),
            patch.object(accounts, "_pending", {}),
            patch.object(accounts, "_outcomes", {}),
        ):
            mock.start()
            self.addCleanup(mock.stop)
        self.http = TestClient(desk.app, base_url=f"http://127.0.0.1:{desk.PORT}")
        self.addCleanup(self.http.close)
        self.headers = {"X-Desk": desk.KEY}

    def act(self, op, code="youtube", **fields):
        return manager.act(dict(code=code, op=op, **fields), desk.PORT)

    def start(self, code="youtube", **fields):
        result = self.act("begin", code, **APP, **fields)
        self.assertNotIn(SECRET, json.dumps(result))
        query = parse_qs(urlsplit(result["url"]).query)
        self.assertEqual(result["manual"], bool(fields.get("callback")))
        return {k: v[0] for k, v in query.items()}

    def connect(self):
        auth = self.start()
        with patch.object(accounts, "remote", side_effect=[TOKEN, CHANNEL]) as api:
            accounts.complete("youtube", {"code": "once", "state": auth["state"]})
        challenge = (
            base64.urlsafe_b64encode(
                hashlib.sha256(api.call_args_list[0].kwargs["form"]["code_verifier"].encode()).digest()
            )
            .rstrip(b"=")
            .decode()
        )
        self.assertEqual(challenge, auth["code_challenge"])
        self.assertEqual(auth["scope"], accounts.SCOPE)
        self.assertEqual(auth["redirect_uri"], f"http://127.0.0.1:{desk.PORT}/oauth/youtube")

    def test_platform_api_requires_local_session(self):
        for method in ("GET", "POST"):
            self.assertEqual(self.http.request(method, "/api/platforms").status_code, 403)
        self.assertEqual(
            self.http.get(
                "/api/platforms", headers={**self.headers, "Sec-Fetch-Site": "cross-site"}
            ).status_code,
            403,
        )
        self.assertEqual(self.http.get("/api/platforms", headers=self.headers).status_code, 200)
        self.assertEqual(
            self.http.post(
                "/api/platforms", json=dict(code="unknown", op="key", key=KEY), headers=self.headers
            ).status_code,
            400,
        )
        self.assertEqual(
            self.http.get("/oauth/bili", headers={"Host": "remote.invalid"}).status_code, 403
        )
        self.assertFalse(vault.path().exists())

    def test_key_saved_encrypted_and_shared_with_worker(self):
        self.assertFalse(platforms.ALL["youtube"].ready())
        with self.assertRaises(ValueError):
            self.act("key", key="invalid")
        response = self.http.post(
            "/api/platforms", json=dict(code="youtube", op="key", key=KEY), headers=self.headers
        )
        self.assertEqual(response.status_code, 200)
        self.assertNotIn(KEY, response.text)
        self.assertNotIn(KEY.encode(), vault.path().read_bytes())
        self.assertTrue(platforms.ALL["youtube"].ready())
        out = subprocess.check_output(
            [
                sys.executable,
                "-B",
                "-c",
                'import sys,hashlib;sys.path.insert(0,"tools");from platforms import vault;print(hashlib.sha256(vault.youtube_key(vault.read("youtube")).encode()).hexdigest())',
            ],
            cwd=ROOT,
            env={**os.environ, "ZHIYING_HOME": str(self.home)},
            text=True,
        )
        self.assertEqual(out.strip(), hashlib.sha256(KEY.encode()).hexdigest())
        with patch.object(accounts, "remote", return_value={"items": []}) as remote:
            self.assertTrue(self.act("test", kind="search")["ok"])
            self.assertEqual(remote.call_args.kwargs["headers"], {"X-Goog-Api-Key": KEY})
            self.assertNotIn(KEY, str(remote.call_args.kwargs["query"]))
        with patch.dict(os.environ, YOUTUBE_API_KEY="alternate"):
            self.assertEqual(vault.youtube_key(vault.read("youtube")), KEY)
            self.assertEqual(self.act("clear_key")["item"]["key"], "env")
        self.assertFalse(platforms.ALL["youtube"].ready())

    def test_no_credentials_in_snapshots(self):
        self.act("key", key=KEY)
        self.connect()
        (self.home / "samples").mkdir()
        (self.home / "samples" / "fixture.txt").write_text("hello")
        dest = backup.snapshot(self.home)
        self.assertFalse(list(dest.rglob("platforms.local.db")))
        for token in (KEY, SECRET, ACCESS, REFRESH):
            self.assertNotIn(token, json.dumps(manager.overview(desk.PORT)))
            self.assertNotIn(token.encode(), vault.path().read_bytes())
        with self.assertRaises(ValueError):
            vault.reveal("bili", "oauth", vault.read("youtube")["account"])

    def test_oauth_exchange_refresh_disconnect(self):
        self.connect()
        self.assertTrue(platforms.ALL["youtube"].ready())
        with patch.object(accounts, "remote", return_value={"items": []}) as remote:
            youtube.youtube("tutorial")
            self.assertEqual(remote.call_args.kwargs["headers"]["Authorization"], "Bearer " + ACCESS)
        with patch.object(
            accounts, "remote", return_value={"access_token": "updated-access", "expires_in": 7200}
        ) as api:
            self.act("refresh")
            self.assertEqual(api.call_args.kwargs["form"]["refresh_token"], REFRESH)
        self.assertEqual(accounts.access("youtube")["access_token"], "updated-access")
        self.assertEqual(accounts.access("youtube")["refresh_token"], REFRESH)
        self.act("forget")
        self.assertFalse(platforms.ALL["youtube"].ready())
        self.assertFalse(vault.read("youtube")["account"])
        with self.assertRaises(ValueError):
            vault.account_save("youtube", dict(TOKEN, expires=time.time() + 300), 1)

    def test_revocation_and_alert_do_not_reenable_stale_credentials(self):
        self.connect()
        self.assertEqual(manager.warnings(), [])
        with patch.object(accounts, "remote", side_effect=accounts.Reconnect("授权已失效")):
            result = self.act("test", kind="account")
        self.assertFalse(result["ok"])
        self.assertTrue(result["recheck"])
        self.assertFalse(platforms.ALL["youtube"].ready())
        self.assertIn("youtube", manager.warnings())
        self.connect()
        self.assertTrue(platforms.ALL["youtube"].ready())
        self.assertEqual(manager.warnings(), [])

    def test_inflight_refresh_does_not_restore_disconnected_account(self):
        self.connect()

        def detached(*args, **kwargs):
            self.act("forget")
            return TOKEN

        with patch.object(accounts, "remote", side_effect=detached):
            with self.assertRaises(ValueError):
                self.act("refresh")
        self.assertFalse(vault.read("youtube")["account"])

    def test_callback_cross_origin_one_use_and_expiry(self):
        state = self.start()["state"]

        def callback(s):
            return self.http.get(
                "/oauth/youtube",
                params={"state": s, "code": "one-use-only"},
                headers={"Sec-Fetch-Site": "cross-site"},
                follow_redirects=False,
            )

        with patch.object(accounts, "remote", side_effect=[TOKEN, CHANNEL]) as remote:
            self.assertEqual(callback("wrong").headers["location"], "/oauth/result?ok=0")
            remote.assert_not_called()
            self.assertEqual(callback(state).headers["location"], "/oauth/result?ok=1")
            self.assertEqual(callback(state).headers["location"], "/oauth/result?ok=0")
            self.assertEqual(remote.call_count, 2)
        self.assertTrue(manager.describe("youtube", desk.PORT)["account"])
        expired = self.start()["state"]
        accounts._pending["youtube"]["expires"] = 0
        self.assertEqual(callback(expired).headers["location"], "/oauth/result?ok=0")
        self.assertIn("过期", accounts.status("youtube")["message"])
        self.assertTrue(manager.describe("youtube", desk.PORT)["account"])

    def test_cancel_disable_and_rejected_grants(self):
        for op in ("cancel", "enabled"):
            state = self.start()["state"]
            self.act(op, value=False)
            with self.assertRaises(ValueError):
                accounts.complete("youtube", dict(code="blocked", state=state))
            self.act("enabled", value=True)
        state = self.start()["state"]
        with patch.object(accounts, "remote", return_value=dict(TOKEN, scope="unrelated")):
            with self.assertRaises(ValueError):
                accounts.complete("youtube", dict(code="invalid", state=state))
        self.assertFalse(vault.read("youtube")["account"])

    def test_bili_callback_domain_and_signed_account(self):
        with self.assertRaises(ValueError):
            self.start("bili", callback="http://untrusted.test/cb")
        callback = "https://my.callback.example/cb"
        params = self.start("bili", callback=callback)
        self.assertEqual(params["gourl"], callback)
        suffix = "?state=" + params["state"] + "&code=one-use-only"
        with self.assertRaises(ValueError):
            self.act("finish", "bili", url=callback + ".wrong" + suffix)
        with patch.object(
            accounts, "remote", side_effect=[dict(TOKEN, scopes=["USER_INFO"]), dict(name="测试用户")]
        ) as remote:
            self.act("finish", "bili", url=callback + suffix)
            call = remote.call_args_list[0]
            self.assertEqual(call.args[0], accounts.BILI + "token")
            headers = remote.call_args_list[1].kwargs["headers"]
            self.assertEqual(headers["Access-Token"], ACCESS)
            data = "\n".join(f"{k}:{headers[k]}" for k in sorted(headers) if k.startswith("x-bili-"))
            self.assertEqual(
                headers["Authorization"],
                hmac.new(SECRET.encode(), data.encode(), hashlib.sha256).hexdigest(),
            )
        self.assertEqual(manager.describe("bili", desk.PORT)["account"]["label"], "测试用户")
        self.assertFalse(platforms.ALL["bili"].ready())
        with patch.object(accounts.time, "time", return_value=time.time() + 4000):
            with self.assertRaises(accounts.Reconnect):
                accounts.access("bili", renew=True)

    def test_opt_in_bili_search_and_platform_off(self):
        provider = platforms.ALL["bili"]
        self.assertFalse(provider.ready())
        self.act("automatic", "bili", value=True)
        self.assertTrue(provider.ready())
        item = dict(
            bvid="BV1GJ411x7h7", title="云<em>层</em>", author="示例", url="https://other.invalid"
        )
        data = dict(code=0, data=dict(result=[dict(item, bvid="bad"), item]))
        with (
            patch("platforms.bilibili.find_spec", return_value=None),
            patch.object(accounts, "remote", return_value=data) as api,
            patch.object(discovery, "enabled", return_value=[provider]),
        ):
            found, errors = discovery.discover(["云", "other"])
            self.assertFalse(errors)
            api.assert_called_once()
            self.assertEqual(found[0]["url"], "https://www.bilibili.com/video/BV1GJ411x7h7")
            self.assertNotIn("<", found[0]["title"])
            self.assertFalse(api.call_args.kwargs.get("headers"))
        self.act("enabled", "bili", value=False)
        self.assertFalse(tracks.supported("bili"))
        self.assertNotIn(provider, platforms.enabled())
        with self.assertRaises(ValueError):
            discovery.platform_link(found[0]["url"])
        self.assertFalse(self.act("test", "bili", kind="search")["ok"])
        self.act("enabled", "bili", value=True)
        self.assertTrue(provider.ready())

    def test_inspection_redaction_and_scope(self):
        url = "https://youtu.be/abcdefghijk?tracking=private"
        with patch.object(
            tracks, "inspect", return_value=(90000, {"video": [], "audio": [object()], "subtitle": []})
        ) as inspect:
            self.assertFalse(self.act("test", "bili", kind="media", url=url)["ok"])
            inspect.assert_not_called()
            result = self.act("test", kind="media", url=url)
            self.assertEqual(result["tracks"]["audio"], 1)
            self.assertNotIn("private", str(result))
        with (
            patch.object(
                tracks.subprocess,
                "run",
                return_value=subprocess.CompletedProcess(
                    [], 0, b'{"id":"abcdefghijk"}', b"Sign in to confirm"
                ),
            ) as proc,
            patch.object(tracks.shutil, "which", return_value="test"),
        ):
            value = self.act("test", kind="media", url=url)
            self.assertFalse(value["ok"])
            self.assertIn("登录", value["message"])
            self.assertNotIn("private", str(proc.call_args))

    def test_credential_transport_errors_are_sanitized(self):
        err = HTTPError(
            "https://example.invalid/?key=" + KEY, 403, "access denied", {}, io.BytesIO(KEY.encode())
        )
        with patch.object(accounts.request, "build_opener") as make:
            make.return_value.open.side_effect = err
            with self.assertRaises(ValueError) as exc:
                accounts.remote(accounts.SEARCH)
            self.assertNotIn(KEY, str(exc.exception))
        with self.assertRaises(ValueError):
            accounts.remote("https://example.invalid")
        with self.assertRaises(ValueError):
            accounts.NoRedirect().redirect_request(None, None, 302, "", {}, "https://example.invalid")
        with self.assertRaises(ValueError):
            self.act("enabled", "bili", value=1)
        with patch.object(platforms.SETTINGS.search, "enabled", ["bili"]):
            with self.assertRaises(ValueError):
                self.act("enabled", value=True)


if __name__ == "__main__":
    unittest.main()
