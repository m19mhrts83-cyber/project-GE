#!/usr/bin/env python3
"""KPI「仕事の流れ」（jarvis_kpi_work_flow.py）: 週ごとのイン・アウト・残数。架空の値だけ。ネットワーク不要。"""
from __future__ import annotations

import json
import sys
import unittest
from datetime import datetime, timedelta

from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "scripts"))

import jarvis_kpi_work_flow as wf  # noqa: E402

JST = wf.JST
NOW = datetime(2026, 12, 9, 12, 0, tzinfo=JST)  # 水曜。今週は 12/7〜


def ms(y, m, d, h=12):
    return datetime(y, m, d, h, tzinfo=JST).timestamp() * 1000


def item(created, status="waiting", closed=None, bot="架空ボットA"):
    return {"uid": f"u{created}{bot}", "createdAt": created, "closedAt": closed, "status": status,
            "owner": {"name": bot}}


ITEMS = [
    item(ms(2026, 11, 24)),  # 前週の前に作られて開いたまま
    item(ms(2026, 12, 1), "done", ms(2026, 12, 2)),  # 前週に作って前週に済み
    item(ms(2026, 12, 1), "canceled", ms(2026, 12, 8), bot="架空ボットB"),  # 前週に作って今週取りやめ
    item(ms(2026, 12, 8), "done", ms(2026, 12, 8)),  # 今週作って今週済み
    item(ms(2026, 12, 8), bot="架空ボットB"),  # 今週作って開いたまま
]


class WeeksTest(unittest.TestCase):
    def test_week_list_monday(self):
        ws = wf.week_list(NOW, 3)
        self.assertEqual([w.isoformat() for w in ws], ["2026-11-23", "2026-11-30", "2026-12-07"])


class OrcaTest(unittest.TestCase):
    def setUp(self):
        self.rows = {r["week_start"]: r for r in wf.orca_weeks(ITEMS, wf.week_list(NOW, 4), NOW)}

    def test_before_start_not_emitted(self):
        self.assertNotIn("2026-11-16", self.rows)  # 最初のアイテムより前の週は出さない

    def test_last_week(self):
        r = self.rows["2026-11-30"]
        self.assertEqual((r["in"], r["out_done"], r["out_canceled"], r["open_end"]), (2, 1, 0, 2))
        self.assertFalse(r["partial"])

    def test_this_week(self):
        r = self.rows["2026-12-07"]
        self.assertEqual((r["in"], r["out_done"], r["out_canceled"], r["open_end"]), (2, 1, 1, 2))
        self.assertTrue(r["partial"])
        self.assertEqual(r["open_method"], "observed")
        self.assertEqual(r["by_bot"]["架空ボットB"], {"in": 1, "out_done": 0, "out_canceled": 1, "open_end": 1})

    def test_metric_rows_no_titles(self):
        rep = {"generated_at": NOW.isoformat(), "orca": {"ok": True, "rows": list(self.rows.values())}}
        rows = wf.metric_rows(rep)
        self.assertEqual({r["metric"] for r in rows}, {"kpi_flow_week"})
        self.assertNotIn("title", json.dumps(rows, ensure_ascii=False))


def iso(y, m, d, h=3):
    return datetime(y, m, d, h, tzinfo=JST).isoformat()


DATA = {
    "active": [
        {"id": "a1", "added_at": iso(2026, 11, 20), "recurring": False},
        {"id": "a2", "added_at": iso(2026, 12, 8), "recurring": False},
        {"id": "r1", "added_at": iso(2026, 10, 1), "recurring": True},
    ],
    "completed": [
        {"id": "c1", "added_at": iso(2026, 11, 25), "completed_at": iso(2026, 12, 2)},
        {"id": "c2", "added_at": iso(2026, 12, 1), "completed_at": iso(2026, 12, 8)},
        {"id": "r1", "added_at": iso(2026, 10, 1), "completed_at": iso(2026, 12, 1)},  # 繰り返し
    ],
    "events": {"added": [], "deleted": []},
}


class TodoistTest(unittest.TestCase):
    def test_reconstruct_and_recurring(self):
        st = {"tracked_from": iso(2026, 12, 7, 0)}
        rows = {r["week_start"]: r for r in wf.todoist_weeks(DATA, st, wf.week_list(NOW, 3), NOW)}
        r = rows["2026-11-30"]
        # イン: c2 のみ（12/1）。済み: c1（12/2）。繰り返し r1 は済みに数えない
        self.assertEqual((r["in"], r["out_done"], r["recurring_done"]), (1, 1, 1))
        # 前週末の残: a1・r1・c2（12/8 に済む）
        self.assertEqual(r["open_end"], 3)
        self.assertIsNone(r["out_canceled"])  # 貯める前の週は記録前
        self.assertEqual(rows["2026-12-07"]["out_canceled"], 0)

    def test_deleted_and_added_events_counted(self):
        events = {
            "added": [{"id": "e1", "object_id": "gone", "at": iso(2026, 12, 8)}],
            "deleted": [{"id": "e2", "object_id": "gone", "at": iso(2026, 12, 9, 1)}],
        }
        st = wf.merge_state({}, events, NOW)
        self.assertTrue(st["tracked_from"].startswith("2026-12-08"))
        rows = wf.todoist_weeks(DATA, st, wf.week_list(NOW, 2), NOW)
        cur = rows[-1]
        # 今週のイン: a2 と、追加してすぐ消した gone の2件。済み: c2
        self.assertEqual((cur["in"], cur["out_done"]), (2, 1))
        # 12/8 から貯め始めた → 週の途中なので今週の取りやめは数えきれていない（記録前）
        self.assertIsNone(cur["out_canceled"])
        st["tracked_from"] = iso(2026, 12, 7, 0)
        self.assertEqual(wf.todoist_weeks(DATA, st, wf.week_list(NOW, 2), NOW)[-1]["out_canceled"], 1)

    def test_mid_week_tracking_is_unknown(self):
        st = wf.merge_state({}, {"added": [], "deleted": [{"id": "x", "object_id": "o", "at": iso(2026, 12, 8)}]}, NOW)
        self.assertIsNone(wf.todoist_weeks(DATA, st, wf.week_list(NOW, 1), NOW)[-1]["out_canceled"])

    def test_observed_open_wins(self):
        st = {"tracked_from": iso(2026, 11, 1, 0), "observed_open": {"2026-11-30": {"open": 42, "at": "x"}}}
        rows = {r["week_start"]: r for r in wf.todoist_weeks(DATA, st, wf.week_list(NOW, 2), NOW)}
        self.assertEqual((rows["2026-11-30"]["open_end"], rows["2026-11-30"]["open_method"]), (42, "observed"))

    def test_state_prunes_old(self):
        old = (NOW - timedelta(days=200)).isoformat()
        st = wf.merge_state({"tracked_from": old, "deleted": {"z": {"object_id": "o", "at": old}}}, {}, NOW)
        self.assertEqual(st["deleted"], {})
        self.assertEqual(st["tracked_from"], old)

    def test_token_prefers_owner(self):
        # 正は松野さんのトークン（全プロジェクト）。無い時だけ Jarvis 分身
        self.assertEqual(wf.todoist_token({"TODOIST_API_TOKEN_OWNER": " o ", "TODOIST_API_TOKEN": "j"}), ("o", "owner"))
        self.assertEqual(wf.todoist_token({"TODOIST_API_TOKEN": "j"}), ("j", "jarvis"))
        self.assertEqual(wf.todoist_token({}), ("", "jarvis"))

    def test_state_reset_when_account_changes(self):
        old = {"tracked_from": iso(2026, 11, 1, 0), "observed_open": {"2026-11-30": {"open": 42, "at": "x"}}}
        # 印の無い古い貯めは Jarvis 分身で数えた物 → 松野さんのトークンでは使わない
        self.assertEqual(wf.state_for_account(old, "owner"), {})
        self.assertIs(wf.state_for_account(old, "jarvis"), old)
        st = wf.merge_state(wf.state_for_account({**old, "account": "owner"}, "owner"), {}, NOW)
        self.assertEqual(st["account"], "owner")
        self.assertIn("2026-11-30", st["observed_open"])


if __name__ == "__main__":
    unittest.main()
