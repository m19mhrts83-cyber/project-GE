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

    def test_snapshot_refresh_is_read_only_and_before_the_playwright_lock(self):
        """アイテム825: 写しが今日の物でない日だけ、連携設定ページを読み直す（押さない・共有ロックの前）。"""
        i = RUNNER.index("jarvis_zaim_link_kpi.py --snapshot-today")
        j = RUNNER.index('PW_LOCK="${LOG_DIR}/zaim_playwright.lock"')
        self.assertLess(i, j)  # 共有ロックを持った後では fetch 自身がロックを取れない
        block = RUNNER[i - 600:RUNNER.index('PW_LOCK="${LOG_DIR}/zaim_playwright.lock"')]
        self.assertIn("JARVIS_ZAIM_SNAPSHOT_DAILY_DISABLE", block)
        self.assertIn("jarvis_zaim_online_accounts.py --fetch --headless", block)
        for pressing in ("--keepalive", "--manual-only", "--from-stale", "jarvis_zaim_reconnect"):
            self.assertNotIn(pressing, block)
        self.assertIn("|| true", block)  # 失敗しても CSV 取込みは続ける


if __name__ == "__main__":
    unittest.main()
