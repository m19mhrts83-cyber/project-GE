"""物件判断カードは Slack のリンク展開を止めて投稿する（アイテム391）。

Yes/No の署名つきリンクを Slackbot-LinkExpanding が開かないよう、
Bot（chat.postMessage）・Webhook・CLI のどの経路でも unfurl_links / unfurl_media を false にする。
"""

from __future__ import annotations

import io
import json
import os
import sys
import unittest
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "scripts"))

import jarvis_property_gate_lib as lib  # noqa: E402


class _Resp(io.BytesIO):
    status = 200

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class NoUnfurlTest(unittest.TestCase):
    def _capture(self, body: bytes):
        sent: list[dict] = []

        def fake_urlopen(req, timeout=0):
            sent.append(json.loads(req.data.decode("utf-8")))
            return _Resp(body)

        return sent, fake_urlopen

    def test_bot_post_disables_unfurl(self):
        sent, fake = self._capture(b'{"ok": true, "ts": "1"}')
        with mock.patch.dict(os.environ, {"SLACK_BOT_TOKEN": "xoxb-test", "SLACK_CONSULT_CHANNEL_ID": "CTEST00001"}), \
                mock.patch.object(lib.captain, "face_fields", return_value={}), \
                mock.patch.object(lib.urllib.request, "urlopen", side_effect=fake):
            r = lib._post_slack_bot("t", [{"type": "section"}], dry_run=False)
        self.assertTrue(r["ok"])
        self.assertIs(sent[0]["unfurl_links"], False)
        self.assertIs(sent[0]["unfurl_media"], False)

    def test_webhook_blocks_post_disables_unfurl(self):
        sent, fake = self._capture(b"ok")
        cap = mock.Mock(sent=False, unknown=False, reason="disabled")
        with mock.patch.dict(os.environ, {"SLACK_WEBHOOK_AI_TEAM_CONSULT": "https://hooks.example/x"}), \
                mock.patch.object(lib.captain, "post_as_captain", return_value=cap) as pac, \
                mock.patch.object(lib.urllib.request, "urlopen", side_effect=fake):
            r = lib._post_slack_webhook("consult", "t", [{"type": "section"}], dry_run=False, username=None)
        self.assertTrue(r["ok"])
        # 隊長名義（chat.postMessage）に渡す payload にも、Webhook 本体にも入る
        self.assertIs(pac.call_args.args[1]["unfurl_links"], False)
        self.assertIs(sent[0]["unfurl_links"], False)
        self.assertIs(sent[0]["unfurl_media"], False)

    def test_text_only_cli_path_passes_no_unfurl(self):
        with mock.patch.object(lib.subprocess, "run") as run:
            run.return_value = mock.Mock(returncode=0, stdout="", stderr="")
            lib._post_slack_webhook("report", "t", None, dry_run=False, username=None)
        self.assertIn("--no-unfurl", run.call_args.args[0])

    def test_webhook_cli_has_no_unfurl_flag(self):
        src = (REPO / "scripts" / "jarvis_slack_webhook_post.py").read_text(encoding="utf-8")
        self.assertIn('"--no-unfurl"', src)
        self.assertIn('"unfurl_links": False', src)


if __name__ == "__main__":
    unittest.main()
