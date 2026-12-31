# -*- coding: utf-8 -*-
"""自動見送りの挿入にも created を1件だけ残す（アイテム813）。値は架空。"""
from __future__ import annotations

import inspect
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import jarvis_kurashift_deal_events as ev  # noqa: E402


class _Res:
    def __init__(self, data):
        self.data = data


class _Query:
    def __init__(self, sb):
        self.sb = sb
        self.filters: dict[str, str] = {}
        self.mode = "select"
        self.row = None

    def select(self, _cols):
        return self

    def eq(self, k, v):
        self.filters[k] = v
        return self

    def limit(self, _n):
        return self

    def insert(self, row):
        self.mode = "insert"
        self.row = row
        return self

    def execute(self):
        if self.sb.fail_select and self.mode == "select":
            raise RuntimeError("read failed")
        if self.mode == "insert":
            self.sb.events.append(self.row)
            return _Res([self.row])
        hits = [
            e
            for e in self.sb.events
            if all(e.get(k) == v for k, v in self.filters.items())
        ]
        return _Res(hits[:1])


class FakeSb:
    def __init__(self, events=None, fail_select=False):
        self.events = list(events or [])
        self.fail_select = fail_select

    def table(self, _name):
        return _Query(self)


class CreatedEventOnceTest(unittest.TestCase):
    def test_writes_when_missing(self):
        sb = FakeSb()
        ok = ev.insert_created_event_once(
            sb, deal_id="d-1", summary="取込（自動見送り）: 架空", to_status="passed",
            payload={"source": "mail_admin", "auto_pass_reason": "test_reason"},
        )
        self.assertTrue(ok)
        self.assertEqual(len(sb.events), 1)
        e = sb.events[0]
        self.assertEqual((e["deal_id"], e["event_type"], e["to_status"]), ("d-1", "created", "passed"))
        self.assertEqual(e["payload"]["auto_pass_reason"], "test_reason")

    def test_skips_when_created_exists(self):
        sb = FakeSb([{"deal_id": "d-1", "event_type": "created"}])
        self.assertFalse(ev.insert_created_event_once(sb, deal_id="d-1", to_status="passed"))
        self.assertEqual(len(sb.events), 1)

    def test_other_event_or_other_deal_does_not_block(self):
        sb = FakeSb([
            {"deal_id": "d-1", "event_type": "status_change"},
            {"deal_id": "d-2", "event_type": "created"},
        ])
        self.assertTrue(ev.insert_created_event_once(sb, deal_id="d-1"))
        self.assertEqual(sum(1 for e in sb.events if e["event_type"] == "created"), 2)

    def test_twice_writes_once(self):
        sb = FakeSb()
        ev.insert_created_event_once(sb, deal_id="d-1")
        ev.insert_created_event_once(sb, deal_id="d-1")
        self.assertEqual(len(sb.events), 1)

    def test_read_failure_does_not_write(self):
        sb = FakeSb(fail_select=True)
        self.assertFalse(ev.insert_created_event_once(sb, deal_id="d-1"))
        self.assertEqual(sb.events, [])

    def test_auto_pass_insert_calls_created_once(self):
        import jarvis_kurashift_property_mail_match as m

        src = inspect.getsource(m.main)
        i_pass = src.index('ins_pass = sb.table("kurashift_re_deals").insert(row)')
        i_evt = src.index("insert_created_event_once(", i_pass)
        i_end = src.index("mail_grok と同じ調査の写しを除外", i_pass)
        self.assertLess(i_evt, i_end)
        self.assertIn('to_status="passed"', src[i_evt:i_end])


if __name__ == "__main__":
    unittest.main()
