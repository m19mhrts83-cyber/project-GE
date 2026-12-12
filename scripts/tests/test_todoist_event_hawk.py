#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""58_ 段階4: 担当未定・要判断だけホークへ（タスクにラベル「要ホーク」）。

本番 Supabase・Todoist・Slack には触らない（メモリ上の偽 PostgREST と偽 Todoist）。
"""
from __future__ import annotations

import os
import sys
import unittest
import urllib.parse
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "scripts"))

import jarvis_todoist_event_hawk as hk  # noqa: E402
import jarvis_todoist_event_lifecycle as lcm  # noqa: E402
import jarvis_todoist_webhook_handle as wh  # noqa: E402

NOW = datetime(2026, 12, 12, 1, 0, 0, tzinfo=timezone.utc)  # JST 10:00
BOUNDARY = NOW - timedelta(days=10)
SELF = "60814751"
HUMAN = "11111"


def _iso(dt: datetime) -> str:
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ")


def _event_id(row: dict) -> str:
    """段階1の生成列と同じ式。"""
    ed = row.get("event_data") or {}
    return f"todoist:{row['event_name']}:{ed.get('id') or row['id']}"


class FakeSb:
    """必要な分だけの PostgREST もどき。"""

    def __init__(self, rows=None, meta=None, *, fail_meta=False, fail_routed=False):
        self.rows: dict[int, dict] = {}
        self.meta = dict(meta or {})
        self.fail_meta = fail_meta
        self.fail_routed = fail_routed
        self.writes: list[tuple[str, str]] = []
        for r in rows or []:
            self._add(r)

    def _add(self, r: dict) -> None:
        r = dict(r)
        r.setdefault("id", max(self.rows, default=0) + 1)
        r.setdefault("created_at", _iso(NOW))
        r.setdefault("routed_to", None)
        r["event_id"] = _event_id(r)
        self.rows[r["id"]] = r

    @staticmethod
    def _get(row, key):
        if "->>" in key:
            col, _, sub = key.partition("->>")
            return (row.get(col) or {}).get(sub)
        return row.get(key)

    def _match(self, row, key, op_val):
        op, _, val = op_val.partition(".")
        v = self._get(row, key)
        if op == "eq":
            return str(v) == val
        if op == "is" and val == "null":
            return v is None
        if op == "neq":
            return str(v) != val
        if op == "in":
            vals = [x.strip('"') for x in val.strip("()").split(",")]
            return str(v) in vals
        if op in ("gte", "lt"):
            a, b = lcm.parse_ts(v), lcm.parse_ts(val)
            return a >= b if op == "gte" else a < b
        raise AssertionError(op_val)

    def __call__(self, method, path_qs, *, body=None, prefer=None):
        table, _, qs = path_qs.partition("?")
        params = urllib.parse.parse_qsl(qs, keep_blank_values=True)
        if method != "GET":
            self.writes.append((method, table))
        if table == "sync_meta":
            if method == "GET":
                if self.fail_meta:
                    raise OSError("boom")
                key = dict(params)["key"].split(".", 1)[1]
                return [{"value": self.meta[key]}] if key in self.meta else []
            for b in body:
                self.meta[b["key"]] = b["value"]
            return None
        assert table == "todoist_webhook_events"
        if method == "POST":
            have = {r.get("delivery_id") for r in self.rows.values()}
            for b in body:
                if b.get("delivery_id") in have:
                    continue  # UNIQUE＋ignore-duplicates
                self._add(b)
            return None
        filters = [(k, v) for k, v in params if k not in ("select", "order", "limit", "on_conflict")]
        if self.fail_routed and any(k == "routed_to" for k, _ in filters):
            raise OSError("column routed_to does not exist")
        hits = [r for r in self.rows.values() if all(self._match(r, k, v) for k, v in filters)]
        if method == "GET":
            return [dict(h) for h in hits]
        if method == "PATCH":
            for h in hits:
                h.update(body)
            return [dict(h) for h in hits]
        raise AssertionError(method)


class EnvCase(unittest.TestCase):
    KEYS = (
        "JARVIS_TODOIST_EVENT_HAWK_DISABLE",
        "JARVIS_TODOIST_EVENT_LIFECYCLE_DISABLE",
    )

    def setUp(self):
        self.env = mock.patch.dict(os.environ, {"TODOIST_JARVIS_USER_IDS": SELF})
        self.env.start()
        for k in self.KEYS:
            os.environ.pop(k, None)

    def tearDown(self):
        self.env.stop()


class TestHawkJudgment(EnvCase):
    def test_needs_judgment(self):
        self.assertTrue(hk.needs_judgment("この件どうする？"))
        self.assertFalse(hk.needs_judgment("了承しました。完了で"))
        self.assertFalse(hk.needs_judgment("これ直して"))
        self.assertFalse(hk.needs_judgment("確認のみ"))

    def test_owner(self):
        hc = hk.hawk_cfg({})
        self.assertTrue(hk.task_has_owner({"responsible_uid": "5", "content": "x"}, hc))
        self.assertTrue(hk.task_has_owner({"content": "【312 起票】x"}, hc))
        self.assertTrue(hk.task_has_owner({"content": "x", "labels": ["要ボス"]}, hc))
        self.assertFalse(hk.task_has_owner({"content": "x", "labels": ["agent_team"]}, hc))


class TestHawkRoute(EnvCase):
    def _router(self, sb, task=None, *, set_fail=False, get_fail=False):
        self.set_calls: list[tuple[str, list[str]]] = []

        def get_task(tid):
            if get_fail:
                raise OSError("todoist down")
            return task

        def set_labels(tid, labels):
            if set_fail:
                raise OSError("todoist down")
            self.set_calls.append((tid, labels))

        return hk.HawkRouter(sb, get_task=get_task, set_labels=set_labels, cfg={}, now=lambda: NOW, log=lambda m: None)

    def _row(self, sb, rid=1, item="t1"):
        sb._add({"id": rid, "delivery_id": f"d{rid}", "event_name": "note:added", "event_data": {"id": f"c{rid}", "item_id": item}})
        return sb.rows[rid]

    def test_routes_unowned_judgment_once(self):
        sb = FakeSb()
        row = self._row(sb)
        r = self._router(sb, {"id": "t1", "content": "x", "labels": ["agent_team"]})
        self.assertEqual(r.route(row, task_id="t1", comment="どうする？"), "routed")
        self.assertEqual(self.set_calls, [("t1", ["agent_team", "要ホーク"])])  # 既存ラベルは残す
        self.assertEqual(sb.rows[1]["routed_to"], "hawk")
        self.assertEqual(sb.rows[1]["routed_at"], _iso(NOW))
        # 同じタスクに次の要判断コメントが来ても、もう回さない
        row2 = self._row(sb, 2)
        self.assertEqual(r.route(row2, task_id="t1", comment="どっちにする？"), "already")
        self.assertEqual(len(self.set_calls), 1)

    def test_owned_or_not_judgment_not_routed(self):
        sb = FakeSb()
        row = self._row(sb)
        r = self._router(sb, {"id": "t1", "content": "【317】x"})
        self.assertEqual(r.route(row, task_id="t1", comment="どうする？"), "owned")
        self.assertEqual(r.route(row, task_id="t1", comment="直して"), "not_judgment")
        self.assertEqual(self.set_calls, [])
        self.assertIsNone(sb.rows[1]["routed_to"])

    def test_read_failure_means_no_route(self):
        # 列がまだ無い（migration 前）＝読めない → 回さない
        sb = FakeSb(fail_routed=True)
        row = self._row(sb)
        r = self._router(sb, {"id": "t1", "content": "x"})
        self.assertEqual(r.route(row, task_id="t1", comment="どうする？"), "read_fail")
        self.assertEqual(self.set_calls, [])
        sb2 = FakeSb()
        r2 = self._router(sb2, get_fail=True)
        self.assertEqual(r2.route(self._row(sb2), task_id="t1", comment="どうする？"), "read_fail")

    def test_hidden_task_and_label_failure(self):
        sb = FakeSb()
        row = self._row(sb)
        self.assertEqual(self._router(sb, None).route(row, task_id="t1", comment="どうする？"), "no_task")
        r = self._router(sb, {"id": "t1", "content": "x"}, set_fail=True)
        self.assertEqual(r.route(row, task_id="t1", comment="どうする？"), "label_fail")
        self.assertEqual(sb.rows[1]["routed_to"], "hawk:failed")
        # 失敗した印も「回した」に数える（取り直さない）
        row2 = self._row(sb, 2)
        self.assertEqual(r.route(row2, task_id="t1", comment="どうする？"), "already")

    def test_disable(self):
        os.environ["JARVIS_TODOIST_EVENT_HAWK_DISABLE"] = "1"
        sb = FakeSb()
        r = self._router(sb, {"id": "t1", "content": "x"})
        self.assertEqual(r.route(self._row(sb), task_id="t1", comment="どうする？"), "disabled")
        self.assertEqual(self.set_calls, [])


class TestHandleWiring(EnvCase):
    """317 L1（webhook_handle --reply）から段階4が呼ばれる。"""

    def test_reply_run_routes(self):
        T0 = NOW - timedelta(hours=2)
        rows = [
            {
                "id": 1,
                "delivery_id": "d1",
                "event_name": "note:added",
                "user_id": "1",
                "event_data": {"id": "c1", "item_id": "t1", "content": "これどうする？", "posted_uid": HUMAN},
                "initiator": {"id": HUMAN},
                "created_at": _iso(T0),
                "processed_at": None,
                "status": "new",
                "claimed_by": None,
                "attempts": 0,
                "last_error": None,
            }
        ]
        sb = FakeSb(rows)
        set_calls = []
        with mock.patch.dict(os.environ, {"JARVIS_TODOIST_EVENT_LIFECYCLE_SINCE": _iso(BOUNDARY)}), mock.patch.object(
            sys, "argv", ["x", "--reply"]
        ), mock.patch.object(wh, "_sb_req", sb), mock.patch.object(
            wh, "_process_item_completed", return_value=0
        ), mock.patch.object(wh, "_todoist_comment"), mock.patch.object(
            wh, "_post_ops", return_value=0
        ), mock.patch.object(
            hk, "todoist_get_task", return_value={"id": "t1", "content": "x", "labels": []}
        ), mock.patch.object(
            hk, "todoist_set_labels", side_effect=lambda t, labels: set_calls.append((t, labels))
        ), mock.patch.dict(sys.modules, {"jarvis_watch_todoist_sync": None}), mock.patch.object(
            lcm, "_utcnow", lambda: NOW
        ):
            rc = wh.main()
        self.assertEqual(rc, 0)
        self.assertEqual(sb.rows[1]["status"], "done")
        self.assertEqual(sb.rows[1]["routed_to"], "hawk")
        self.assertEqual(set_calls, [("t1", ["要ホーク"])])


if __name__ == "__main__":
    unittest.main()
