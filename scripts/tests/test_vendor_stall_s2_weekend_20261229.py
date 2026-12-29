#!/usr/bin/env python3
"""516 S2 は土日も送り、見張りも土日を数える（2026-12-29 松野さん）。

S2 の止まりは暦日で数える。S9 は従来どおり平日だけ。取込待ち（12/22・#1583）とも矛盾しない。
値はすべて架空。
"""
from __future__ import annotations

import sys
import unittest
from datetime import date
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "scripts"))

import jarvis_kurashift_vendor_list as vl  # noqa: E402
import jarvis_vendor_outreach_stall_runner as runner  # noqa: E402


class FakeDate(date):
    today_value = date(2027, 1, 18)  # 月

    @classmethod
    def today(cls):  # type: ignore[override]
        return cls.today_value


def q(**kw):
    base = {
        "needs_refill": False, "contacted_today": 0, "contacted_7d": 6,
        "last_contacted": "2027-01-15", "total": 100, "queue_ready": 10,
        "pending_discovered": 50, "daily_limit": 6, "followup": 0, "by_status": {},
    }
    base.update(kw)
    return base


class GapCountTests(unittest.TestCase):
    def test_s2_counts_weekend(self):
        # 金 → 月 は S2 で3日、S9 で平日1日
        self.assertEqual(runner.lane_gap_days("s2", date(2027, 1, 15), date(2027, 1, 18)), 3)
        self.assertEqual(runner.lane_gap_days("s9", date(2027, 1, 15), date(2027, 1, 18)), 1)

    def test_default_stays_weekdays(self):
        self.assertEqual(runner.business_days_between(date(2027, 1, 15), date(2027, 1, 18)), 1)
        self.assertEqual(
            runner.business_days_between(date(2027, 1, 15), date(2027, 1, 18), every_day=True), 3
        )
        self.assertEqual(runner.business_days_between(date(2027, 1, 18), date(2027, 1, 18)), 0)


@mock.patch.object(runner, "date", FakeDate)
class StaleWeekendTests(unittest.TestCase):
    def test_s2_weekend_without_sends_is_stale(self):
        # 金の後、土日に送信なし → 月で3日（上書き閾値2）＝止まり
        why = runner.stale_marks_reason(q(), threshold_days=2, lane="s2")
        self.assertIn("3日", why)
        self.assertNotIn("平日", why)

    def test_s9_weekend_is_not_counted(self):
        self.assertEqual(runner.stale_marks_reason(q(), threshold_days=2, lane="s9"), "")

    def test_s2_saturday_send_is_fine(self):
        self.assertEqual(
            runner.stale_marks_reason(q(last_contacted="2027-01-17"), threshold_days=2, lane="s2"), ""
        )

    def test_import_pending_over_weekend_is_yellow(self):
        # 台帳の最終は土。日曜の送信は月曜朝の取込で入る（取込済みは日曜まで → 1日）
        qq = q(last_contacted="2027-01-16")
        self.assertTrue(runner.stale_marks_reason(qq, threshold_days=2, lane="s2"))
        cut = date(2027, 1, 17)
        self.assertEqual(
            runner.stale_marks_reason(qq, threshold_days=2, lane="s2", import_cutoff=cut), ""
        )
        self.assertIn(
            "取込待ち",
            runner.stale_marks_import_pending(qq, threshold_days=2, lane="s2", import_cutoff=cut),
        )
        ops, _ = runner.should_ops_alert(
            q=qq, lst={}, bridge_ok=True, threshold_days=2, lane="s2", import_cutoff=cut
        )
        self.assertFalse(ops)


class HealthWeekendTests(unittest.TestCase):
    def test_s2_red_gap_counts_calendar_days(self):
        # 最終 1/8(金) → 1/18(月) は暦日10日（赤8日）。平日なら6日で赤にならない
        h, why = runner.health_rating("s2", q(last_contacted="2027-01-08"), today=date(2027, 1, 18))
        self.assertEqual(h, "red")
        self.assertIn("10日", why)
        h9, _ = runner.health_rating("s9", q(last_contacted="2027-01-08"), today=date(2027, 1, 18))
        self.assertNotEqual(h9, "red")


class BatchTextTests(unittest.TestCase):
    def test_kickoff_says_weekends_too(self):
        text = vl.grok_weekly_kickoff(
            {"outreach_phase": 2, "daily_limit": 6, "batch_id": "s2-test", "vendors": [{"id": "v-test-1"}],
             "contacted_vendors": [], "batch_days": 7}
        )
        self.assertIn("土日・祝日も平日と同じく「本日分」を送る", text)
        self.assertIn("土日を含めて毎日", text)
        self.assertNotIn("2営業日", text)


class WorkflowTests(unittest.TestCase):
    def test_gha_runs_every_day(self):
        yml = (REPO / ".github/workflows/kurashift-vendor-outreach-stall.yml").read_text(encoding="utf-8")
        self.assertIn('cron: "0 7 * * *"', yml)
        self.assertNotIn("1-5", yml)


if __name__ == "__main__":
    unittest.main()
