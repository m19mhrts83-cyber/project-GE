"""#ai-hub の宛先が無い時は #report に落とさない（2026-12-18 アイテム410）。架空の値のみ。"""
import os
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import jarvis_slack_webhook_post as wp  # noqa: E402


class HubTest(unittest.TestCase):
    def test_hub_without_webhook_does_not_fall_back(self):
        env = {"SLACK_WEBHOOK_AI_TEAM_REPORT": "https://example.invalid/r"}
        with mock.patch.dict(os.environ, env, clear=True):
            self.assertEqual(wp._webhook_for("hub"), ("", "hub", False))

    def test_consult_still_falls_back(self):
        env = {"SLACK_WEBHOOK_AI_TEAM_REPORT": "https://example.invalid/r"}
        with mock.patch.dict(os.environ, env, clear=True):
            url, resolved, fb = wp._webhook_for("consult")
            self.assertEqual((resolved, fb), ("report", True))


if __name__ == "__main__":
    unittest.main()
