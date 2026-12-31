# -*- coding: utf-8 -*-
"""awaiting_grok の時間切れ（アイテム813）。値はすべて架空。"""
from __future__ import annotations

import datetime as dt
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import jarvis_kurashift_re_cleanup as rc  # noqa: E402

NOW = dt.datetime(2027, 1, 10, 0, 0, tzinfo=dt.timezone.utc)


class _Res:
    def __init__(self, data):
        self.data = data


class _Q:
    def __init__(self, sb, table):
        self.sb, self.table, self.f, self.op, self.payload = sb, table, {}, "select", None

    def select(self, *_a, **_k):
        return self

    def eq(self, k, v):
        self.f[k] = v
        return self

    def in_(self, *_a, **_k):
        return self

    def order(self, *_a, **_k):
        return self

    def limit(self, *_a, **_k):
        return self

    def update(self, p):
        self.op, self.payload = "update", p
        return self

    def insert(self, p):
        self.op, self.payload = "insert", p
        return self

    def execute(self):
        sb = self.sb
        if self.table == "kurashift_re_deals" and self.op == "select":
            return _Res([dict(d) for d in sb.deals])
        if self.table == "kurashift_re_deal_events" and self.op == "select":
            if sb.fail_events:
                raise RuntimeError("read failed")
            return _Res([e for e in sb.events if e["deal_id"] == self.f.get("deal_id")][:1])
        if self.table == "kurashift_re_deals" and self.op == "update":
            hit = [d for d in sb.deals if d["id"] == self.f["id"] and d["inquiry_status"] == self.f.get("inquiry_status")]
            for d in hit:
                d.update(self.payload)
            sb.writes.append(("update", self.payload))
            return _Res(hit)
        if self.op == "insert":
            sb.writes.append(("insert", self.payload))
            return _Res([self.payload])
        return _Res([])


class FakeSB:
    def __init__(self, deals, events=()):
        self.deals, self.events, self.writes, self.fail_events = deals, list(events), [], False

    def table(self, name):
        return _Q(self, name)


def deal(i, status="viewing", sj=None, sent=None):
    return {"id": f"d{i}", "title": f"架空物件{i}", "status": status, "inquiry_status": "awaiting_grok",
            "inquiry_sent_at": sent, "summary_json": sj or {}}


def handoff(i, days_ago):
    at = (NOW - dt.timedelta(days=days_ago)).isoformat()
    return {"deal_id": f"d{i}", "event_type": "grok_handoff_sent", "occurred_at": at}


class DaysTest(unittest.TestCase):
    def test_default_is_disabled(self):
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop(rc.GROK_TIMEOUT_ENV, None)
            self.assertEqual(rc.resolve_grok_timeout_days(None), 0)

    def test_env_cli_and_bad_values(self):
        with mock.patch.dict(os.environ, {rc.GROK_TIMEOUT_ENV: "7"}):
            self.assertEqual(rc.resolve_grok_timeout_days(None), 7)
            self.assertEqual(rc.resolve_grok_timeout_days(3), 3)
        with mock.patch.dict(os.environ, {rc.GROK_TIMEOUT_ENV: "abc"}):
            self.assertEqual(rc.resolve_grok_timeout_days(None), 0)
        self.assertEqual(rc.resolve_grok_timeout_days(-5), 0)

    def test_disabled_touches_nothing(self):
        sb = FakeSB([deal(1)], [handoff(1, 30)])
        out = rc.expire_awaiting_grok(sb, days=0, apply=True, now=NOW)
        self.assertFalse(out["enabled"])
        self.assertEqual(sb.writes, [])
        self.assertEqual(sb.deals[0]["inquiry_status"], "awaiting_grok")


class ExpireTest(unittest.TestCase):
    def test_dry_run_lists_without_writing(self):
        sb = FakeSB([deal(1), deal(2)], [handoff(1, 10), handoff(2, 3)])
        out = rc.expire_awaiting_grok(sb, days=7, apply=False, now=NOW)
        self.assertEqual([t["id"] for t in out["targets"]], ["d1"])
        self.assertEqual(out["skipped"], {"within_days": 1})
        self.assertEqual(sb.writes, [])
        self.assertEqual(sb.deals[0]["inquiry_status"], "awaiting_grok")

    def test_apply_moves_and_records(self):
        sb = FakeSB([deal(1, sj={"keep": 1})], [handoff(1, 10)])
        with mock.patch.dict(sys.modules, {"jarvis_deal_stage": mock.Mock()}):
            out = rc.expire_awaiting_grok(sb, days=7, apply=True, now=NOW)
        self.assertEqual(out["applied"], 1)
        d = sb.deals[0]
        self.assertEqual(d["inquiry_status"], "awaiting_first_inquiry")
        sj = d["summary_json"]
        self.assertEqual(sj["keep"], 1)
        self.assertEqual(sj["grok_timeout_from"], "awaiting_grok")
        self.assertTrue(sj["awaiting_kurashift_first_inquiry"])
        self.assertEqual(sj["s1_inquiry_action"], "grok_timeout")
        ev = [p for op, p in sb.writes if op == "insert"][0]
        self.assertEqual(ev["event_type"], "grok_handoff_ready")
        self.assertEqual(ev["actor"], "grok_timeout")
        self.assertEqual(ev["from_status"], "awaiting_grok")
        self.assertEqual(ev["to_status"], "awaiting_first_inquiry")

    def test_already_expired_is_not_repeated_but_newer_handoff_is(self):
        done = (NOW - dt.timedelta(days=20)).isoformat()
        sb = FakeSB([deal(1, sj={"grok_timeout_at": done}), deal(2, sj={"grok_timeout_at": done})],
                    [handoff(1, 30), handoff(2, 9)])
        out = rc.expire_awaiting_grok(sb, days=7, apply=False, now=NOW)
        self.assertEqual([t["id"] for t in out["targets"]], ["d2"])
        self.assertEqual(out["skipped"], {"already_expired": 1})

    def test_unknown_date_and_read_failure_are_not_guessed(self):
        sb = FakeSB([deal(1)], [])
        out = rc.expire_awaiting_grok(sb, days=7, apply=True, now=NOW)
        self.assertEqual(out["skipped"], {"no_handoff_date": 1})
        self.assertEqual(sb.writes, [])
        sb2 = FakeSB([deal(1)], [handoff(1, 30)])
        sb2.fail_events = True
        out2 = rc.expire_awaiting_grok(sb2, days=7, apply=True, now=NOW)
        self.assertEqual(out2["skipped"], {"event_read_failed": 1})
        self.assertEqual(sb2.writes, [])

    def test_fallback_to_inquiry_sent_at(self):
        sent = (NOW - dt.timedelta(days=9)).isoformat()
        sb = FakeSB([deal(1, sent=sent)], [])
        out = rc.expire_awaiting_grok(sb, days=7, apply=False, now=NOW)
        self.assertEqual(len(out["targets"]), 1)

    def test_limit(self):
        sb = FakeSB([deal(1), deal(2)], [handoff(1, 10), handoff(2, 10)])
        out = rc.expire_awaiting_grok(sb, days=7, apply=False, limit=1, now=NOW)
        self.assertEqual(len(out["targets"]), 1)
        self.assertEqual(out["skipped"], {"over_limit": 1})

    def test_changed_meanwhile_is_not_overwritten(self):
        sb = FakeSB([deal(1)], [handoff(1, 10)])
        orig = sb.table

        def racing(name):
            q = orig(name)
            if name == "kurashift_re_deals":
                real = q.execute

                def ex():
                    if q.op == "update":
                        sb.deals[0]["inquiry_status"] = "has_reply"  # 読んだ後に返信が来た
                    return real()
                q.execute = ex
            return q
        sb.table = racing
        out = rc.expire_awaiting_grok(sb, days=7, apply=True, now=NOW)
        self.assertEqual(out["applied"], 0)
        self.assertEqual(sb.deals[0]["inquiry_status"], "has_reply")
        self.assertEqual(out["skipped"], {"changed_meanwhile": 1})

    def test_list_file_has_titles_only_in_file(self):
        sb = FakeSB([deal(1)], [handoff(1, 10)])
        out = rc.expire_awaiting_grok(sb, days=7, apply=False, now=NOW)
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "list.md"
            rc.write_grok_timeout_list(out, str(p))
            self.assertIn("架空物件1", p.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
