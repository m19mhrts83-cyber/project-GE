"""jarvis_grok_bucho_mail_apply.py のテスト（ネット・画面・本物の token なし）。

Gmail・台帳・Slack・子スクリプトは偽物、置き場は一時フォルダ、.env は読まない。id・件名は架空。
印（--mark）の反映の細部は test_grok_bucho_mail_*.py が見る。
"""
from __future__ import annotations

import base64
import contextlib
import io
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import jarvis_grok_bucho_mail_apply as mod  # noqa: E402
import jarvis_kurashift_vendor_list as ledger  # noqa: E402
from jarvis_personal_config import personal_value  # noqa: E402

KEY = "SECRET-VALUE"
MARK = "--mark sample-1 --status contacted"
SETTINGS = ("JARVIS_GROK_", "JARVIS_PYTHON", "JARVIS_VENDOR_OUTREACH_", "JARVIS_ENV_FILE", "COMM_INTAKE_")


def b64(text):
    return base64.urlsafe_b64encode(text.encode()).decode().rstrip("=")


def raw_mail(mid, body, *, labels=("INBOX", "UNREAD")):
    return {
        "id": mid,
        "labelIds": list(labels),
        "payload": {
            "headers": [{"name": "Subject", "value": "[Grok部長] 日報"},
                        {"name": "Date", "value": "Tue, 24 Nov 2026 23:30:00 +0000"}],
            "mimeType": "text/plain",
            "body": {"data": b64(body)},
        },
    }


def fake_gmail(*mails, labels=({"name": mod.BUCHO_LABEL, "id": "L1"},)):
    svc = mock.MagicMock()
    messages = svc.users.return_value.messages.return_value
    messages.list.return_value.execute.return_value = {"messages": [{"id": m["id"]} for m in mails]}
    by_id = {m["id"]: m for m in mails}
    messages.get.side_effect = lambda **kw: mock.Mock(execute=lambda: by_id[kw["id"]])
    label_api = svc.users.return_value.labels.return_value
    label_api.list.return_value.execute.return_value = {"labels": list(labels)}
    label_api.create.return_value.execute.return_value = {"id": "NEW"}
    return svc


class Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name).resolve()
        self.repo = self.home / "checkout"
        (self.repo / "scripts").mkdir(parents=True)
        self.state = self.repo / ".jarvis_state" / "grok_bucho_mail_apply.json"
        self.conf = {}
        self.run = mock.Mock(return_value=mock.Mock(returncode=0, stdout="", stderr=""))
        env = {k: v for k, v in os.environ.items() if not k.startswith(SETTINGS)}
        env["HOME"] = str(self.home)
        for patcher in (
            mock.patch.dict(os.environ, env, clear=True),
            mock.patch.object(mod, "REPO", self.repo),
            mock.patch.object(mod, "MANUAL", self.repo / "manual"),
            mock.patch.object(mod, "STATE_PATH", self.state),
            mock.patch.object(mod, "SLACK_POST", self.touch("scripts/slack_post.py")),
            mock.patch.object(mod, "personal_value", side_effect=lambda key: self.conf.get(key, "")),
            mock.patch.object(mod.subprocess, "run", self.run),
            mock.patch("urllib.request.urlopen", side_effect=AssertionError("ネットへ出ようとした")),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)

    def touch(self, rel, base=None):
        path = (base or self.repo) / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("")
        return path


class ChildPythonTests(Base):
    def test_setting_then_home_then_current(self):
        self.assertEqual(mod.child_python(), sys.executable)
        default = self.touch("selenium_env/venv/bin/python", self.home)
        self.assertEqual(mod.child_python(), str(default))
        custom = self.touch("py/bin/python", self.home)
        for raw in ("~/py/bin/python", "$HOME/py/bin/python", str(custom)):
            self.conf["JARVIS_PYTHON_MAC"] = raw
            self.assertEqual(mod.child_python(), str(custom))
        self.conf["JARVIS_PYTHON_MAC"] = "/no/such/python"
        self.assertEqual(mod.child_python(), str(default))

    def test_read_from_private_env_and_environment_wins(self):
        one, two = self.touch("one/python", self.home), self.touch("two/python", self.home)
        private = self.home / "personal.env"
        private.write_text(f'JARVIS_PYTHON_MAC="{one}"\n')
        with mock.patch.object(mod, "personal_value", personal_value):
            with mock.patch.dict(os.environ, {"JARVIS_ENV_FILE": str(private)}):
                self.assertEqual(mod.child_python(), str(one))
                with mock.patch.dict(os.environ, {"JARVIS_PYTHON_MAC": str(two)}):
                    self.assertEqual(mod.child_python(), str(two))


class ChildCallTests(Base):
    def test_notify_ops_command(self):
        self.assertTrue(mod.notify_ops("本文"))
        cmd = self.run.call_args.args[0]
        self.assertEqual(cmd[:4], [sys.executable, str(mod.SLACK_POST), "--channel", "ops"])
        self.assertIn("本文", cmd)

    def test_stall_runner_command_and_stops(self):
        stall = self.touch("scripts/jarvis_vendor_outreach_stall_runner.py")
        mod._soft_stall_evening_after_marks(0)
        with mock.patch.dict(os.environ, {"JARVIS_VENDOR_OUTREACH_STALL_DISABLE": "1"}):
            mod._soft_stall_evening_after_marks(1)
        self.run.assert_not_called()
        mod._soft_stall_evening_after_marks(1)
        self.assertEqual(self.run.call_args.args[0],
                         [sys.executable, str(stall), "--apply", "--evening", "--lane", "all"])

    def test_broken_setting_or_child_does_not_stop_the_import(self):
        self.touch("scripts/jarvis_vendor_outreach_stall_runner.py")
        for target in (mock.patch.object(mod, "child_python", side_effect=ValueError("bad quote")),
                       mock.patch.object(mod.subprocess, "run", side_effect=OSError("boom"))):
            with target, contextlib.redirect_stderr(io.StringIO()) as err:
                self.assertFalse(mod.notify_ops("本文"))
                mod._soft_stall_evening_after_marks(1)
            self.assertEqual(err.getvalue().count("soft-fail"), 2)


class ParseTests(Base):
    def test_plain_text_wins_over_html(self):
        html = {"mimeType": "text/html", "body": {"data": b64("<p>a &quot;b&quot;<br>c</p>")}}
        plain = {"mimeType": "text/plain", "body": {"data": b64("本文")}}
        self.assertEqual(mod.decode_body({"parts": [html, plain]}), "本文")
        self.assertEqual(mod.decode_body({"parts": [html]}), ' a "b"\nc\n')

    def test_mail_date_is_jst(self):
        self.assertEqual(mod.mail_date_jst("Tue, 24 Nov 2026 23:30:00 +0000"), "2026-11-25")
        self.assertIsNone(mod.mail_date_jst("not a date"))

    def test_state_missing_or_broken_starts_empty(self):
        self.assertEqual(mod.load_state()["processed_ids"], [])
        self.state.parent.mkdir()
        for text in ("{", "[]"):
            self.state.write_text(text)
            self.assertEqual(mod.load_state()["processed_ids"], [])

    def test_missing_token_is_reported_without_a_browser(self):
        with self.assertRaises(FileNotFoundError):
            mod.gmail_service()


class MainTests(Base):
    def setUp(self):
        super().setUp()
        self.marks = mock.Mock(side_effect=lambda text, *, dry_run, **kw: {
            "ok": True, "parsed": 1, "applied": 0 if dry_run else 1, "failed": 0})
        self.after = mock.Mock()
        for patcher in (mock.patch.object(ledger, "apply_marks_from_text", self.marks),
                        mock.patch.object(mod, "_soft_stall_evening_after_marks", self.after)):
            patcher.start()
            self.addCleanup(patcher.stop)

    def main(self, svc, *argv):
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.object(sys, "argv", ["bucho", *argv]), \
                mock.patch.object(mod, "gmail_service", return_value=svc), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = mod.main()
        self.assertNotIn(KEY, out.getvalue() + err.getvalue())
        line = next(x for x in out.getvalue().splitlines() if x.startswith("BUCHO_MAIL_APPLY:"))
        return code, json.loads(line.split(":", 1)[1])

    def modify(self, svc):
        return svc.users.return_value.messages.return_value.modify

    def test_default_is_dry_run_and_writes_nothing(self):
        for argv in ((), ("--dry-run",)):
            svc = fake_gmail(raw_mail("m1", MARK), labels=())
            code, got = self.main(svc, *argv)
            self.assertEqual((code, got["dry_run"], got["marks_parsed"], got["marks_applied"]), (0, True, 1, 0))
            self.assertTrue(self.marks.call_args.kwargs["dry_run"])
            self.modify(svc).assert_not_called()
            svc.users.return_value.labels.return_value.create.assert_not_called()
        self.assertFalse(self.state.exists())
        self.after.assert_not_called()

    def test_apply_records_archives_and_does_not_repeat(self):
        svc = fake_gmail(raw_mail("m1", MARK))
        code, got = self.main(svc, "--apply", "--days", "3")
        self.assertEqual((code, got["marks_applied"], got["archived"]), (0, 1, 1))
        query = svc.users.return_value.messages.return_value.list.call_args.kwargs["q"]
        self.assertEqual(query, 'subject:"[Grok部長]" newer_than:3d')
        self.assertEqual(self.marks.call_args.kwargs,
                         {"dry_run": False, "default_date": "2026-11-25", "source": "hawk"})
        self.modify(svc).assert_called_once_with(
            userId="me", id="m1", body={"removeLabelIds": ["INBOX", "UNREAD"], "addLabelIds": ["L1"]})
        self.assertEqual(json.loads(self.state.read_text())["processed_ids"], ["m1"])
        self.after.assert_called_once_with(1)

        code, got = self.main(fake_gmail(raw_mail("m1", MARK, labels=())), "--apply")
        self.assertEqual((code, got["messages_processed"], self.marks.call_count), (0, 0, 1))
        _, got = self.main(fake_gmail(raw_mail("m1", MARK, labels=())), "--apply", "--reprocess")
        self.assertEqual((got["messages_processed"], self.marks.call_count), (1, 2))

    def test_keep_inbox_setting(self):
        svc = fake_gmail(raw_mail("m1", MARK))
        with mock.patch.dict(os.environ, {"JARVIS_GROK_BUCHO_KEEP_INBOX": "1"}):
            self.main(svc, "--apply")
        self.modify(svc).assert_not_called()

    def test_relay_key_goes_only_to_the_header(self):
        env = {"JARVIS_GROK_INTAKE_RELAY": "1", "COMM_INTAKE_URL": "https://intake.example.com/",
               "COMM_INTAKE_KEY": KEY}
        reply = mock.MagicMock(status=200)
        reply.__enter__.return_value = reply
        reply.read.return_value = b'{"accepted": 1}'
        with mock.patch.dict(os.environ, env), \
                mock.patch("urllib.request.urlopen", return_value=reply) as urlopen:
            _, got = self.main(fake_gmail(raw_mail("m1", MARK)), "--dry-run")
            urlopen.assert_not_called()
            self.assertEqual(got["intake_relay"]["would_send"], 1)
            _, got = self.main(fake_gmail(raw_mail("m1", MARK)), "--apply")
        self.assertEqual(got["intake_relay"]["accepted"], 1)
        req = urlopen.call_args.args[0]
        self.assertEqual(req.get_header("Authorization"), f"Bearer {KEY}")
        self.assertNotIn(KEY.encode(), req.data)


class HandoverTests(unittest.TestCase):
    def test_no_personal_value_or_absolute_home_in_source(self):
        text = Path(mod.__file__).read_text(encoding="utf-8")
        self.assertIsNone(re.search(r"[\w.+-]+@[\w-]+\.\w+", text))
        self.assertIsNone(re.search(r"/Users/|/home/", text))

    def test_help_runs_from_any_folder(self):
        with tempfile.TemporaryDirectory() as d:
            r = subprocess.run([sys.executable, mod.__file__, "--help"], cwd=d, capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("--dry-run", r.stdout)


if __name__ == "__main__":
    unittest.main()
