#!/usr/bin/env python3
"""まだカードに出していない古い要対応を pool に足す（KPI アイテム589・ネットワーク不要）。"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "scripts"))

import jarvis_mail_action_slack_post as ma  # noqa: E402


class UnshownBacklogTests(unittest.TestCase):
    def test_adds_old_unshown_after_recent(self):
        recent = [{"id": "new1", "payload": {}}, {"id": "new2", "payload": {}}]
        backlog = [{"id": "old1", "payload": {}}, {"id": "new1", "payload": {}}]
        out = ma.merge_unshown_backlog(recent, backlog)
        self.assertEqual([x["id"] for x in out], ["new1", "new2", "old1"])

    def test_skips_already_posted(self):
        backlog = [{"id": "old1", "payload": {"slack_ma_posted_at": "2026-12-19T15:27:13+0900"}}]
        self.assertEqual(ma.merge_unshown_backlog([], backlog), [])

    def test_skips_owner_chose_wait(self):
        backlog = [{"id": "w", "payload": {"loopware_stay_reason": "waiting",
                                           "loopware_hesitated_at": "2026-12-13T04:19:16Z"}}]
        self.assertEqual(ma.merge_unshown_backlog([], backlog), [])

    def test_old_high_score_can_win_slot(self):
        fresh_low = {"id": "f", "kind": "chat", "lane": "partner", "subject": "了解です", "payload": {}}
        old_high = {"id": "o", "kind": "mail", "lane": "general", "priority": "high",
                    "subject": "ご回答のお願い", "received_at": "2026-12-01T09:00:00+09:00", "payload": {}}
        rows = ma.merge_unshown_backlog([fresh_low], [old_high])
        ranked = ma.rank_candidates(rows, limit=1)
        self.assertEqual(ranked[0]["id"], "o")


if __name__ == "__main__":
    unittest.main()
