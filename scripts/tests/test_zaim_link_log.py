#!/usr/bin/env python3
"""Zaim 連携: ボットの行動の記録（アイテム825）。架空の値だけ。ネットワーク・ブラウザ不要。"""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "scripts"))

import jarvis_zaim_link_log as ll  # noqa: E402

CFG = {"accounts": [
    {"id": "bank_a", "label": "架空銀行A", "match": "★架空銀行A"},
    {"id": "card_b", "label": "架空カードB", "match": "CARD B", "online_match": ["架空カードB"]},
    {"id": "x", "label": "連携しない", "match": "架空連携不可", "unlinkable": True},
]}
NOW = datetime(2026, 12, 31, 12, 0, 0, tzinfo=ll.JST)


class LinkLogTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "actions.jsonl"

    def tearDown(self):
        self.tmp.cleanup()

    def lines(self):
        return [json.loads(x) for x in self.path.read_text(encoding="utf-8").splitlines()]

    def test_record_has_only_six_fields(self):
        self.assertTrue(ll.record("bank_a", "update_press", "stale", "updated", run_id="zaimsync-20261231T120000-ab12cd", at=NOW, path=self.path))
        (e,) = self.lines()
        self.assertEqual(sorted(e), ["action", "at", "key", "result", "run_id", "trigger"])
        self.assertEqual((e["key"], e["action"], e["trigger"], e["result"]), ("bank_a", "update_press", "stale", "updated"))
        self.assertEqual(e["at"], "2026-12-31T12:00:00+0900")

    def test_free_text_is_not_kept(self):
        # 語が決まりの外・文・番号の混じった物は 'other' や空にして残さない
        ll.record("bank_a", "押した", "なんでも", "コードは123456でした", run_id="1234 5678 口座", at=NOW, path=self.path)
        (e,) = self.lines()
        self.assertEqual((e["action"], e["trigger"], e["result"], e["run_id"]), ("other", "other", "other", ""))
        self.assertNotIn("123456", self.path.read_text(encoding="utf-8"))

    def test_name_in_key_is_hashed(self):
        ll.record("架空 太郎の口座", "update_press", "stale", "pressed", at=NOW, path=self.path)
        (e,) = self.lines()
        self.assertTrue(e["key"].startswith("x_"))
        self.assertNotIn("架空", self.path.read_text(encoding="utf-8"))

    def test_record_never_raises(self):
        # 書き込み先がディレクトリ（書けない）でも例外を出さず False を返す
        self.assertFalse(ll.record("bank_a", "update_press", "stale", "updated", path=Path(self.tmp.name)))

    def test_account_key_matches_watch_id_or_hash(self):
        row = {"website": "架空銀行A", "account": "★架空銀行A 本店"}
        self.assertEqual(ll.account_key(row, CFG), "bank_a")
        self.assertEqual(ll.account_key("★架空銀行A 本店", CFG), "bank_a")
        self.assertEqual(ll.account_key({"website": "架空カードB", "account": "架空カードB ほか2件"}, CFG), "card_b")
        off = ll.account_key({"website": "架空ポイントP", "account": ""}, CFG)
        self.assertRegex(off, r"^x_[0-9a-f]{10}$")
        self.assertEqual(off, ll.account_key({"website": "架空ポイントP", "account": ""}, CFG))  # 同じ口座は同じ key
        # 連携不可の口座は名簿の id にしない
        self.assertTrue(ll.account_key({"website": "架空連携不可", "account": "架空連携不可 口座"}, CFG).startswith("x_"))
        self.assertNotIn("架空", off)

    def test_load_missing_unreadable_broken_and_window(self):
        self.assertEqual(ll.load(path=self.path), [])  # まだ記録が無い
        old = NOW - timedelta(days=40)
        ll.record("bank_a", "update_press", "stale", "updated", at=old, path=self.path)
        ll.record("bank_a", "update_press", "stale", "pressed", at=NOW - timedelta(days=1), path=self.path)
        with open(self.path, "a", encoding="utf-8") as f:
            f.write("{こわれた行\n[1,2]\n")
        got = ll.load(days=30, now=NOW, path=self.path)
        self.assertEqual([e["result"] for e in got], ["pressed"])
        self.assertEqual(len(ll.load(days=None, now=NOW, path=self.path)), 2)
        # 読めない（ディレクトリ）なら None。「記録なし」とは別
        self.assertIsNone(ll.load(path=Path(self.tmp.name)))

    def test_record_results_writes_to_env_path(self):
        import os
        os.environ[ll.ENV_PATH] = str(self.path)
        try:
            ll.record_results([
                {"name": "★架空銀行A 本店", "result": "updated"},
                {"name": "架空カードB ほか2件", "result": "needs_human", "question": "no_code"},
                {"name": "架空ポイントP", "ok": True, "clicked": "x"},
                {"name": "架空ポイントQ", "ok": False, "reason": "otp_required"},
                {"name": "架空ポイントR", "ok": True, "otp": "submitted"},
            ], CFG, trigger="stale", run_id="r1", triggers={"架空カードB ほか2件": "question"})
        finally:
            os.environ.pop(ll.ENV_PATH, None)
        got = self.lines()
        self.assertEqual([(e["key"], e["action"], e["trigger"], e["result"]) for e in got[:3]], [
            ("bank_a", "update_press", "stale", "updated"),
            ("card_b", "update_press", "question", "needs_human"),
            ("card_b", "question_code", "question", "no_code"),
        ])
        self.assertEqual([e["result"] for e in got[3:]], ["pressed", "otp_required", "submitted"])
        text = self.path.read_text(encoding="utf-8")
        self.assertNotIn("架空", text)
        self.assertTrue(ll.is_success(got[0]))
        self.assertFalse(ll.is_success(got[1]))
        self.assertTrue(ll.is_success(got[5]))  # submitted


if __name__ == "__main__":
    unittest.main()
