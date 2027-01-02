from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import jarvis_audit_collect as co  # noqa: E402
import jarvis_audit_events as au  # noqa: E402

T = 1798800000000  # 架空の時刻（ms）
SECRET = "架空の本文（書き出してはいけない）"


def ev(i, kind, dt, data, actor="bot"):
    return {"id": f"e{i}", "kind": kind, "actor": actor, "at": T + dt, "data": data}


FIRST = {"item": {"links": [{"kind": "dispatch", "ref": "ctx_a", "latest": None}, {"kind": "automation", "ref": "au1"}]},
         "events": [ev(1, "made", 0, {"title": SECRET}),
                    ev(2, "linked", 1000, {"links": ["dispatch:ctx_a"]})],
         "nextCursor": "e2"}
NEXT = {"events": [ev(3, "commented", 2000, {"text": SECRET + " slack:T1:C1:1798800000.000100"}),
                   ev(4, "status", 9000, {"from": "in_progress", "to": "needs_you"})], "nextCursor": None}


def fake_run(args):
    if args[:3] == ["bot", "item", "show"]:
        return NEXT if "--after" in args else FIRST
    if args[:2] == ["orchestration", "worker-show"]:
        return {"dispatch": {"dispatchedAt": "2027-01-01 00:00:01", "completedAt": "2027-01-01 00:00:05"}}
    if args[:2] == ["automations", "runs"]:
        return {"runs": [{"id": "r1", "startedAt": T + 500, "status": "completed"}]}
    return None


def fake_slack(channel, ts):
    return [{"ts": ts, "user": "U1", "text": SECRET}, {"ts": "1798800001.000200", "bot_id": "B1", "text": SECRET}]


class CollectTest(unittest.TestCase):
    def setUp(self):
        self.rows = co.collect(727, run=fake_run, slack=fake_slack)
        self.events = {r["event_key"]: r for r in self.rows if r["record"] == "event"}

    def test_every_event_traces_to_the_first_record(self):
        t = co.trace(self.rows)
        self.assertEqual(t["roots"], ["orca_item:e1"])
        self.assertEqual(t["unresolved"], [])
        self.assertEqual(self.events["slack:C1:1798800000.000100"]["parent_key"], "orca_item:e3")
        self.assertEqual(self.events["orca_worker:ctx_a:start"]["parent_key"], "orca_item:e2")

    def test_no_text_is_kept_and_rows_are_valid_for_the_judge(self):
        dump = json.dumps(self.rows, ensure_ascii=False)
        self.assertNotIn(SECRET, dump)
        self.assertNotIn("架空", dump)
        self.assertEqual(au.judge(self.rows)["findings"], [])  # 送信の出来事が無いので判定は出ない
        self.assertTrue(all(r.get("actor_confirmed") is not True for r in self.events.values()))

    def test_unreadable_source_is_collection_down_not_empty(self):
        rows = co.collect(727, run=fake_run, slack=lambda *a: None)
        self.assertEqual(au.judge(rows)["collection_down"], ["slack"])
        rows = co.collect(727, run=lambda a: None, slack=fake_slack)
        self.assertEqual(au.judge(rows)["collection_down"], ["orca_item"])


if __name__ == "__main__":
    unittest.main()
