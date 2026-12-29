#!/usr/bin/env python3
"""業者開拓の日報（アイテム524）12/27 の直し: 持ち越しの内訳・送信の書き分け・見通し。社名・値はすべて架空。"""
from __future__ import annotations

import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "scripts"))

import jarvis_vendor_outreach_daily_report as rpt  # noqa: E402

MON = date(2026, 1, 12)  # 月曜


def v(i, status="pending", contacted="", **kw):
    return {"id": i, "name": f"架空{i}", "status": status, "contacted_at": contacted, "channel": "web_form", **kw}


def c(i, age, note, kind="（種類の列なし）", lane="s2", replied="2026-01-01"):
    return {"lane": lane, "id": i, "name": f"架空{i}", "replied": replied, "age": age, "kind": kind, "note": note}


class CarryKinds(unittest.TestCase):
    def test_kinds(self):
        self.assertEqual(rpt.carry_kind(c("a", 40, "estate返信受信 2025-12-01")), "長期停滞")
        self.assertEqual(rpt.carry_kind(c("b", 5, "estate返信受信 2026-01-07")), "AI作業待ち")
        self.assertEqual(rpt.carry_kind(c("c", 5, "estate返信送信 2026-01-07")), "相手待ち")
        self.assertEqual(rpt.carry_kind(c("d", 5, "2026-01-07返信: 募集のみ不可")), "本人判断待ち")
        self.assertEqual(rpt.carry_kind(c("e", 5, "返信判断: 担当待ち")), "本人判断待ち")

    def test_summary_with_and_without_previous(self):
        carry = [c("a", 2, "estate返信受信", replied="2026-01-09"), c("b", 20, "estate返信送信", replied="2025-12-23")]
        s = rpt.carry_summary(carry, {"s2:b", "s2:z"}, MON)
        self.assertEqual((s["new"], s["continuing"], s["resolved"]), (1, 1, 1))
        self.assertEqual(sum(s["kinds"].values()), 2)
        s0 = rpt.carry_summary(carry, None, MON)
        # S2 は土日も送る（12/29〜）。前の送る日＝前日（日）以降の返事だけ新規。金の返事は継続
        self.assertEqual((s0["new"], s0["resolved"]), (0, None))
        s1 = rpt.carry_summary(carry + [c("n", 1, "estate返信受信", replied="2026-01-11")], None, MON)
        self.assertEqual(s1["new"], 1)


class DayBreakdown(unittest.TestCase):
    STATE = {"lanes": {"s2": {"offers": {"x": {"days": ["2026-01-05"]}}}}}

    def test_reasons(self):
        vendors = [v("s1", "contacted", "2026-01-06"), v("s2", "contacted", "2026-01-02")]
        marks = [
            {"vendor_id": "s3", "list": "re", "status": "skip", "note": "ロボット確認", "marked_at": "2026-01-07T01:00:00"},
            {"vendor_id": "s4", "list": "re", "status": "skip", "note": "営業お断り", "marked_at": "2026-01-07T02:00:00"},
            {"vendor_id": "s2", "list": "re", "status": "contacted", "note": "", "marked_at": "2026-01-08T02:00:00"},
        ]
        days = {d["date"]: d for d in rpt.day_breakdown(vendors, marks, "s2", self.STATE, date(2026, 1, 5), date(2026, 1, 12))}
        self.assertEqual(days["2026-01-06"]["why"], "送信あり")
        self.assertEqual(days["2026-01-07"]["why"], "送れず（失敗のみ）")
        self.assertEqual(days["2026-01-07"]["skips"], {"ロボット確認": 1, "営業お断り": 1})
        self.assertEqual(days["2026-01-08"]["why"], "台帳未反映")
        self.assertEqual(days["2026-01-09"]["why"], "束あり・送信0（止まりの疑い）")
        # S2 は土日も送る日（12/29〜）。束がある土日の送信0は止まりの疑い
        self.assertEqual(days["2026-01-10"]["why"], "束あり・送信0（止まりの疑い）")
        self.assertEqual(days["2026-01-11"]["why"], "束あり・送信0（止まりの疑い）")
        self.assertFalse(days["2026-01-10"]["holiday"])
        self.assertEqual(days["2026-01-12"]["why"], "束未着")  # 束を渡してから7日を過ぎた

    def test_import_pending_is_not_a_stall(self):
        d = rpt.day_breakdown([], [], "s2", self.STATE, date(2026, 1, 9), date(2026, 1, 9), covered_until=date(2026, 1, 8))[0]
        self.assertEqual(d["why"], "台帳未反映（印の取込待ち）")

    def test_s9_zero_is_not_called_a_stall(self):
        st = {"lanes": {"s9": {"offers": {"x": {"days": ["2026-01-05"]}}}}}
        # S9 の受け渡しはその日の分だけ（2026-12-30〜）。渡した日の送信0は週の目安の内
        d = rpt.day_breakdown([], [], "s9", st, date(2026, 1, 5), date(2026, 1, 5))[0]
        self.assertEqual(d["why"], "束あり・送信0（週の目安の内）")
        d2 = rpt.day_breakdown([], [], "s9", st, date(2026, 1, 6), date(2026, 1, 6))[0]
        self.assertEqual(d2["why"], "束未着（本日分の受け渡しなし）")

    def test_slack_names_the_zero_reason(self):
        ledgers = {"s2": [v("s1", "contacted", "2026-01-08")], "s9": []}
        rep = rpt.build_report(date(2026, 1, 11), ledgers=ledgers, marks=[], state=self.STATE)  # 日曜・S2 の前日=土
        t = rpt.slack_text(rep)
        self.assertIn("S2 前日 0社（束あり・送信0（止まりの疑い））", t)
        self.assertLessEqual(len(t.splitlines()), 5)
        self.assertNotIn("架空", t)


class Outlook(unittest.TestCase):
    def test_business_days_skip_weekend(self):
        o = rpt.outlook(13, 6, MON)
        self.assertEqual(o["business_days"], 3)
        self.assertEqual(o["finish"], "2026-01-15")
        self.assertEqual(rpt.business_days_after(date(2026, 1, 9), 1), date(2026, 1, 12))  # 金→月


class Snapshot(unittest.TestCase):
    def test_prev_carry_round_trip(self):
        with tempfile.TemporaryDirectory() as td:
            out = Path(td)
            self.assertIsNone(rpt.load_prev_carry(out, MON))
            rep = {"lanes": {"s2": {"carry": [c("a", 1, "")]}, "s9": {"carry": []}}}
            rpt.save_carry(out, date(2026, 1, 9), rep)
            self.assertEqual(rpt.load_prev_carry(out, MON), {"s2:a"})
            self.assertIsNone(rpt.load_prev_carry(out, date(2026, 1, 9)))  # 同じ日の控えは「前回」にしない


if __name__ == "__main__":
    unittest.main()
