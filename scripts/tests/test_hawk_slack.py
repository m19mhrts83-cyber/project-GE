#!/usr/bin/env python3
"""ホーク Slack 経路のテスト（ネットワーク・キーチェーン不要）。"""
from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "scripts"))

import hawk_slack_lib as hawk  # noqa: E402
import hawk_slack_listener as lis  # noqa: E402
import jarvis_grok_slack_report_apply as g  # noqa: E402

WEB_OK = {"ok": True, "channel": "report"}


class PostRoutingTests(unittest.TestCase):
    def test_no_token_falls_back_to_webhook(self):
        with mock.patch.object(hawk, "get_bot_token", return_value=""), \
             mock.patch.object(g, "_post_webhook", return_value=WEB_OK) as w:
            r = g.post_slack("report", "x", dry_run=False)
        w.assert_called_once()
        self.assertTrue(r["ok"])

    def test_hawk_failure_falls_back_even_when_not_parallel(self):
        with mock.patch.dict(os.environ, {"HAWK_SLACK_PARALLEL": "0"}), \
             mock.patch.object(hawk, "post_as_hawk", return_value={"ok": False, "error": "x"}), \
             mock.patch.object(g, "_post_webhook", return_value=WEB_OK) as w:
            r = g.post_slack("report", "x", dry_run=False)
        w.assert_called_once()
        self.assertTrue(r["ok"])

    def test_parallel_posts_both(self):
        with mock.patch.dict(os.environ, {"HAWK_SLACK_PARALLEL": "1"}), \
             mock.patch.object(hawk, "post_as_hawk", return_value={"ok": True}) as h, \
             mock.patch.object(g, "_post_webhook", return_value=WEB_OK) as w:
            g.post_slack("hub", "x", dry_run=False)
        h.assert_called_once()
        w.assert_called_once()

    def test_not_parallel_hawk_only(self):
        with mock.patch.dict(os.environ, {"HAWK_SLACK_PARALLEL": "0"}), \
             mock.patch.object(hawk, "post_as_hawk", return_value={"ok": True}), \
             mock.patch.object(g, "_post_webhook", return_value=WEB_OK) as w:
            r = g.post_slack("ops", "x", dry_run=False)
        w.assert_not_called()
        self.assertTrue(r["ok"])

    def test_dry_run_logs_channel_and_identity(self):
        with mock.patch.object(hawk, "get_bot_token", return_value="x"), \
             mock.patch("sys.stderr") as err:
            g.post_slack("hub", "本文", dry_run=True)
        out = "".join(c.args[0] for c in err.write.call_args_list)
        self.assertIn("#ai-hub", out)
        self.assertIn("名義=ホーク", out)
        self.assertIn("Webhook", out)

    def test_dry_run_without_token_is_webhook_only_ok(self):
        with mock.patch.object(hawk, "get_bot_token", return_value=""):
            r = g.post_slack("report", "x", dry_run=True)
        self.assertTrue(r["ok"])


class FakeClient:
    def __init__(self):
        self.reactions, self.posts = [], []

    def reactions_add(self, **kw):
        self.reactions.append(kw)

    def chat_postMessage(self, **kw):
        self.posts.append(kw)


class ListenerTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.env = mock.patch.dict(os.environ, {"HAWK_SLACK_LOG_DIR": self.tmp.name})
        self.env.start()

    def tearDown(self):
        self.env.stop()
        self.tmp.cleanup()

    def ev(self, **kw):
        base = {"channel": "C1", "ts": "1.1", "user": "U0C7X79N4P7", "text": "<@UHAWK> hi"}
        base.update(kw)
        return base

    def test_queue_react_and_single_ack(self):
        c = FakeClient()
        self.assertEqual(lis.handle_mention(self.ev(), c, "UHAWK"), "queued")
        self.assertEqual(lis.handle_mention(self.ev(ts="1.2", thread_ts="1.1"), c, "UHAWK"), "queued")
        self.assertEqual(len(lis.read_queue()), 2)
        self.assertEqual(len(c.reactions), 2)
        self.assertEqual(len(c.posts), 1)
        self.assertIn("受け付けました", c.posts[0]["text"])

    def test_ignores_self_unknown_and_redelivery(self):
        c = FakeClient()
        self.assertTrue(lis.handle_mention(self.ev(user="UHAWK"), c, "UHAWK").startswith("ignored"))
        self.assertTrue(lis.handle_mention(self.ev(user="UXXXX"), c, "UHAWK").startswith("ignored"))
        lis.handle_mention(self.ev(), c, "UHAWK")
        self.assertTrue(lis.handle_mention(self.ev(), c, "UHAWK").startswith("ignored"))
        self.assertEqual(len(lis.read_queue()), 1)

    def test_bot_ping_pong_capped(self):
        c = FakeClient()
        for i in range(6):
            lis.handle_mention(self.ev(ts=f"2.{i}", thread_ts="2.0", user="U0CLH5AARJT", bot_id="B1"), c, "UHAWK")
        self.assertEqual(len(lis.read_queue()), lis.BOT_THREAD_CAP)

    def test_main_stops_without_tokens(self):
        with mock.patch.object(hawk, "get_bot_token", return_value=""), \
             mock.patch.object(hawk, "get_app_token", return_value=""), \
             mock.patch.object(sys, "argv", ["x"]), mock.patch("sys.stderr") as err:
            rc = lis.main()
        self.assertEqual(rc, 2)
        out = "".join(c.args[0] for c in err.write.call_args_list)
        self.assertIn("トークンが無いので起動しません", out)


if __name__ == "__main__":
    unittest.main()
