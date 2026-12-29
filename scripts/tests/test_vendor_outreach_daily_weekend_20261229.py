#!/usr/bin/env python3
"""業者開拓の日報: S2 は土日も送る（2026-12-29 松野さん）。S9 は平日のまま。

土日を「休日」と書かない（S2）、前日・見通しで土日を飛ばさない、S9 との区別が日報で分かる。値はすべて架空。
"""
from __future__ import annotations

import sys
import unittest
from datetime import date
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "scripts"))

import jarvis_vendor_outreach_daily_report as rpt  # noqa: E402

SAT, SUN, MON = date(2027, 2, 6), date(2027, 2, 7), date(2027, 2, 8)
STATE = {"lanes": {"s2": {"offers": {"x": {"days": ["2027-02-03"]}}},
                   "s9": {"offers": {"y": {"days": ["2027-02-03"]}}}}}


def v(i, st, at):
    return {"id": i, "name": f"架空{i}", "status": st, "contacted_at": at, "channel": "web_form"}


class SendDays(unittest.TestCase):
    def test_prev_send_day(self):
        self.assertEqual(rpt.prev_send_day("s2", MON), SUN)
        self.assertEqual(rpt.prev_send_day("s9", MON), date(2027, 2, 5))
        self.assertTrue(rpt.is_send_day("s2", SAT))
        self.assertFalse(rpt.is_send_day("s9", SAT))
        self.assertEqual(rpt.prev_day_label("s2"), "前日")
        self.assertEqual(rpt.prev_day_label("s9"), "前営業日")


class WeekendBreakdown(unittest.TestCase):
    def test_s2_weekend_zero_is_a_stall_s9_is_off(self):
        s2 = {d["date"]: d for d in rpt.day_breakdown([], [], "s2", STATE, SAT, SUN)}
        s9 = {d["date"]: d for d in rpt.day_breakdown([], [], "s9", STATE, SAT, SUN)}
        self.assertEqual(s2["2027-02-06"]["why"], "束あり・送信0（止まりの疑い）")
        self.assertFalse(s2["2027-02-07"]["holiday"])
        self.assertEqual(s9["2027-02-06"]["why"], "休み（S9 は平日のみ）")
        self.assertTrue(s9["2027-02-07"]["holiday"])

    def test_s2_weekend_send_counts(self):
        d = rpt.day_breakdown([v("a", "contacted", "2027-02-06")], [], "s2", STATE, SAT, SAT)[0]
        self.assertEqual((d["sent"], d["why"]), (1, "送信あり"))


class MondayReport(unittest.TestCase):
    def setUp(self):
        self.ledgers = {"s2": [v("a", "contacted", "2027-02-07"), v("b", "contacted", "2027-02-07"),
                               v("c", "contacted", "2027-02-05")],
                        "s9": [v("m", "contacted", "2027-02-05")]}
        self.rep = rpt.build_report(MON, ledgers=self.ledgers, marks=[], state=STATE)

    def test_s2_prev_day_is_sunday_s9_is_friday(self):
        s2, s9 = self.rep["lanes"]["s2"], self.rep["lanes"]["s9"]
        self.assertEqual((s2["yesterday"], s2["yesterday_n"]), ("2027-02-07", 2))
        self.assertEqual((s9["yesterday"], s9["yesterday_n"]), ("2027-02-05", 1))
        # 月曜の前日（日曜）は今週の外。送った先の一覧にも入る
        self.assertEqual(sorted(r["sent"] for r in s2["sent"]), ["2027-02-07", "2027-02-07"])

    def test_slack_lines(self):
        t = rpt.slack_text(self.rep)
        self.assertIn("・S2 前日 2社", t)
        self.assertIn("土日も", t)
        self.assertIn("・S9 前営業日 1社", t)
        self.assertIn("平日のみ", t)
        self.assertNotIn("休日", t)
        self.assertLessEqual(len(t.splitlines()), 5)

    def test_html_marks_weekend_as_send_day_for_s2(self):
        h = rpt.render_html(rpt.build_report(SUN, ledgers=self.ledgers, marks=[], state=STATE))
        self.assertIn("送る日（土日）", h)
        self.assertIn("休み（平日のみ）", h)
        self.assertNotIn("休日（土日）", h)
        self.assertIn("土日も送る前提", h)


class OutlookWeekend(unittest.TestCase):
    def test_calendar_days_from_friday(self):
        # 金から 13社 ÷ 6社 = 3日 → 月（暦日）。平日で数えると水
        o = rpt.outlook(13, 6, date(2027, 2, 5))
        self.assertEqual((o["business_days"], o["finish"]), (3, "2027-02-08"))
        o2 = rpt.outlook(13, 6, date(2027, 2, 5), every_day=False)
        self.assertEqual(o2["finish"], "2027-02-10")
        self.assertEqual(rpt.outlook_unit(o), "日")
        self.assertIn("約3日", rpt.slack_text(rpt.build_report(
            date(2027, 2, 5), ledgers={"s2": [v(f"u{i}", "pending", "") for i in range(13)], "s9": []},
            marks=[], state=STATE)))


if __name__ == "__main__":
    unittest.main()
