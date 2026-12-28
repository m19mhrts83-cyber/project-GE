#!/usr/bin/env python3
"""KPI「Todoist の件数」（jarvis_kpi_todoist_daily.py・アイテム591）: 架空の値だけ。ネットワーク不要。"""
from __future__ import annotations

import sys
import unittest
from datetime import datetime
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "scripts"))

import jarvis_kpi_todoist_daily as td  # noqa: E402

NOW = datetime(2026, 12, 23, 12, 0, tzinfo=td.JST)
OWNER = "1"


def ev(kind, day, hour=10, who=OWNER, client="Todoist iOS", pid="p1"):
    return {"event_type": kind, "event_date": f"2026-12-{day:02d}T{hour:02d}:00:00+09:00", "initiator_id": who,
            "parent_project_id": pid, "extra_data": {"client": client}}


def task(pid="p1", due=None, updated="2026-12-20T00:00:00Z"):
    return {"project_id": pid, "due": {"date": due} if due else None, "updated_at": updated}


class T(unittest.TestCase):
    def test_who_closed(self):
        self.assertEqual(td.who_closed(ev("completed", 22), OWNER), "owner")
        self.assertEqual(td.who_closed(ev("completed", 22, client="Python-urllib/3.9"), OWNER), "ai_owner")
        self.assertEqual(td.who_closed(ev("completed", 22, who="2", client="Python-urllib/3.9"), OWNER), "ai_jarvis")
        self.assertEqual(td.who_closed({"initiator_id": OWNER}, OWNER), "owner")
        self.assertEqual(td.who_closed(ev("completed", 22, client="Todoist v12294 (macOS)"), OWNER), "owner")
        for c in ("Claude", "Cursor", "ChatGPT", "SomeNewAgent"):
            self.assertEqual(td.who_closed(ev("completed", 22, client=c), OWNER), "ai_owner")

    def test_backcalc_and_flows(self):
        tasks = [task("p1", due="2026-12-01"), task("p1", due="2026-12-30"), task("p2", updated="2026-10-01T00:00:00Z")]
        events = [ev("added", 23), ev("completed", 23, client="curl/8"), ev("deleted", 22, who="2"), ev("added", 22), ev("added", 22, pid="p2")]
        rep = td.build(NOW, tasks, {"p1": "A", "p2": "B"}, events, OWNER)
        rows = {r["day"]: r for r in rep["rows"]}
        self.assertEqual(rows["2026-12-23"]["remaining"], 3)
        # 12/22 の終わり＝今 3 − 23日の新規 1 ＋ 23日の完了 1 ＝ 3
        self.assertEqual(rows["2026-12-22"]["remaining"], 3)
        # 12/21 の終わり＝3 − 新規2 ＋ 削除1 ＝ 2
        self.assertEqual(rows["2026-12-21"]["remaining"], 2)
        self.assertEqual(rows["2026-12-22"]["by_project"], {"A": 2, "B": 1})
        self.assertEqual(rows["2026-12-21"]["by_project"], {"A": 2})
        self.assertEqual(rows["2026-12-23"]["completed"]["ai_owner"], 1)
        self.assertEqual(rows["2026-12-22"]["deleted"]["ai_jarvis"], 1)
        self.assertEqual(rows["2026-12-22"]["added"], 2)
        self.assertEqual((rep["today"]["overdue"], rep["today"]["stale30"]), (1, 1))
        self.assertIsNone(rows["2026-12-22"]["overdue"])
        self.assertTrue(rows["2026-12-23"]["observed"])

    def test_uncompleted_goes_into_balance(self):
        rep = td.build(NOW, [task(), task()], {"p1": "A"}, [ev("uncompleted", 23)], OWNER)
        rows = {r["day"]: r for r in rep["rows"]}
        self.assertEqual((rows["2026-12-23"]["remaining"], rows["2026-12-22"]["remaining"]), (2, 1))
        self.assertIn("戻し 1", td.brief({**rep, "ok": True}))
        self.assertIn("+1", td.brief({**rep, "ok": True}))

    def test_merge_keeps_observed_past(self):
        rep = td.build(NOW, [task()], {"p1": "A"}, [ev("added", 22)], OWNER)
        old = {"2026-12-22": {"observed": True, "remaining": 77, "by_project": {"A": 77}, "overdue": 5, "stale30": 6}}
        rows = {p["day"]: p for p in td.merge_observed(rep, old)}
        # 残りは「その日の終わり」にそろえ、朝に見た実数は別に残す
        self.assertEqual(rows["2026-12-22"]["remaining"], 1)
        self.assertEqual(rows["2026-12-22"]["observed_remaining"], 77)
        self.assertIsNone(rows["2026-12-22"]["observed_at"])
        self.assertEqual((rows["2026-12-22"]["overdue"], rows["2026-12-22"]["stale30"]), (5, 6))
        self.assertFalse(rows["2026-12-22"]["partial"])
        self.assertTrue(rows["2026-12-23"]["partial"])
        self.assertEqual(rows["2026-12-23"]["observed_remaining"], 1)
        # 2回目の写し: 見た時刻と実数がそのまま残る
        old2 = {"2026-12-22": {**old["2026-12-22"], "remaining": 1, "observed_remaining": 70, "observed_at": "2026-12-22T05:00:00+09:00"}}
        r2 = {p["day"]: p for p in td.merge_observed(rep, old2)}["2026-12-22"]
        self.assertEqual((r2["observed_remaining"], r2["observed_at"]), (70, "2026-12-22T05:00:00+09:00"))
        self.assertFalse(rows["2026-12-22"]["backfilled"])
        self.assertTrue(rows["2026-12-21"]["backfilled"])
        self.assertFalse(rows["2026-12-23"]["backfilled"])

    def test_collect_no_token_is_error_not_zero(self):
        import os
        os.environ.pop("TODOIST_API_TOKEN_OWNER", None)
        rep = td.collect(NOW)
        self.assertFalse(rep["ok"])
        self.assertIn("未設定", rep["error"])

    def test_collect_api_failure(self):
        def boom(path):
            raise RuntimeError("Todoist HTTP 500 /user")
        rep = td.collect(NOW, get=boom)
        self.assertFalse(rep["ok"])


if __name__ == "__main__":
    unittest.main()
