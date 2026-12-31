#!/usr/bin/env python3
"""要フォロー同期: 件数・日数だけの変化で、閉じたタスクを開き直さない（ネットワーク不要・値は架空）。"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "scripts"))

import jarvis_watch_todoist_sync as sync  # noqa: E402
import jarvis_watch_user_ack as ack  # noqa: E402

CLOSED = {"id": "T1", "checked": True}


def key(summary: str, level: str = "warn", wid: str = "sample") -> str:
    return ack.build_reopen_key(wid, level=level, summary=summary)


class KeyTests(unittest.TestCase):
    def test_only_counts_or_days_differ(self):
        for a, b in [
            ("確認待ち 3件", "確認待ち 1,204件"),
            ("期限（残り-93日） 超過", "期限（残り-94日） 超過"),
            ("要検討 残6日", "要検討 残5日"),
            ("12日超過", "13日超過"),
            ("最終 5分前", "最終 48分前"),
        ]:
            with self.subTest(a=a):
                self.assertEqual(key(a), key(b))

    def test_real_changes_stay_different(self):
        for a, b in [
            ("失敗 0件", "失敗 3件"),
            ("残り3日", "残り-1日"),
            ("請求 1,000円", "請求 2,000円"),
            ("期限 2030-01-05", "期限 2030-02-05"),
            ("1月5日 引落", "1月9日 引落"),
            ("第9回 未定", "第10回 未定"),
            ("A の失敗 3件", "B の失敗 3件"),
        ]:
            with self.subTest(a=a):
                self.assertNotEqual(key(a), key(b))
        self.assertNotEqual(key("確認待ち 3件", "warn"), key("確認待ち 3件", "attention"))

    def test_zaim_uses_level_and_import_result_only(self):
        a = key("費目を 13 件直しました · 日常ペア 10", wid="zaim_quality")
        b = key("費目を 2 件直しました / 学習 4 件 · 日常ペア 11", wid="zaim_quality")
        self.assertEqual(a, b)
        self.assertNotEqual(a, key("費目を 2 件直しました／CSV週次失敗: x", wid="zaim_quality"))

    def test_old_record_without_key(self):
        prev = {"fingerprint": "watch|sample|warn|確認待ち 3件"}
        self.assertTrue(ack.is_same_matter(prev, "sample", key("確認待ち 5件")))
        self.assertFalse(ack.is_same_matter(prev, "sample", key("確認待ち 5件／別の件")))
        self.assertFalse(ack.is_same_matter({}, "sample", key("確認待ち 5件")))

    def test_old_record_cut_at_120(self):
        body = "あ" * 100
        old = ack.build_fingerprint("sample", level="warn", summary=f"9件 {body} 連携の遅れ 123件 と続き", payload={})
        prev = {"fingerprint": old}
        self.assertTrue(ack.is_same_matter(prev, "sample", key(f"10件 {body} 連携の遅れ 4件 と続き")))
        self.assertFalse(ack.is_same_matter(prev, "sample", key(f"10件 い{body} 連携の遅れ 4件")))

    def test_dashboard_fingerprint_unchanged(self):
        """画面（TS 側）と揃えている指紋は変えていない。"""
        self.assertEqual(
            ack.build_fingerprint("s", level="warn", summary="待ち 3件 残り5日", payload={}),
            "watch|s|warn|待ち 3件 残りN日",
        )


class SyncTests(unittest.TestCase):
    def run_sync(self, rows, prev, task=None):
        calls: list[tuple[str, str]] = []
        saved: dict = {}

        def req(method, path, **kw):
            calls.append((method, path))
            return dict(task or CLOSED) if method == "GET" else {}

        with mock.patch.object(sync, "_fetch_watches", return_value=rows), mock.patch.object(
            sync, "_load_state", return_value={"todoist_by_watch_id": {"sample": prev}}
        ), mock.patch.object(sync, "_load_hints", return_value={}), mock.patch.object(
            sync, "_save_state", side_effect=saved.update
        ), mock.patch.object(sync, "_save_hints"), mock.patch.object(
            sync, "_todoist_req", side_effect=req
        ), mock.patch.object(sync, "_patch_watch_payload", return_value={}), mock.patch.object(
            sys, "argv", ["x", "--apply"]
        ):
            self.assertEqual(sync.main(), 0)
        return [p for m, p in calls if m == "POST"], saved["todoist_by_watch_id"]["sample"]

    @staticmethod
    def row(summary, level="warn"):
        return {"id": "sample", "status": "active", "level": level, "summary": summary, "payload": {}}

    def closed_prev(self, summary="確認待ち 3件"):
        _, prev = self.run_sync([self.row(summary)], {"task_id": "T1", "fingerprint": "x"})
        self.assertTrue(prev["completed_at"] and prev["reopen_key"])
        return prev

    def test_count_change_keeps_closed(self):
        posts, prev = self.run_sync([self.row("確認待ち 8件")], self.closed_prev())
        self.assertEqual(posts, [])
        self.assertTrue(prev["completed_at"])

    def test_level_change_reopens(self):
        posts, prev = self.run_sync([self.row("確認待ち 8件", "attention")], self.closed_prev())
        self.assertIn("/tasks/T1/reopen", posts)
        self.assertNotIn("reopen_key", prev)
        self.assertNotIn("completed_at", prev)

    def test_recurrence_after_ok_reopens(self):
        for gone in ([self.row("問題なし", "ok")], [{**self.row("別", "ok"), "id": "other"}]):
            with self.subTest(gone=gone[0]["id"]):
                _, prev = self.run_sync(gone, self.closed_prev())
                self.assertTrue(prev["cleared_at"])
                posts, prev = self.run_sync([self.row("確認待ち 8件")], prev)
                self.assertIn("/tasks/T1/reopen", posts)
                self.assertNotIn("cleared_at", prev)

    def test_empty_watch_list_is_not_treated_as_cleared(self):
        _, prev = self.run_sync([], self.closed_prev())
        self.assertNotIn("cleared_at", prev)


if __name__ == "__main__":
    unittest.main()
