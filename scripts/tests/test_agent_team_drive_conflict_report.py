# -*- coding: utf-8 -*-
"""Drive 競合ファイルの #ops 文面と、0件に戻った時の🟢（2026-12-23 アイテム589）。本物の Drive・Slack には触らない。"""
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import jarvis_agent_team_drive_sync as S  # noqa: E402
import jarvis_red_streaks as R  # noqa: E402
import jarvis_slack_webhook_post as W  # noqa: E402


class ConflictReportTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.hub = Path(self.tmp.name) / "hub"
        self.hub.mkdir()
        self.p = [
            mock.patch.object(S, "DRIVE_HUB", self.hub),
            mock.patch.object(S, "CONFLICT_STATE", Path(self.tmp.name) / "state.json"),
        ]
        for x in self.p:
            x.start()
        self.posts = []
        self.p2 = mock.patch.object(S, "_post_ops", side_effect=lambda t: self.posts.append(t) or True)
        self.p2.start()

    def tearDown(self):
        self.p2.stop()
        for x in self.p:
            x.stop()
        self.tmp.cleanup()

    def test_red_then_green_once_same_signal(self):
        f = self.hub / "a 2.md"
        f.write_text("x", encoding="utf-8")
        S.report_conflicts(S.find_conflicts(self.hub), dry=False)
        f.unlink()
        S.report_conflicts(S.find_conflicts(self.hub), dry=False)
        S.report_conflicts(S.find_conflicts(self.hub), dry=False)  # 0件が続く日は出さない
        self.assertEqual(len(self.posts), 2)
        red, green = (R.parse_message(t)[0] for t in self.posts)
        self.assertEqual((red.color, green.color), ("red", "green"))
        self.assertEqual(red.key, green.key)
        self.assertEqual(W.existing_signal(self.posts[1]), "green")

    def test_first_run_with_zero_posts_green_once(self):
        S.report_conflicts([], dry=False)
        S.report_conflicts([], dry=False)
        self.assertEqual(len(self.posts), 1)

    def test_dry_run_posts_nothing(self):
        S.report_conflicts([], dry=True)
        self.assertEqual(self.posts, [])

    def test_parked_not_counted(self):
        d = self.hub / S.CONFLICT_PARK
        d.mkdir()
        (d / "a 2.md").write_text("x", encoding="utf-8")
        self.assertEqual(S.find_conflicts(self.hub), [])


if __name__ == "__main__":
    unittest.main()
