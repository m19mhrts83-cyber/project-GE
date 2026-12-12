"""日次集約・211 は🟢を #report に出さない（2026-12-12 松野さん・アイテム410）。架空の値のみ。"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import jarvis_agent_team_daily_digest as dg  # noqa: E402


class DigestVerdictTest(unittest.TestCase):
    def test_green_when_few(self):
        self.assertEqual(dg.verdict({"owner_confirm": 3})[0], "green")

    def test_yellow_when_pileup(self):
        self.assertEqual(dg.verdict({"owner_confirm": dg._YELLOW_OWNER_N})[0], "yellow")

    def test_red_on_error(self):
        self.assertEqual(dg.verdict({"error": "URLError"})[0], "red")

    def test_alert_within_5_lines(self):
        t = dg.alert_text("yellow", "x", {"owner_confirm": 12})
        self.assertLessEqual(len(t.splitlines()), 5)
        self.assertIn("🟡", t)


if __name__ == "__main__":
    unittest.main()
