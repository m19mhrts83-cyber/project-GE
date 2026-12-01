#!/usr/bin/env python3
"""slack_feedback.py のテスト（ネットワーク不要）。"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "scripts"))

import slack_feedback as sf  # noqa: E402

URL = "https://example.slack.com/archives/C0TEST/p1764650000123456"


class SlackFeedbackTests(unittest.TestCase):
    def test_thread_ts(self):
        self.assertEqual(sf.thread_ts_of(URL), "1764650000.123456")
        self.assertEqual(sf.thread_ts_of(URL + "?thread_ts=1764640000.000100&cid=C0TEST"), "1764640000.000100")

    def test_row_shape(self):
        row = sf.feedback_row(bot="300", quote="読みづらい", fix="結論を先に", thread=URL, subject="結論が後ろ")
        self.assertEqual(row["surface"], "slack_feedback")
        self.assertEqual(row["action"], "rule_accept")
        self.assertEqual(row["source"], "slack")
        self.assertEqual(row["target_type"], "slack_thread")
        self.assertEqual(row["target_id"], URL)
        self.assertEqual(row["employee"], "300")
        self.assertEqual(row["subject"], "結論が後ろ")
        self.assertEqual(row["note"], "読みづらい")
        self.assertEqual(row["ai_proposal"], "結論を先に")
        self.assertEqual(row["payload"]["kind"], "slack_feedback")
        self.assertEqual(row["payload"]["outcome"], "take")
        self.assertEqual(row["payload"]["v"], 1)
        self.assertEqual(row["payload"]["idem_key"], "slack_feedback:1764650000.123456:300")

    def test_quote_kept_verbatim(self):
        q = "  何が言いたいか\n分からない  "
        row = sf.feedback_row(bot="600", quote=q, fix="要約を先頭に", thread=URL)
        self.assertEqual(row["note"], q)

    def test_list_format(self):
        self.assertEqual(sf.format_list([]), "直近の指摘：0件")
        text = sf.format_list([{"created_at": "2026-12-02T01:00:00+00:00", "employee": "300",
                                "note": "読みづらい", "ai_proposal": "結論を先に"}])
        self.assertIn("12/02 300「読みづらい」", text)
        self.assertIn("→ 結論を先に", text)

    def test_weekly_repeat_first(self):
        rows = [
            {"created_at": "2026-12-01T00:00:00Z", "employee": "600", "subject": "一回だけ", "note": "a", "ai_proposal": "x"},
            {"created_at": "2026-12-02T00:00:00Z", "employee": "300", "subject": "結論が後ろ", "note": "b", "ai_proposal": "y"},
            {"created_at": "2026-11-30T00:00:00Z", "employee": "100", "subject": "結論が 後ろ", "note": "c", "ai_proposal": "z"},
        ]
        text = sf.format_weekly(rows)
        self.assertLess(text.index("繰り返し（"), text.index("1回だけ"))
        self.assertIn("2回 100・300", text)


if __name__ == "__main__":
    unittest.main()
