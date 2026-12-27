#!/usr/bin/env python3
"""業者開拓の日報（アイテム524）の単体テスト。ネットワーク・Chrome・Slack・Supabase 不要。社名は架空。"""
from __future__ import annotations

import sys
import unittest
from datetime import date
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "scripts"))

import jarvis_vendor_outreach_daily_report as rpt  # noqa: E402

TODAY = date(2026, 12, 16)  # 水


def v(i, name, status="pending", contacted="", channel="web_form", **kw):
    return {"id": i, "name": name, "status": status, "contacted_at": contacted, "channel": channel, **kw}


S2 = [
    v("a1", "架空商事A", "contacted", "2026-12-15"),
    v("a2", "架空商事B", "contacted", "2026-12-16", channel="email"),
    v("a3", "架空商事C", "contacted", "2026-12-01"),
    v("a4", "架空商事D", "replied", "2026-12-10", replied_at="2026-12-14", last_result="資料請求"),
    v("a5", "架空商事E"),
    v("a6", "架空商事F", "discovered"),
    v("a7", "架空商事G"),
]
S9 = [v("m1", "架空管理A", "contacted", "2026-12-15", channel="email")]
STATE = {"lanes": {"s2": {"offers": {"a5": {"count": 1, "last": "2026-12-16T00:00:00+00:00"}}}}}


class DailyReport(unittest.TestCase):
    def rep(self, marks=None):
        return rpt.build_report(TODAY, ledgers={"s2": S2, "s9": S9}, marks=marks or [], state=STATE)

    def test_counts_and_line(self):
        r = self.rep()["lanes"]["s2"]
        self.assertEqual((r["yesterday_n"], r["today_n"]), (1, 1))
        self.assertEqual(r["line"], 6)
        self.assertIn("1社 / 上限の目安6社", rpt.line_judgement(r))
        self.assertEqual(self.rep()["lanes"]["s9"]["week_n"], 1)

    def test_prev_business_day_skips_weekend(self):
        self.assertEqual(rpt.prev_business_day(date(2026, 12, 14)), date(2026, 12, 11))

    def test_unsent_split(self):
        u = self.rep()["lanes"]["s2"]["unsent"]
        self.assertEqual(u["open_total"], 3)  # a5 a6 a7
        self.assertEqual(len(u["waiting_send"]) + len(u["held"]) + u["not_started"], u["open_total"])
        self.assertEqual(len(u["waiting_send"]), 1)  # a5 は渡し済み・印なし

    def test_carryover_only_replied(self):
        c = self.rep()["lanes"]["s2"]["carry"]
        self.assertEqual([x["name"] for x in c], ["架空商事D"])
        self.assertEqual(c[0]["kind"], "資料請求")
        self.assertEqual(c[0]["age"], 2)

    def test_slack_text_has_no_names_and_max_5_lines(self):
        t = rpt.slack_text(self.rep())
        self.assertLessEqual(len(t.splitlines()), 5)
        self.assertNotIn("架空", t)
        self.assertIn("持ち越し 1社＝新規", t)  # 電話の注記は PDF 側（12/27 から5行目は持ち越しの内訳）

    def test_html_has_phone_placeholder_and_sections(self):
        h = rpt.render_html(self.rep())
        for s in ("電話の記録は未整備", "未送信の理由", "対応の持ち越し", "6社"):
            self.assertIn(s, h)

    def test_read_only_no_write_calls(self):
        src = Path(rpt.__file__).read_text(encoding="utf-8")
        for bad in (".upsert(", ".update(", ".delete(", "save_list(", "--mark "):
            self.assertNotIn(bad, src)


if __name__ == "__main__":
    unittest.main()
