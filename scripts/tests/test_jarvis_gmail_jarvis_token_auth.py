"""jarvis_gmail_jarvis_token_auth.py のテスト（ネット・画面・本物の token なし）。

google の部品は偽物に差し替え、.env も読まない。メールと token は架空。
"""
from __future__ import annotations

import contextlib
import io
import json
import os
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import jarvis_gmail_jarvis_token_auth as mod  # noqa: E402

EMAIL = "bunshin@example.com"
SECRET = "SECRET-VALUE"


class FakeCreds:
    def __init__(self, *, valid=True, expired=False, refresh_token=SECRET, error=None):
        self.valid, self.expired, self.refresh_token, self.error = valid, expired, refresh_token, error
        self.refreshed = 0

    def refresh(self, _request):
        self.refreshed += 1
        if self.error:
            raise self.error
        self.valid, self.expired = True, False

    def to_json(self):
        return json.dumps({"token": SECRET, "refresh_token": self.refresh_token, "scopes": mod.GMAIL_SCOPES_215})


class Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.token = self.dir / "token.json"
        self.client = self.dir / "client.json"
        self.client.write_text("{}")
        self.conf = {
            "JARVIS_TODOIST_EMAIL": EMAIL,
            "GMAIL_TOKEN_JARVIS": str(self.token),
            "GMAIL_CREDENTIALS_PATH": str(self.client),
        }
        self.stored = FakeCreds()  # token ファイルから読める物
        self.fresh = FakeCreds()  # 同意で得られる物
        self.load = mock.Mock(side_effect=lambda *_: self.stored)
        self.flow = mock.Mock()
        self.flow.run_local_server.side_effect = lambda **_: self.fresh
        self.svc = mock.MagicMock()
        self.api = self.svc.users.return_value
        self.api.getProfile.return_value.execute.return_value = {"emailAddress": EMAIL}
        self.api.messages.return_value.list.return_value.execute.return_value = {"messages": [{"id": "1"}]}

        def module(name, **attrs):
            m = types.ModuleType(name)
            m.__dict__.update(attrs)
            return m

        fakes = {
            "google": module("google"),
            "google.auth": module("google.auth"),
            "google.auth.transport": module("google.auth.transport"),
            "google.auth.transport.requests": module("google.auth.transport.requests", Request=mock.Mock()),
            "google.oauth2": module("google.oauth2"),
            "google.oauth2.credentials": module(
                "google.oauth2.credentials", Credentials=mock.Mock(from_authorized_user_file=self.load)
            ),
            "google_auth_oauthlib": module("google_auth_oauthlib"),
            "google_auth_oauthlib.flow": module(
                "google_auth_oauthlib.flow",
                InstalledAppFlow=mock.Mock(from_client_secrets_file=mock.Mock(return_value=self.flow)),
            ),
            "googleapiclient": module("googleapiclient"),
            "googleapiclient.discovery": module(
                "googleapiclient.discovery", build=mock.Mock(return_value=self.svc)
            ),
        }
        for patcher in (
            mock.patch.dict(sys.modules, fakes),
            mock.patch.object(mod, "personal_value", side_effect=lambda key: self.conf.get(key, "")),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)

    def run_main(self, *argv):
        """(終了コード, 画面の文)。秘密とメールが出ていないことも毎回見る。"""
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(buf):
            code = mod.main(list(argv))
        out = buf.getvalue()
        self.assertNotIn(SECRET, out)
        self.assertNotIn(EMAIL, out)
        return code, out


class ConfigTests(Base):
    def test_defaults_are_in_manual_folder(self):
        self.conf.clear()
        self.assertEqual(mod.token_path(), mod.MANUAL / "token_jarvis.json")
        self.assertEqual(mod.credentials_path(), mod.MANUAL / "credentials.json")

    def test_home_is_expanded(self):
        with mock.patch.dict(os.environ, {"HOME": "/home/example"}):
            for raw in ("~/t.json", "$HOME/t.json"):
                self.conf["GMAIL_TOKEN_JARVIS"] = raw
                self.assertEqual(mod.token_path(), Path("/home/example/t.json"))

    def test_missing_email_stops_before_google(self):
        del self.conf["JARVIS_TODOIST_EMAIL"]
        code, out = self.run_main()
        self.assertEqual(code, 1)
        self.assertIn("JARVIS_TODOIST_EMAIL", out)
        self.flow.run_local_server.assert_not_called()

    def test_login_hint_wins_over_config(self):
        self.conf["JARVIS_TODOIST_EMAIL"] = "other@example.com"
        self.assertEqual(self.run_main("--login-hint", EMAIL)[0], 0)
        self.assertEqual(self.flow.run_local_server.call_args.kwargs["login_hint"], EMAIL)

    def test_missing_client_file(self):
        self.client.unlink()
        code, out = self.run_main()
        self.assertEqual(code, 1)
        self.assertIn("GMAIL_CREDENTIALS_PATH", out)


class ExistingTokenTests(Base):
    def setUp(self):
        super().setUp()
        self.token.write_text("old")

    def test_valid_token_is_not_rewritten_and_needs_no_client_file(self):
        self.client.unlink()
        self.assertEqual(self.run_main()[0], 0)
        self.assertEqual(self.token.read_text(), "old")
        self.flow.run_local_server.assert_not_called()

    def test_expired_token_is_refreshed_and_saved(self):
        self.stored = FakeCreds(valid=False, expired=True)
        self.assertEqual(self.run_main()[0], 0)
        self.assertEqual(json.loads(self.token.read_text())["refresh_token"], SECRET)
        self.flow.run_local_server.assert_not_called()

    def test_check_refreshes_in_memory_only(self):
        self.stored = FakeCreds(valid=False, expired=True)
        self.assertEqual(self.run_main("--check")[0], 0)
        self.assertEqual(self.stored.refreshed, 1)
        self.assertEqual(self.token.read_text(), "old")

    def test_refresh_failure_keeps_file_and_does_not_open_browser(self):
        self.stored = FakeCreds(valid=False, expired=True, error=RuntimeError(SECRET))
        code, out = self.run_main()
        self.assertEqual(code, 1)
        self.assertIn("--force", out)
        self.assertEqual(self.token.read_text(), "old")
        self.flow.run_local_server.assert_not_called()

    def test_broken_token_file(self):
        self.load.side_effect = ValueError(SECRET)
        code, out = self.run_main()
        self.assertEqual(code, 1)
        self.assertIn("ValueError", out)
        self.assertEqual(self.token.read_text(), "old")

    def test_other_account_returns_2(self):
        self.api.getProfile.return_value.execute.return_value = {"emailAddress": "x@example.com"}
        self.assertEqual(self.run_main()[0], 2)

    def test_search_failure(self):
        self.api.messages.return_value.list.return_value.execute.side_effect = OSError(SECRET)
        self.assertEqual(self.run_main()[0], 1)


class ConsentTests(Base):
    def test_first_time_saves_privately(self):
        code, out = self.run_main()
        self.assertEqual(code, 0)
        self.assertIn("saved: token.json", out)
        self.assertEqual(self.token.stat().st_mode & 0o777, 0o600)
        kwargs = self.flow.run_local_server.call_args.kwargs
        self.assertTrue(kwargs["open_browser"])
        self.assertEqual((kwargs["port"], kwargs["timeout_seconds"]), (0, 300))

    def test_auth_console_shows_url_without_browser(self):
        self.assertEqual(self.run_main("--auth-console", "--port", "8765", "--timeout", "5")[0], 0)
        kwargs = self.flow.run_local_server.call_args.kwargs
        self.assertFalse(kwargs["open_browser"])
        self.assertEqual((kwargs["port"], kwargs["timeout_seconds"]), (8765, 5))
        self.assertIn("https://example.com/a", kwargs["authorization_prompt_message"].format(url="https://example.com/a"))

    def test_force_replaces_token_and_tightens_mode(self):
        self.token.write_text("old")
        self.token.chmod(0o644)
        self.assertEqual(self.run_main("--force")[0], 0)
        self.load.assert_not_called()
        self.assertNotEqual(self.token.read_text(), "old")
        self.assertEqual(self.token.stat().st_mode & 0o777, 0o600)

    def test_wrong_account_is_not_saved(self):
        self.token.write_text("old")
        self.api.getProfile.return_value.execute.return_value = {"emailAddress": "x@example.com"}
        code, out = self.run_main("--force")
        self.assertEqual(code, 2)
        self.assertIn("保存していません", out)
        self.assertEqual(self.token.read_text(), "old")

    def test_unverified_account_is_not_saved(self):
        self.api.getProfile.return_value.execute.side_effect = OSError(SECRET)
        self.assertEqual(self.run_main()[0], 1)
        self.assertFalse(self.token.exists())

    def test_consent_failure_keeps_old_token(self):
        self.token.write_text("old")
        self.flow.run_local_server.side_effect = TimeoutError(SECRET)
        code, out = self.run_main("--force")
        self.assertEqual(code, 1)
        self.assertIn("TimeoutError", out)
        self.assertEqual(self.token.read_text(), "old")

    def test_check_never_opens_browser(self):
        self.assertEqual(self.run_main("--check")[0], 1)
        self.flow.run_local_server.assert_not_called()
        self.assertFalse(self.token.exists())

    def test_check_and_force_are_exclusive(self):
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as cm:
            mod.main(["--check", "--force"])
        self.assertEqual(cm.exception.code, 2)


if __name__ == "__main__":
    unittest.main()
