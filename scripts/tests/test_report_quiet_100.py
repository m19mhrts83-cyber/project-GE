#!/usr/bin/env python3
"""100室（111/114/116）の #report の出し分け（2026-12-11 新ルール）。Slack 送信なし・架空の値のみ。"""
from __future__ import annotations

import argparse
import io
import importlib
import os
import sys
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "scripts"))

import jarvis_report_quiet_100 as quiet  # noqa: E402
import jarvis_partner_slack_report as p111  # noqa: E402
import jarvis_mail_action_slack_post as ma  # noqa: E402
import jarvis_property_gate_114 as g114  # noqa: E402

ROLLBACK = {quiet.ROLLBACK_ENV: "0"}


def _args111(**kw):
    base = dict(frame="day", gmail=0, chatwork=0, line=0, other=0, failures="なし", next="", note="",
                force=False, dry_run=False)
    base.update(kw)
    return argparse.Namespace(**base)


class ConfigTest(unittest.TestCase):
    def test_channel_ids(self):
        import jarvis_personal_config as config
        try:
            with mock.patch.dict(os.environ, {
                "SLACK_CHANNEL_REPORT": "report-test-channel",
                "SLACK_CHANNEL_AI_HUB": "hub-test-channel",
            }):
                importlib.reload(quiet)
                self.assertEqual(quiet.REPORT_CHANNEL_ID, "report-test-channel")
                self.assertEqual(quiet.AI_HUB_CHANNEL_ID, "hub-test-channel")
            with mock.patch.dict(os.environ, {}, clear=True), \
                    mock.patch.object(config.Path, "read_text", side_effect=OSError):
                importlib.reload(quiet)
                self.assertEqual(quiet.REPORT_CHANNEL_ID, "")
                self.assertEqual(quiet.AI_HUB_CHANNEL_ID, "")
        finally:
            importlib.reload(quiet)

    def test_clip_lines(self):
        self.assertEqual(quiet.clip_lines("a\n\nb"), "a\nb")
        out = quiet.clip_lines("\n".join(str(i) for i in range(8)))
        self.assertEqual(len(out.splitlines()), 5)
        self.assertIn("ほか 4行", out)

    def test_rollback_env(self):
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop(quiet.ROLLBACK_ENV, None)
            self.assertTrue(quiet.quiet_on())
        with mock.patch.dict(os.environ, ROLLBACK):
            self.assertFalse(quiet.quiet_on())


class P111Test(unittest.TestCase):
    def setUp(self):
        os.environ.pop(quiet.ROLLBACK_ENV, None)

    def test_green_not_posted(self):
        self.assertFalse(p111.should_post(_args111(chatwork=6)))

    def test_failure_posted(self):
        self.assertTrue(p111.should_post(_args111(failures="gmail exit=1")))

    def test_rollback_posts_green(self):
        with mock.patch.dict(os.environ, ROLLBACK):
            self.assertTrue(p111.should_post(_args111(chatwork=6)))

    def test_main_green_skips_slack(self):
        argv = ["x", "--frame", "day", "--chatwork", "6"]
        buf = io.StringIO()
        with mock.patch.object(sys, "argv", argv), mock.patch.object(p111, "_archive_report") as arc, \
                mock.patch.object(p111.subprocess, "run") as run, redirect_stdout(buf):
            self.assertEqual(p111.main(), 0)
        run.assert_not_called()
        arc.assert_called_once()
        self.assertIn("#report に出さない", buf.getvalue())

    def test_main_failure_posts_report(self):
        argv = ["x", "--frame", "night", "--failures", "line exit=2", "--force"]
        with mock.patch.object(sys, "argv", argv), mock.patch.object(p111, "_archive_report"), \
                mock.patch.object(p111.subprocess, "run", return_value=mock.Mock(returncode=0)) as run, \
                redirect_stdout(io.StringIO()):
            self.assertEqual(p111.main(), 0)
        cmd = run.call_args[0][0]
        self.assertEqual(cmd[cmd.index("--channel") + 1], "report")
        text = cmd[cmd.index("--text") + 1]
        self.assertTrue(text.startswith("⚠️"))
        self.assertLessEqual(len(text.splitlines()), quiet.REPORT_MAX_LINES)


class P116Test(unittest.TestCase):
    def setUp(self):
        os.environ.pop(quiet.ROLLBACK_ENV, None)

    def test_zero_line_not_due(self):
        self.assertFalse(ma.morning_zero_line_due(morning=True, from_triage=True, posted=0, final_rows=0))

    def test_zero_line_rollback(self):
        with mock.patch.dict(os.environ, ROLLBACK):
            self.assertTrue(ma.morning_zero_line_due(morning=True, from_triage=True, posted=0, final_rows=0))


class P114CTest(unittest.TestCase):
    def setUp(self):
        os.environ.pop(quiet.ROLLBACK_ENV, None)

    def test_c_goes_to_hub_thread_not_report(self):
        st: dict = {}
        with mock.patch.object(quiet, "post_hub_thread",
                               return_value={"ok": True, "parent_ts": "111.1", "ts": "111.2"}) as hub, \
                mock.patch.object(g114, "post_slack") as rep:
            pr = g114.post_c_digest(st, "C summary", dry_run=False)
        rep.assert_not_called()
        self.assertTrue(pr["ok"])
        self.assertEqual(hub.call_args.kwargs["parent_ts"], "")
        self.assertEqual(st["digest_c_hub"]["parent_ts"], "111.1")

    def test_c_reuses_today_parent(self):
        st = {"digest_c_hub": {"date": g114.now_jst_date(), "parent_ts": "222.1"}}
        with mock.patch.object(quiet, "post_hub_thread",
                               return_value={"ok": True, "parent_ts": "222.1", "ts": "222.3"}) as hub:
            g114.post_c_digest(st, "C summary", dry_run=False)
        self.assertEqual(hub.call_args.kwargs["parent_ts"], "222.1")

    def test_c_rollback_to_report(self):
        with mock.patch.dict(os.environ, ROLLBACK), \
                mock.patch.object(g114, "post_slack", return_value={"ok": True}) as rep:
            g114.post_c_digest({}, "C summary", dry_run=False)
        self.assertEqual(rep.call_args[0][0], "report")


class HubThreadTest(unittest.TestCase):
    def setUp(self):
        p = mock.patch.object(quiet, "AI_HUB_CHANNEL_ID", "hub-test-channel")
        p.start()
        self.addCleanup(p.stop)

    def test_missing_channel_does_not_post(self):
        for dry_run in (False, True):
            err = io.StringIO()
            with mock.patch.object(quiet, "AI_HUB_CHANNEL_ID", ""), redirect_stderr(err), \
                    mock.patch.object(quiet, "_post") as post:
                pr = quiet.post_hub_thread("x", agent="114", agent_label="114", day="d", dry_run=dry_run)
            post.assert_not_called()
            self.assertFalse(pr["ok"])
            self.assertIn("SLACK_CHANNEL_AI_HUB", err.getvalue())

    def test_no_token_does_not_post(self):
        with mock.patch.dict(os.environ, {"SLACK_CAPTAIN_BOT_TOKEN": "", "SLACK_BOT_TOKEN": ""}), \
                mock.patch.object(quiet, "_post") as post:
            pr = quiet.post_hub_thread("x", agent="114", agent_label="114", day="2026-12-11")
        post.assert_not_called()
        self.assertFalse(pr["ok"])

    def test_parent_then_reply(self):
        calls = []

        def fake(tok, body):
            calls.append(body)
            return {"ok": True, "ts": f"9.{len(calls)}", "error": ""}

        with mock.patch.dict(os.environ, {"SLACK_CAPTAIN_BOT_TOKEN": "xoxb-test"}), \
                mock.patch.object(quiet, "_post", side_effect=fake), \
                mock.patch("jarvis_slack_captain.face_fields", return_value={}):
            pr = quiet.post_hub_thread("\n".join("abcdefg"), agent="114", agent_label="114", day="2026-12-11")
        self.assertEqual(len(calls), 2)
        self.assertTrue(all(c["channel"] == quiet.AI_HUB_CHANNEL_ID for c in calls))
        self.assertNotIn("thread_ts", calls[0])
        self.assertEqual(calls[1]["thread_ts"], "9.1")
        self.assertLessEqual(len(calls[1]["text"].splitlines()), 5)
        self.assertEqual(pr["parent_ts"], "9.1")

    def test_dry_run(self):
        buf = io.StringIO()
        with redirect_stdout(buf):
            pr = quiet.post_hub_thread("x", agent="114", agent_label="114", day="d", dry_run=True)
        self.assertTrue(pr["ok"])
        self.assertIn(f"#ai-hub({quiet.AI_HUB_CHANNEL_ID})", buf.getvalue())


if __name__ == "__main__":
    unittest.main()
