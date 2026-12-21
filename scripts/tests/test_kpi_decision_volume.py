#!/usr/bin/env python3
"""KPI「判断の量」（jarvis_kpi_decision_volume.py・アイテム580）: Orca の問い・答え・待ち・おすすめ通りの率。架空の値だけ。ネットワーク不要。"""
from __future__ import annotations

import sys
import unittest
from datetime import datetime
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "scripts"))

import jarvis_kpi_decision_volume as dv  # noqa: E402
import jarvis_orca_item_decisions_sync as sync  # noqa: E402

JST = dv.JST
NOW = datetime(2026, 12, 21, 18, 0, tzinfo=JST)
NOW_MS = int(NOW.timestamp() * 1000)


def ms(d, h=12, m=0):
    return int(datetime(2026, 12, d, h, m, tzinfo=JST).timestamp() * 1000)


def ask(eid, at, questions):
    return {"id": eid, "kind": "commented", "at": at, "actor": {"kind": "bot"},
            "data": {"text": "架空の問い", "ask": {"questions": questions}}}


def q(prompt, labels, rec=None):
    out = {"prompt": prompt, "options": [{"label": x} for x in labels]}
    if rec is not None:
        out["recommended"] = rec
    return out


def owner(eid, at, text="", **data):
    return {"id": eid, "kind": "commented", "at": at, "actor": {"kind": "owner"}, "data": {"text": text, **data}}


ITEM = {"number": 1, "status": "in_progress", "owner": {"name": "架空ボットA"}}


class AskKind(unittest.TestCase):
    def test_kinds(self):
        self.assertEqual(dv.ask_kind("架空係を本番（運用）へ上げますか？"), "本番に上げる")
        self.assertEqual(dv.ask_kind("PR #12 をマージしますか？"), "マージ・PR")
        self.assertEqual(dv.ask_kind("古い通知を止めてよいですか？"), "消す・止める・閉じる")
        self.assertEqual(dv.ask_kind("この形でよいですか？"), "この形でよいか")
        self.assertEqual(dv.ask_kind("天気は晴れ？"), "その他")


class ItemAsks(unittest.TestCase):
    def test_button_answer_matches_recommended(self):
        ev = [ask("e1", ms(20, 9), [q("本番へ上げますか？", ["上げる", "見送る"], 0)]),
              owner("e2", ms(20, 11), "上げる", answers="e1")]
        a = dv.item_asks(ITEM, ev, NOW_MS)
        self.assertEqual(len(a), 1)
        self.assertEqual(a[0]["state"], "answered")
        self.assertEqual(a[0]["answer_kind"], "button")
        self.assertEqual(a[0]["questions"][0], {"kind": "本番に上げる", "rec": 0, "pick": 0})

    def test_multi_question_picks_and_text_lines(self):
        qs = [q("1つ目ですか?", ["A", "B"], 1), q("2つ目ですか?", ["C", "D"], 0)]
        by_picks = dv.item_asks(ITEM, [ask("e1", ms(20), qs), owner("e2", ms(20, 13), "x", answers="e1",
                                                                     decisions=[{"picks": [0]}, {"picks": [0]}])], NOW_MS)
        self.assertEqual([x["pick"] for x in by_picks[0]["questions"]], [0, 0])
        by_text = dv.item_asks(ITEM, [ask("e1", ms(20), qs), owner("e2", ms(20, 13), "1. 1つ目ですか? → B\n2. 2つ目ですか? → 自由な文",
                                                                     answers="e1")], NOW_MS)
        self.assertEqual([x["pick"] for x in by_text[0]["questions"]], [1, None])

    def test_free_text_and_skip_are_not_buttons(self):
        ev = [ask("e1", ms(20), [q("どうしますか？", ["A", "B"], 0)]), owner("e2", ms(20, 13), "別の案で", plain=True)]
        a = dv.item_asks(ITEM, ev, NOW_MS)[0]
        self.assertEqual((a["state"], a["answer_kind"], a["questions"][0]["pick"]), ("answered", "text", None))
        ev = [ask("e1", ms(20), [q("どうしますか？", ["A", "B"], 0)]), owner("e2", ms(20, 13), "見送り", answers="e1", skipped=True)]
        self.assertEqual(dv.item_asks(ITEM, ev, NOW_MS)[0]["answer_kind"], "skip")

    def test_superseded_pending_closed(self):
        ev = [ask("e1", ms(19), [q("1?", ["A"])]), ask("e2", ms(20), [q("2?", ["A"])])]
        a = dv.item_asks(ITEM, ev, NOW_MS)
        self.assertEqual([x["state"] for x in a], ["superseded", "pending"])
        closed = dv.item_asks({**ITEM, "status": "done"}, ev, NOW_MS)
        self.assertEqual(closed[-1]["state"], "closed")

    def test_unlinked_owner_comment_before_next_ask_answers(self):
        ev = [ask("e1", ms(19), [q("1?", ["A"])]), owner("e2", ms(19, 15), "了解、A で"), ask("e3", ms(20), [q("2?", ["A"])])]
        a = dv.item_asks(ITEM, ev, NOW_MS)
        self.assertEqual([x["state"] for x in a], ["answered", "pending"])


class Aggregates(unittest.TestCase):
    def setUp(self):
        self.asks = [
            {"item": 1, "bot": "架空A", "at": ms(20, 9), "state": "answered", "answered_at": ms(20, 11), "answer_kind": "button",
             "questions": [{"kind": "本番に上げる", "rec": 0, "pick": 0}]},
            {"item": 2, "bot": "架空A", "at": ms(20, 9), "state": "answered", "answered_at": ms(21, 9), "answer_kind": "button",
             "questions": [{"kind": "本番に上げる", "rec": 0, "pick": 1}]},
            {"item": 3, "bot": "架空B", "at": ms(21, 8), "state": "pending", "answered_at": None, "answer_kind": None,
             "questions": [{"kind": "その他", "rec": None, "pick": None}]},
            {"item": 4, "bot": "架空B", "at": ms(21, 8), "state": "superseded", "answered_at": None, "answer_kind": None,
             "questions": []},
        ]

    def test_daily_rows(self):
        rows = dv.daily_rows(self.asks, ["2026-12-20", "2026-12-21"])
        d20, d21 = rows
        self.assertEqual((d20["asked"], d20["answered"], d20["latency_median_h"]), (2, 1, 2.0))
        self.assertEqual((d21["asked"], d21["answered"], d21["superseded"], d21["latency_h"]), (2, 1, 1, [24.0]))
        self.assertEqual((d20["rec_n"], d20["rec_hit"], d21["rec_n"], d21["rec_hit"]), (1, 1, 1, 0))

    def test_rec_groups_skip_no_recommended(self):
        g = dv.rec_groups(self.asks, ms(1))
        self.assertEqual(g["kind"], [{"key": "本番に上げる", "n": 2, "hit": 1}])
        self.assertEqual(g["bot"], [{"key": "架空A", "n": 2, "hit": 1}])

    def test_pending_now_uses_needs_you_and_oldest_ask(self):
        items = {3: {"status": "needs_you", "lastActivityAt": ms(21, 17)}, 5: {"status": "needs_you", "lastActivityAt": ms(16, 18)},
                 1: {"status": "in_progress"}}
        p = dv.pending_now(items, self.asks, NOW_MS)
        self.assertEqual((p["n"], p["oldest_days"], p["over3"], p["pending_asks"]), (2, 5.0, 1, 1))

    def test_metric_rows_have_no_text(self):
        rep = {"generated_at": NOW.isoformat(), "orca": {"ok": True, "rows": dv.daily_rows(self.asks, ["2026-12-21"])}}
        rows = dv.metric_rows(rep)
        self.assertEqual(rows[0]["metric"], "kpi_decision_ask_day")
        self.assertEqual(rows[0]["recorded_at"], "2026-12-21")
        self.assertNotIn("架空の問い", str(rows))

    def test_collect_reports_error_not_zero(self):
        def boom(args):
            raise RuntimeError("Orca が動いていない")
        rep = dv.collect(NOW, run=boom)
        self.assertFalse(rep["orca"]["ok"])
        self.assertNotIn("rows", rep["orca"])


class Paging(unittest.TestCase):
    def fake_run(self):
        calls = []

        def run(args):
            calls.append(args)
            if "--after" not in args:
                return {"item": {"number": 9}, "events": [{"id": "e1"}], "nextCursor": "e1"}
            if args[-1] == "e1":
                return {"events": [{"id": "e2"}], "nextCursor": "e2"}
            return {"events": [{"id": "e3"}], "nextCursor": None}
        return run, calls

    def test_volume_reads_all_pages(self):
        run, calls = self.fake_run()
        _, events = dv.item_events(run, 9)
        self.assertEqual([e["id"] for e in events], ["e1", "e2", "e3"])
        self.assertEqual(len(calls), 3)

    def test_decisions_sync_reads_all_pages(self):
        run, _ = self.fake_run()
        res = sync.show_all(run, 9)
        self.assertEqual([e["id"] for e in res["events"]], ["e1", "e2", "e3"])
        self.assertEqual(res["item"], {"number": 9})


if __name__ == "__main__":
    unittest.main()
