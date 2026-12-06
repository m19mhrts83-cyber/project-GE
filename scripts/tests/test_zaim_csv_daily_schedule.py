"""Zaim CSV runner: 毎日 12:00 化（2026-12-06）と、金曜だけに寄せた重い処理の確認。"""
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
RUNNER = (REPO / "launchd" / "zaim_csv_weekly_runner.sh").read_text(encoding="utf-8")
INSTALL = (REPO / "launchd" / "install_zaim_csv_weekly_launchd.sh").read_text(encoding="utf-8")


class DailyScheduleTests(unittest.TestCase):
    def test_install_is_daily_noon_without_weekday(self):
        self.assertNotIn("<key>Weekday</key>", INSTALL)
        self.assertIn("<key>Hour</key>\n    <integer>12</integer>", INSTALL)

    def test_heavy_jobs_only_on_friday(self):
        self.assertIn('"$DOW" == "5"', RUNNER)
        self.assertNotIn('"$DOW" == "2"', RUNNER)
        for name in ("jarvis_mq_monthly_refresh.py", "jarvis_airwallet_banks_weekly.py"):
            i = RUNNER.index(name)
            self.assertIn('if [[ "$HEAVY" -eq 1 ]]', RUNNER[max(0, i - 120):i])

    def test_daily_jobs_not_gated(self):
        for name in ("jarvis_zaim_watch_runner.py", "jarvis_zaim_dup_exclude.py", "jarvis_dashboard_push.py"):
            i = RUNNER.index(name)
            self.assertNotIn("HEAVY", RUNNER[max(0, i - 80):i])


if __name__ == "__main__":
    unittest.main()
