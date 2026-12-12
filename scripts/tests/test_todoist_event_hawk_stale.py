#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""58_ 段階4: 要ホークを付けて48時間返事が無いタスクの数え方。本番には触らない（偽物で確かめる）。"""
from __future__ import annotations

import sys
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "scripts"))

import jarvis_todoist_event_hawk as hk  # noqa: E402

NOW = datetime(2026, 12, 14, 3, 0, 0, tzinfo=timezone.utc)


def _iso(dt: datetime) -> str:
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ")


class FakeSb:
    def __init__(self, rows, fail=False):
        self.rows = rows
        self.fail = fail
        self.qs = ""

    def __call__(self, method, path_qs, **kw):
        assert method == "GET"
        self.qs = path_qs
        if self.fail:
            raise OSError("boom")
        # routed_at <= cutoff の絞りは本物の PostgREST に任せる（ここでは渡した行をそのまま返す）
        return [dict(r) for r in self.rows]


def _task(tid, labels=("要ホーク",), checked=False):
    return {"id": tid, "content": f"タスク{tid}", "labels": list(labels), "checked": checked}


class TestStale(unittest.TestCase):
    def run_stale(self, rows, tasks, comments):
        return hk.stale_routed(
            FakeSb(rows),
            now=NOW,
            cfg={},
            get_task=lambda tid: tasks.get(tid),
            get_comments=lambda tid: comments.get(tid, []),
        )

    def test_counts_only_unanswered_open_labeled(self):
        at = NOW - timedelta(hours=50)
        rows = [{"item_id": t, "routed_at": _iso(at)} for t in ("a", "b", "c", "d", "e")]
        tasks = {
            "a": _task("a"),  # 返事なし → 数える
            "b": _task("b"),  # ホークの返事あり
            "c": _task("c", labels=()),  # ラベルが外れた
            "d": _task("d", checked=True),  # 完了
            # e は見えない（削除・未共有）
        }
        comments = {
            "a": [{"content": "見たよ", "posted_at": _iso(at + timedelta(hours=1))}],
            "b": [{"content": "【ホーク】担当は 3xx", "posted_at": _iso(at + timedelta(hours=2))}],
        }
        items = self.run_stale(rows, tasks, comments)
        self.assertEqual([i["task_id"] for i in items], ["a"])
        self.assertEqual(items[0]["hours"], 50)

    def test_hawk_comment_before_routing_does_not_count(self):
        at = NOW - timedelta(hours=60)
        rows = [{"item_id": "a", "routed_at": _iso(at)}]
        comments = {"a": [{"content": "ホークより 前の話", "posted_at": _iso(at - timedelta(hours=1))}]}
        items = self.run_stale(rows, {"a": _task("a")}, comments)
        self.assertEqual(len(items), 1)

    def test_query_uses_cutoff(self):
        sb = FakeSb([])
        hk.stale_routed(sb, now=NOW, cfg={}, get_task=lambda t: None, get_comments=lambda t: [])
        self.assertIn("routed_to=eq.hawk", sb.qs)
        self.assertIn("routed_at=lte.2026-12-12T03%3A00%3A00Z", sb.qs)

    def test_read_failure_raises(self):
        with self.assertRaises(OSError):
            hk.stale_routed(FakeSb([], fail=True), now=NOW, cfg={},
                            get_task=lambda t: None, get_comments=lambda t: [])

    def test_line(self):
        self.assertEqual(hk.stale_line([], {"stale_hours": 48}), "要ホーク 48時間返事なし 0件")
        line = hk.stale_line([{"task_id": "a", "title": "例", "hours": 50}], {"stale_hours": 48})
        self.assertEqual(line, "要ホーク 48時間返事なし 1件: 例（50時間）")


if __name__ == "__main__":
    unittest.main()
