#!/usr/bin/env python3
"""516 S9: 平日は本日分の受け渡しを毎朝渡す（2026-12-30）。

S9 は週次バッチが無く、本日分のファイルは止まり判定（平日2日）の後にしか出ていなかった。
送り手は本日分のファイルを待つので、判定までの平日に誰も送れなかった（12/28・29）。
日報の「束あり」も S9 は渡した日だけにする。値はすべて架空。
"""
from __future__ import annotations

import sys
import unittest
from datetime import date, datetime, timezone
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "scripts"))
sys.path.insert(0, str(REPO / "scripts" / "tests"))

import jarvis_vendor_outreach_daily_report as rpt  # noqa: E402
import jarvis_vendor_outreach_stall_runner as runner  # noqa: E402
from test_vendor_stall_hold_grace_20261130 import LaneHarness, texts, vendor  # noqa: E402

WED = date(2027, 3, 3)
SAT = date(2027, 3, 6)


def q(**kw):
    base = {"queue_ready": 3, "daily_limit": 1, "contacted_today": 0}
    base.update(kw)
    return base


class DueTests(unittest.TestCase):
    def test_weekday_without_handoff_is_due(self):
        self.assertIn("2027-03-03", runner.s9_daily_handoff_due({}, q(), today=WED))

    def test_weekend_is_not_due(self):
        self.assertEqual(runner.s9_daily_handoff_due({}, q(), today=SAT), "")

    def test_no_candidates_or_limit_reached(self):
        self.assertEqual(runner.s9_daily_handoff_due({}, q(queue_ready=0), today=WED), "")
        self.assertEqual(runner.s9_daily_handoff_due({}, q(contacted_today=1), today=WED), "")

    def test_already_handed_today(self):
        lst = {"offers": {"mgmt-x": {"days": ["2027-03-03"]}}}
        self.assertEqual(runner.s9_daily_handoff_due(lst, q(), today=WED), "")
        self.assertEqual(runner.s9_daily_handoff_due({"release_forced_day": "2027-03-03"}, q(), today=WED), "")
        at = datetime(2027, 3, 2, 20, 3, tzinfo=timezone.utc).isoformat()  # 3/3 05:03 JST
        self.assertEqual(runner.s9_daily_handoff_due({"last_send_resume_at": at}, q(), today=WED), "")

    def test_yesterday_handoff_does_not_block_today(self):
        lst = {"offers": {"mgmt-x": {"days": ["2027-03-02"]}},
               "last_send_resume_at": datetime(2027, 3, 1, 20, 3, tzinfo=timezone.utc).isoformat()}
        self.assertTrue(runner.s9_daily_handoff_due(lst, q(), today=WED))


class RunLaneTests(LaneHarness):
    LEDGER = [vendor("mgmt-a", channel="email"), vendor("mgmt-b", channel="web_form")]

    def _run(self, day: date, state: dict):
        jst = datetime(day.year, day.month, day.day, 5, 3, tzinfo=runner.JST)
        with mock.patch.object(runner, "now_jst", return_value=jst):
            return self.run_lane("s9", self.LEDGER, state, stale=False)

    def test_weekday_morning_writes_todays_handoff(self):
        state: dict = {"lanes": {"s9": {}}}
        _, ev = self._run(WED, state)
        body = texts(ev, "outbox")
        self.assertIn("S9 送信再開 · 本日分", body)
        self.assertIn("mgmt-a", body)

    def test_second_run_same_day_writes_nothing(self):
        state: dict = {"lanes": {"s9": {}}}
        self._run(WED, state)
        _, ev = self._run(WED, state)
        self.assertEqual(texts(ev, "outbox"), "")

    def test_weekend_writes_nothing(self):
        state: dict = {"lanes": {"s9": {}}}
        _, ev = self._run(SAT, state)
        self.assertEqual(texts(ev, "outbox"), "")


class DailyReportTests(unittest.TestCase):
    def test_s9_batch_counts_only_on_the_day(self):
        st = {"lanes": {"s9": {"offers": {"x": {"days": ["2027-03-01"]}}},
                        "s2": {"offers": {"y": {"days": ["2027-03-01"]}}}}}
        s9 = {d["date"]: d for d in rpt.day_breakdown([], [], "s9", st, date(2027, 3, 1), date(2027, 3, 3))}
        self.assertTrue(s9["2027-03-01"]["batch"])
        self.assertEqual(s9["2027-03-02"]["why"], "束未着（本日分の受け渡しなし）")
        s2 = {d["date"]: d for d in rpt.day_breakdown([], [], "s2", st, date(2027, 3, 1), date(2027, 3, 3))}
        self.assertTrue(s2["2027-03-03"]["batch"])  # S2 は週の束なので7日あり


class YearEndCommentTests(unittest.TestCase):
    def test_no_year_end_stop_is_claimed(self):
        src = (REPO / "scripts" / "jarvis_vendor_outreach_stall_runner.py").read_text(encoding="utf-8")
        self.assertNotIn("年末年始の停止（12/29〜1/5）", src)


if __name__ == "__main__":
    unittest.main()
