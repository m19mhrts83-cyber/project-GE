"""jarvis_grok_report_mail.py のテスト（ネット・画面・本物の token なし）。

Gmail は偽物、token は一時フォルダ、本物の .env は読まない。宛先・物件は架空。
"""
from __future__ import annotations

import base64
import contextlib
import email
import io
import json
import os
import sys
import tempfile
import unittest
from email.header import decode_header, make_header
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import jarvis_grok_report_mail as mod  # noqa: E402
from jarvis_personal_config import personal_value  # noqa: E402

TO = "estate@example.invalid"
OTHER = "other@example.invalid"
SECRET = "SECRET-VALUE"
BODY = "# 調査\n- 所在: 見本市見本町\n"


class Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.conf = {mod.TO_ENV: TO}
        self.svc = mock.MagicMock()
        users = self.svc.users.return_value
        users.getProfile.return_value.execute.return_value = {"emailAddress": "me@example.invalid"}
        self.send = users.messages.return_value.send
        self.send.return_value.execute.return_value = {"id": "g1", "threadId": "t1"}
        self.creds = mock.Mock(expired=False, refresh_token=SECRET)
        self.load = mock.Mock(return_value=self.creds)
        self.build = mock.Mock(return_value=self.svc)
        self.archive = mock.Mock()
        for patcher in (
            mock.patch.object(mod, "MANUAL", self.dir),
            mock.patch.object(mod, "personal_value", side_effect=lambda key: self.conf.get(key, "")),
            mock.patch.object(mod, "build", self.build),
            mock.patch.object(mod.Credentials, "from_authorized_user_file", self.load),
            mock.patch.object(mod, "apply_archive_bcc", self.archive),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)

    def token(self, name="token_m19m.json", **data):
        path = self.dir / name
        path.write_text(json.dumps({"refresh_token": SECRET, "scopes": mod.SCOPES, **data}))
        return path

    def main(self, *argv):
        self.out, self.err = io.StringIO(), io.StringIO()
        with mock.patch.object(sys, "argv", ["x", *argv]), \
                contextlib.redirect_stdout(self.out), contextlib.redirect_stderr(self.err):
            code = mod.main()
        self.assertNotIn(SECRET, self.out.getvalue() + self.err.getvalue())
        return code

    def result(self):
        line = next(x for x in self.out.getvalue().splitlines() if x.startswith("GROK_MAIL_RESULT:"))
        return json.loads(line.split(":", 1)[1])

    def sent(self):
        self.send.assert_called_once()
        self.assertEqual(self.send.call_args.kwargs["userId"], "me")
        return email.message_from_bytes(base64.urlsafe_b64decode(self.send.call_args.kwargs["body"]["raw"]))


class SendTests(Base):
    def test_send_goes_to_configured_address(self):
        path = self.token()
        self.assertEqual(self.main("--text", BODY, "--send"), 0)
        msg = self.sent()
        self.assertEqual(msg["to"], TO)
        self.assertEqual(str(make_header(decode_header(msg["subject"]))), "[Grok調査] 見本市見本町")
        text = msg.get_payload(decode=True).decode()
        self.assertTrue(text.startswith("---\nsource: grok_bot\nbot: 物件調査\nreport_id: "))
        self.assertTrue(text.endswith(BODY.strip()))
        self.assertEqual(self.load.call_args.args[0], str(path))
        self.archive.assert_not_called()
        self.assertEqual(self.result()["gmail_id"], "g1")

    def test_estate_token_adds_archive_bcc(self):
        path = self.token("token_estate.json")
        self.assertEqual(self.main("--text", BODY, "--from-account", "estate", "--send"), 0)
        self.assertEqual(self.load.call_args.args[0], str(path))
        self.assertEqual(self.archive.call_args.args[1], "me@example.invalid")
        self.send.assert_called_once()

    def test_to_option_and_file(self):
        self.token("token.json")  # m19m は旧名の token へ戻る
        report = self.dir / "r.md"
        report.write_text(BODY, encoding="utf-8")
        self.conf.clear()
        self.assertEqual(self.main("--file", str(report), "--to", OTHER, "--send"), 0)
        self.assertEqual(self.sent()["to"], OTHER)

    def test_expired_token_is_refreshed_and_saved(self):
        path = self.token()
        self.creds.expired = True
        save = mock.Mock()
        with mock.patch.dict(sys.modules, {"jarvis_google_token_save": mock.Mock(save_creds_keep_scopes=save)}):
            self.assertEqual(self.main("--text", BODY, "--send"), 0)
        self.creds.refresh.assert_called_once()
        save.assert_called_once_with(path, self.creds)

    def test_missing_token_does_not_send(self):
        with self.assertRaises(FileNotFoundError):
            self.main("--text", BODY, "--send")
        self.send.assert_not_called()


class NoSendTests(Base):
    def test_preview_dry_run_and_default_do_not_connect(self):
        for flags in (["--preview"], ["--dry-run"], ["--dry-run", "--send"], []):
            with self.subTest(flags=flags):
                self.assertEqual(self.main("--text", BODY, *flags), 0)
                self.assertEqual(self.result()["to"], TO)
        self.build.assert_not_called()
        self.load.assert_not_called()

    def test_preview_with_send_still_sends(self):
        self.token()
        self.assertEqual(self.main("--text", BODY, "--preview", "--send"), 0)
        self.send.assert_called_once()

    def test_no_recipient_stops_before_gmail(self):
        self.token()
        self.conf.clear()
        self.assertEqual(self.main("--text", BODY, "--send"), 2)
        self.assertIn(mod.TO_ENV, self.err.getvalue())
        self.build.assert_not_called()

    def test_no_body(self):
        with self.assertRaises(SystemExit) as cm:
            self.main("--send")
        self.assertNotIn(cm.exception.code, (0, None))


class CheckTests(Base):
    def test_ok_without_network_or_values(self):
        self.token()
        self.assertEqual(self.main("--check", "--send"), 0)
        self.assertNotIn(TO, self.out.getvalue())
        self.build.assert_not_called()
        self.load.assert_not_called()

    def test_problems(self):
        self.assertEqual(self.main("--check"), 1)  # token なし
        for data in ({"refresh_token": ""}, {"scopes": mod.SCOPES[:1]}):
            self.token(**data)
            self.assertEqual(self.main("--check"), 1)
        for broken in ("{", "[]"):
            (self.dir / "token_m19m.json").write_text(broken)
            self.assertEqual(self.main("--check"), 1)
        self.token()
        self.conf.clear()
        self.assertEqual(self.main("--check"), 1)
        self.assertIn(mod.TO_ENV, self.out.getvalue())


class TextAndConfigTests(Base):
    def test_header_is_not_doubled(self):
        text = "---\nsource: grok_bot\n---\n本文"
        self.assertEqual(mod.ensure_grok_header(text, None), text)
        self.assertIn("report_id: R1\n", mod.ensure_grok_header("本文", "R1"))

    def test_subject(self):
        self.assertEqual(mod.derive_subject("", "件名"), "[Grok調査] 件名")
        self.assertEqual(mod.derive_subject("", "[Grok調査] 件名"), "[Grok調査] 件名")
        self.assertEqual(mod.derive_subject("所在なし", None), "[Grok調査] 物件調査")
        self.assertEqual(len(mod.derive_subject("", "あ" * 300)), 180)

    def test_recipient_from_private_env_and_environment_wins(self):
        private = self.dir / "personal.env"
        private.write_text(f'{mod.TO_ENV}="{TO}"\n')
        with mock.patch.object(mod, "personal_value", personal_value), \
                mock.patch.dict(os.environ, {"JARVIS_ENV_FILE": str(private), mod.TO_ENV: ""}):
            self.assertEqual(mod.estate_to(), TO)
            os.environ[mod.TO_ENV] = OTHER
            self.assertEqual(mod.estate_to(), OTHER)


if __name__ == "__main__":
    unittest.main()
