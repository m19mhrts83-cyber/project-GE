"""Slack ゲートの Yes が送信前の判定で止まった印を、保留リマインドに出す（2026-12-28）。見本の値だけ。"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import jarvis_property_gate_lib as lib  # noqa: E402


def _item(gate):
    return {"deal_id": "d1", "posted_at": "2030-01-01T00:00:00+00:00", "reason": "見本の理由",
            "deal": {"id": "d1", "title": "見本の物件", "summary_json": {"property_gate": gate}}}


class SendBlockedReminderTest(unittest.TestCase):
    def test_line_in_text_and_blocks(self):
        it = _item({"send_blocked": {"reason": "sibling_passed", "sibling_id": "d0"}})
        text = lib.format_reminder([it], date_str="2030-01-02")
        self.assertIn("⚠️ 送れませんでした（同じ物件の別の案件が見送り済み）", text)
        blocks = lib.reminder_blocks([it], date_str="2030-01-02")
        self.assertIn("送れませんでした（同じ物件の別の案件が見送り済み）", blocks[1]["text"]["text"])

    def test_no_line_without_mark_and_unknown_reason(self):
        self.assertEqual(lib.send_blocked_line(_item({})["deal"]), "")
        self.assertNotIn("送れませんでした", lib.format_reminder([_item(None)], date_str="2030-01-02"))
        self.assertEqual(lib.send_blocked_line(_item({"send_blocked": {"reason": "x"}})["deal"]), "送れませんでした（x）")


if __name__ == "__main__":
    unittest.main()
