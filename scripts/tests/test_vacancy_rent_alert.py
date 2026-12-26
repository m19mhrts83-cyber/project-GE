"""アイテム500 見直しの目安の判定 — 反響の数え方・当たり/外れ/不明・1回だけ・1行の中身。

架空の部屋・金額・送り主だけ。Gmail・Slack には触れない（差し替え）。状態は一時フォルダ。
"""
import os
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import vacancy_rent_alert as va  # noqa: E402

UNIT = {"name": "架空荘101", "move_out": "2026-01-01", "rents": {"1年目": 50000}, "common_fee": 4000,
        "inquiry": {"match_terms": ["架空荘"], "manual_count": None}}
GCFG = {"query": "to:x@example.invalid", "exclude_from": ["matching-notice"],
        "keywords": ["内見", "申込"], "exclude_subject": ["自動返信"]}
CFG = {"alert": {"vacancy_days": 45, "max_inquiries": 0}, "inquiry_gmail": GCFG, "units": [UNIT]}


def msgs(*items):
    return lambda _q: list(items)


class CountTest(unittest.TestCase):
    def test_counts_only_real_inquiries(self):
        fetch = msgs(
            {"from": "仲介A <a@example.invalid>", "subject": "Re: 架空荘101", "body": "内見希望のお客様がいます"},
            {"from": "matching-notice <n@example.invalid>", "subject": "架空荘 内見", "body": ""},  # 数えない送り主
            {"from": "B <b@example.invalid>", "subject": "【自動返信】架空荘 内見", "body": ""},  # 自動返信
            {"from": "C <c@example.invalid>", "subject": "Re: 架空荘101", "body": "承知しました >内見:可能です"},  # 引用だけ
            {"from": "D <d@example.invalid>", "subject": "別の物件", "body": "内見したい"},  # 物件が違う
        )
        r = va.count_inquiries(UNIT, GCFG, date(2026, 2, 20), fetch)
        self.assertEqual((r["gmail"], r["total"]), (1, 1))

    def test_unreadable_is_unknown_not_zero(self):
        def boom(_q):
            raise RuntimeError("token")
        r = va.count_inquiries(UNIT, GCFG, date(2026, 2, 20), boom)
        self.assertIsNone(r["gmail"])
        self.assertIsNone(r["total"])
        self.assertIn("Gmail が読めない", r["error"])

    def test_manual_count_adds(self):
        u = {**UNIT, "inquiry": {**UNIT["inquiry"], "manual_count": 2}}
        self.assertEqual(va.count_inquiries(u, GCFG, date(2026, 2, 20), msgs())["total"], 2)


class JudgeTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        os.environ["VACANCY_RENT_WATCH_STATE_DIR"] = self.tmp.name
        self.posted = []

    def tearDown(self):
        os.environ.pop("VACANCY_RENT_WATCH_STATE_DIR", None)
        self.tmp.cleanup()

    def post(self, text, dry_run):
        self.posted.append((text, dry_run))
        return not dry_run

    def run_eval(self, today, fetch, dry_run=False):
        return va.evaluate(CFG, today, [60000, 58000, 62000], notify=True, dry_run=dry_run, fetch=fetch, post=self.post)

    def test_hit_once_per_vacancy(self):
        (r,) = self.run_eval(date(2026, 2, 15), msgs())  # 45日・0件
        self.assertEqual(r["result"], "hit")
        self.assertEqual(r["notified"], "#ai-hub に出した")
        self.assertEqual(self.posted[0][0], "【500 空室見張り】架空荘101・空室45日・反響0件→条件見直しの目安（近所中央値との差 1年目-6,000円）")
        (r2,) = self.run_eval(date(2026, 2, 22), msgs())
        self.assertTrue(r2["notified"].startswith("通知済み"))
        self.assertEqual(len(self.posted), 1)

    def test_miss_by_days_and_by_inquiries(self):
        (r,) = self.run_eval(date(2026, 2, 14), msgs())  # 44日
        self.assertEqual(r["result"], "miss")
        fetch = msgs({"from": "A", "subject": "架空荘", "body": "申込が入りました"})
        (r,) = self.run_eval(date(2026, 3, 1), fetch)
        self.assertEqual(r["result"], "miss")
        self.assertEqual(self.posted, [])

    def test_unknown_does_not_notify(self):
        def boom(_q):
            raise RuntimeError("x")
        (r,) = self.run_eval(date(2026, 3, 1), boom)
        self.assertEqual(r["result"], "unknown")
        self.assertEqual(self.posted, [])

    def test_dry_run_keeps_no_state(self):
        (r,) = self.run_eval(date(2026, 3, 1), msgs(), dry_run=True)
        self.assertEqual(r["notified"], "試し（出していない）")
        self.assertFalse(va.state_path().exists())
        self.assertEqual(self.posted[0][1], True)

    def test_no_rule_without_config(self):
        self.assertEqual(va.judge(UNIT, {}, 100, {"total": 0})["result"], "no_rule")

    def test_report_lines(self):
        recs = self.run_eval(date(2026, 2, 15), msgs())
        md = "\n".join(va.report_lines(CFG, recs))
        self.assertIn("| 架空荘101 | 45日 | 0件 | 当たり（知らせる） |", md)


if __name__ == "__main__":
    unittest.main()
