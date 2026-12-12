#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""58_ 段階3: 日1回の補完照合。本番 Supabase・Todoist・Slack には触らない（偽物で確かめる）。"""
from __future__ import annotations

import json
import sys
import unittest
import urllib.parse
from datetime import datetime, timedelta, timezone
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "scripts"))

import jarvis_todoist_event_reconcile as rc  # noqa: E402
import jarvis_todoist_webhook_handle as wh  # noqa: E402

NOW = datetime(2026, 12, 12, 0, 0, 0, tzinfo=timezone.utc)


def _iso(dt: datetime) -> str:
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ")


class FakeSb:
    def __init__(self, rows=None, meta=None, fail_meta=False):
        self.rows = list(rows or [])
        self.meta = dict(meta or {})
        self.fail_meta = fail_meta
        self.inserted: list[dict] = []

    def __call__(self, method, path_qs, *, body=None, prefer=None):
        table, _, qs = path_qs.partition("?")
        params = dict(urllib.parse.parse_qsl(qs, keep_blank_values=True))
        if table == "sync_meta":
            if method == "GET":
                if self.fail_meta:
                    raise OSError("boom")
                key = params["key"].split(".", 1)[1]
                return [{"value": self.meta[key]}] if key in self.meta else []
            for b in body:
                self.meta[b["key"]] = b["value"]
            return None
        assert table == "todoist_webhook_events"
        if method == "GET":
            raw = params["event_id"]
            assert raw.startswith("in.(")
            ids = [s.strip('"') for s in raw[4:-1].split(",")]
            return [dict(r) for r in self.rows if r["event_id"] in ids]
        if method == "POST":
            have = {r.get("delivery_id") for r in self.rows}
            for b in body:
                if b["delivery_id"] in have:
                    continue
                eid = f"todoist:{b['event_name']}:{b['event_data']['id']}"
                self.rows.append({**b, "event_id": eid, "created_at": _iso(NOW)})
                self.inserted.append(b)
            return None
        raise AssertionError(method)


class FakeTodoist:
    def __init__(self, acts_by_type, fail=False):
        self.acts = acts_by_type
        self.fail = fail
        self.calls: list[dict] = []

    def __call__(self, path, params):
        assert path == "/activities"
        self.calls.append(dict(params))
        if self.fail:
            raise OSError("todoist down")
        key = (params["object_type"], params["event_type"])
        return {"results": self.acts.get(key, []), "next_cursor": None}


def _note(aid, oid, at, content="おねがい", uid="999"):
    return {
        "id": aid,
        "object_type": "note",
        "event_type": "added",
        "object_id": oid,
        "parent_item_id": "t1",
        "parent_project_id": "p1",
        "initiator_id": uid,
        "event_date": _iso(at),
        "extra_data": {"content": content},
    }


def _done(aid, oid, at):
    return {
        "id": aid,
        "object_type": "item",
        "event_type": "completed",
        "object_id": oid,
        "parent_project_id": "p1",
        "initiator_id": "999",
        "event_date": _iso(at),
        "extra_data": {"content": "[要フォロー] 例"},
    }


def _have(event_name, oid, at):
    return {"event_id": f"todoist:{event_name}:{oid}", "created_at": _iso(at), "delivery_id": f"d-{oid}"}


CFG = dict(rc.DEFAULTS)


def _run(sb, td, *, apply=True, if_due=True, now=NOW):
    ops: list[str] = []
    code = rc.run(sb, td, CFG, apply=apply, if_due=if_due, now=now, post_ops=ops.append, log=lambda m: None)
    return code, ops


class TestReconcile(unittest.TestCase):
    def test_only_missing_rows_are_added(self):
        t = NOW - timedelta(hours=3)
        sb = FakeSb(rows=[_have("note:added", "c1", t)])
        td = FakeTodoist({("note", "added"): [_note("a1", "c1", t), _note("a2", "c2", t)]})
        code, ops = _run(sb, td)
        self.assertEqual(code, 0)
        self.assertEqual([b["event_data"]["id"] for b in sb.inserted], ["c2"])
        self.assertEqual(sb.inserted[0]["delivery_id"], "reconcile:a2")
        self.assertEqual(sb.inserted[0]["event_data_extra"]["source"], "reconcile")
        self.assertEqual(ops, [])
        last = json.loads(sb.meta[rc.META_KEY])
        self.assertEqual(last["inserted"], 1)
        self.assertEqual(last["ran_at"], _iso(NOW))

    def test_added_row_reads_like_webhook(self):
        row = rc.to_row("note:added", _note("a9", "c9", NOW, content="見て", uid="42"))
        s = wh._summarize({**row, "id": 1, "created_at": _iso(NOW)})
        self.assertEqual((s["task_id"], s["comment"], s["posted_uid"]), ("t1", "見て", "42"))
        row = rc.to_row("item:completed", _done("b9", "t9", NOW))
        s = wh._summarize({**row, "id": 2, "created_at": _iso(NOW)})
        self.assertEqual((s["task_id"], s["task_title"]), ("t9", "[要フォロー] 例"))

    def test_item_completed_far_apart_is_new_completion(self):
        t = NOW - timedelta(hours=2)
        sb = FakeSb(rows=[_have("item:completed", "t1", t - timedelta(days=1))])
        td = FakeTodoist({("item", "completed"): [_done("b1", "t1", t)]})
        _run(sb, td)
        self.assertEqual(len(sb.inserted), 1)

    def test_item_completed_close_is_same(self):
        t = NOW - timedelta(hours=2)
        sb = FakeSb(rows=[_have("item:completed", "t1", t + timedelta(seconds=3))])
        td = FakeTodoist({("item", "completed"): [_done("b1", "t1", t)]})
        _run(sb, td)
        self.assertEqual(sb.inserted, [])

    def test_second_run_same_day_does_nothing(self):
        sb = FakeSb(meta={rc.META_KEY: json.dumps({"ran_at": _iso(NOW - timedelta(hours=5)), "until": _iso(NOW)})})
        td = FakeTodoist({})
        code, _ = _run(sb, td)
        self.assertEqual(code, 0)
        self.assertEqual(td.calls, [])

    def test_window_continues_from_last_until_with_overlap(self):
        prev = NOW - timedelta(hours=24)
        sb = FakeSb(meta={rc.META_KEY: json.dumps({"ran_at": _iso(prev), "until": _iso(prev)})})
        td = FakeTodoist({})
        _run(sb, td)
        self.assertEqual(td.calls[0]["date_from"], _iso(prev - timedelta(minutes=60)))
        self.assertEqual(td.calls[0]["date_to"], _iso(NOW - timedelta(minutes=30)))

    def test_window_capped_by_max_lookback(self):
        old = NOW - timedelta(days=30)
        since, _ = rc.window({"until": _iso(old)}, CFG, NOW)
        self.assertEqual(since, NOW - timedelta(days=7))

    def test_meta_read_failure_is_not_first_run(self):
        sb = FakeSb(fail_meta=True)
        td = FakeTodoist({("note", "added"): [_note("a1", "c1", NOW - timedelta(hours=1))]})
        code, ops = _run(sb, td)
        self.assertEqual(code, 1)
        self.assertEqual(td.calls, [])
        self.assertEqual(sb.inserted, [])

    def test_todoist_failure_keeps_range_and_posts_ops_once(self):
        prev = NOW - timedelta(hours=24)
        sb = FakeSb(meta={rc.META_KEY: json.dumps({"ran_at": _iso(prev), "until": _iso(prev)})})
        code, ops = _run(sb, FakeTodoist({}, fail=True))
        self.assertEqual(code, 1)
        self.assertEqual(len(ops), 1)
        self.assertIn("失敗", ops[0])
        last = json.loads(sb.meta[rc.META_KEY])
        self.assertEqual(last["until"], _iso(prev))  # 範囲は進めない
        self.assertEqual(last["ran_at"], _iso(NOW))  # 5分ごとに再試行・連投しない
        # 同じ日のうちは再試行しない
        code2, ops2 = _run(sb, FakeTodoist({}, fail=True), now=NOW + timedelta(minutes=5))
        self.assertEqual((code2, ops2), (0, []))

    def test_dry_run_adds_nothing_and_records_nothing(self):
        sb = FakeSb()
        td = FakeTodoist({("note", "added"): [_note("a1", "c1", NOW - timedelta(hours=1))]})
        _run(sb, td, apply=False)
        self.assertEqual(sb.inserted, [])
        self.assertNotIn(rc.META_KEY, sb.meta)

    def test_cap_defers_rest_and_stops_range_before_it(self):
        cfg_cap = {**CFG, "max_insert": 2}
        acts = [_note(f"a{i}", f"c{i}", NOW - timedelta(hours=5 - i)) for i in range(4)]
        sb = FakeSb()
        ops: list[str] = []
        rc.run(sb, FakeTodoist({("note", "added"): acts}), cfg_cap, apply=True, if_due=True, now=NOW,
               post_ops=ops.append, log=lambda m: None)
        self.assertEqual([b["event_data"]["id"] for b in sb.inserted], ["c0", "c1"])
        last = json.loads(sb.meta[rc.META_KEY])
        self.assertEqual(last["deferred"], 2)
        self.assertEqual(last["until"], _iso(NOW - timedelta(hours=3) - timedelta(seconds=1)))
        self.assertEqual(len(ops), 1)

    def test_rerun_does_not_double_insert(self):
        t = NOW - timedelta(hours=3)
        sb = FakeSb()
        td = FakeTodoist({("note", "added"): [_note("a1", "c1", t)]})
        _run(sb, td, if_due=False)
        _run(sb, td, if_due=False)
        self.assertEqual(len(sb.inserted), 1)

    def test_missing_token_skips(self):
        code, _ = _run(FakeSb(), None)
        self.assertEqual(code, 0)

    def test_config_file_loads(self):
        cfg = rc.load_config()
        self.assertEqual(cfg["event_names"], ["note:added", "item:completed"])


if __name__ == "__main__":
    unittest.main()
