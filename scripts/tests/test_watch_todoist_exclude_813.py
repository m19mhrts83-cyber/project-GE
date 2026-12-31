#!/usr/bin/env python3
"""要フォロー同期の除外リスト: 入れた見張りは起票も開き直しもしない（ネットワーク不要）。"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "scripts"))

import jarvis_watch_todoist_sync as sync  # noqa: E402


class ExcludeTests(unittest.TestCase):
    def test_yen_rate_is_excluded_in_real_config(self):
        ids = sync._sync_cfg(sync._load_yaml()).get("exclude_watch_ids") or []
        self.assertIn("yen_rate", ids)
        self.assertIn("night_triage", ids)

    def test_excluded_closed_task_is_not_touched(self):
        """閉じたタスクがあり文が変わっていても、Todoist を1回も呼ばない。"""
        state = {
            "todoist_by_watch_id": {
                "yen_rate": {
                    "task_id": "T1",
                    "fingerprint": "watch|yen_rate|info|前の文",
                    "completed_at": "2026-01-01T00:00:00+09:00",
                }
            }
        }
        row = {"id": "yen_rate", "status": "active", "level": "info", "summary": "新しい文", "payload": {}}
        with mock.patch.object(sync, "_fetch_watches", return_value=[row]), mock.patch.object(
            sync, "_load_state", return_value=state
        ), mock.patch.object(sync, "_load_hints", return_value={}), mock.patch.object(
            sync, "_save_state"
        ), mock.patch.object(sync, "_save_hints"), mock.patch.object(
            sync, "_todoist_req"
        ) as req, mock.patch.object(sync, "_patch_watch_payload") as patch_wl, mock.patch.object(
            sys, "argv", ["x", "--apply"]
        ):
            self.assertEqual(sync.main(), 0)
        req.assert_not_called()
        patch_wl.assert_not_called()


if __name__ == "__main__":
    unittest.main()
