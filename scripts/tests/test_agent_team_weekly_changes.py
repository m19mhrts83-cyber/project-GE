"""今週の変化（registry の履歴の差）の決まりを確かめる。Git は呼ばない。"""
import unittest
from datetime import date

from scripts.agent_team_weekly_changes import base_status, classify, diff_week, parse_bots, parse_registry, status_reason, week_start


class WeeklyChangesTest(unittest.TestCase):
    def test_week_start_is_monday(self):
        self.assertEqual(week_start(date(2026, 12, 6)), date(2026, 11, 30))  # 日曜 → その週の月曜
        self.assertEqual(week_start(date(2026, 11, 30)), date(2026, 11, 30))

    def test_base_status_with_reason(self):
        self.assertEqual(base_status("停止（別の係へ統合 2026-12-05）"), "停止")
        self.assertEqual(base_status("廃止（役目を終えた）"), "停止")
        self.assertEqual(base_status("運用確認"), "運用確認")
        self.assertEqual(base_status(""), "候補")
        self.assertEqual(status_reason("停止（別の係へ統合）"), "別の係へ統合")
        self.assertEqual(status_reason("運用"), "")

    def test_classify(self):
        self.assertEqual(classify("候補", "設計中"), "up")
        self.assertEqual(classify("運用確認", "運用"), "up")
        self.assertEqual(classify("運用", "設計中"), "down")
        self.assertEqual(classify("運用確認", "停止"), "stopped")
        self.assertEqual(classify("停止", "設計中"), "resumed")
        self.assertIsNone(classify("運用", "運用"))

    def test_diff_week(self):
        prev = parse_registry("agents:\n  '101': {name: A係, status: 候補}\n  '102': {name: B係, status: 運用確認}\n  '103': {name: C係, status: 設計中}\n")
        cur = parse_registry("agents:\n  '101': {name: A係, status: 設計中}\n  '102': {name: B係, status: 停止（統合）}\n  '104': {name: D係, status: 候補}\n")
        rows = {r["id"]: r for r in diff_week(prev, cur)}
        self.assertEqual(rows["101"]["kind"], "up")
        self.assertEqual(rows["102"]["kind"], "stopped")
        self.assertEqual(rows["102"]["reason"], "統合")
        self.assertEqual(rows["104"]["kind"], "created")
        self.assertEqual(rows["103"]["kind"], "removed")

    def test_unreadable_week_is_not_compared(self):
        cur = parse_registry("agents:\n  '101': {name: A係, status: 候補}\n")
        self.assertEqual(diff_week({}, cur), [])  # 前の版が読めない時に「全員が新規」にしない
        self.assertEqual(parse_registry("agents: [壊れた"), {})

    def test_orca_bot_new_counts_as_created(self):
        old = parse_bots('{"bots":[{"code":"000","nickname":"大佐"}]}')
        new = parse_bots('{"bots":[{"code":"000","nickname":"大佐"},{"code":"800","nickname":"ポン隊長"}]}')
        rows = diff_week(old, new)
        self.assertEqual([(r["kind"], r["id"]) for r in rows], [("created", "bot:800")])
        self.assertEqual(diff_week({}, new), [])  # 前の版が無い週は比べない
        self.assertEqual(parse_bots("壊れた"), {})


if __name__ == "__main__":
    unittest.main()
