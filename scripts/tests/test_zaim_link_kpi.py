#!/usr/bin/env python3
"""Zaim 連携 KPI（アイテム366）: 名簿と連携設定ページの突き合わせ。架空の値だけ。ネットワーク不要。"""
from __future__ import annotations

import sys
import unittest
from datetime import datetime
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "scripts"))

import jarvis_zaim_link_kpi as kpi  # noqa: E402

NOW = datetime(2026, 12, 8, 12, 0, 0, tzinfo=kpi.JST)

CFG = {
    "accounts": [
        {"id": "a", "label": "架空銀行A", "match": "★架空銀行A"},
        {"id": "b", "label": "架空カードB", "match": "CARD B", "online_match": ["架空カードB"]},
        {"id": "c", "label": "架空銀行C", "match": "★架空銀行C"},
        {"id": "x", "label": "連携しない口座", "match": "X", "unlinkable": True},
    ]
}


def acc(website, account="", updated="2026-12-07T10:00:00+0900", **kw):
    row = {"website": website, "account": account, "last_updated": updated, "auto_unsupported": False,
           "notice": None, "group": "3日以内に更新予定", "periodic_only": False, "link_broken": False}
    row.update(kw)
    return row


SNAP = {
    "status": "ok",
    "fetched_at": "2026-12-08T09:00:00+0900",
    "accounts": [
        acc("架空銀行A", "★架空銀行A 本店"),
        acc("架空カードB", "架空カードB ほか2件"),
        acc("架空ポイントP", "", "2026-11-26T10:00:00+0900", group="更新再開の操作待ち", link_broken=True,
            notice="ログイン情報に誤りがありました。連携設定からログイン情報を修正してください。"),
        acc("架空銀行D", "架空銀行D 普通", "2026-09-01T10:00:00+0900", group="更新再開の操作待ち",
            notice="ログインの有効期限が切れました。連携設定よりログイン情報の修正をお願いします。"),
        acc("架空電子マネー", "架空電子マネー", "2026-09-01T10:00:00+0900", group="自分で更新", auto_unsupported=True),
        acc("架空銀行E", "架空銀行E(廃止)", "2020-01-01T10:00:00+0900", group="更新再開の操作待ち"),
        acc("架空証券", "", "2026-12-07T10:00:00+0900"),
    ],
}

BANK = {
    "updated_at": "2026-12-08T12:00:00+0900",
    "ok": [{"id": "a", "label": "架空銀行A"}, {"id": "b", "label": "架空カードB"}],
    "stale": [{"id": "c", "label": "架空銀行C", "zaim_update_age_days": 20.0, "zaim_group": "更新再開の操作待ち",
               "zaim_notice": "ログインの有効期限が切れました。"}],
    "missing": [],
    "unlinkable": [{"id": "x", "label": "連携しない口座"}],
    "online_check": {"status": "ok"},
}


class ZaimLinkKpiTest(unittest.TestCase):
    def setUp(self):
        self.rep = kpi.build(BANK, SNAP, CFG, NOW)

    def test_ratio_excludes_unlinkable(self):
        k = self.rep["kpi"]
        self.assertEqual((k["ok"], k["linkable"], k["unlinkable"]), (2, 3, 1))
        self.assertAlmostEqual(k["ok_ratio"], 66.7)
        self.assertEqual(k["stopped"], 1)
        self.assertEqual(k["max_stopped_days"], 20.0)

    def test_stopped_cause_and_fix(self):
        s = self.rep["stopped"][0]
        self.assertEqual(s["cause"], "再認証")
        self.assertFalse(s["owner"])

    def test_off_list_classes(self):
        by = {x["name"]: x for x in self.rep["off_list"]}
        self.assertNotIn("★架空銀行A 本店", by)  # 名簿が覆っている
        self.assertEqual(by["架空ポイントP"]["class"], "error")
        self.assertEqual(by["架空ポイントP"]["cause"], "パスワード変更")
        self.assertTrue(by["架空ポイントP"]["owner"])
        self.assertEqual(by["架空銀行D 普通"]["cause"], "再認証")
        self.assertEqual(by["架空電子マネー"]["class"], "manual_only")
        self.assertEqual(by["架空銀行E(廃止)"]["class"], "long_dead")
        self.assertEqual(by["架空銀行E(廃止)"]["cause"], "長期停止")
        self.assertEqual(by["架空証券"]["class"], "alive")
        self.assertNotIn("cause", by["架空証券"])
        # 止まり → 手動のみ → 動いている → 長期停止 の順
        self.assertEqual(self.rep["off_list"][0]["class"], "error")
        self.assertEqual(self.rep["off_list"][-1]["class"], "long_dead")

    def test_watch_not_on_screen(self):
        self.assertEqual([x["id"] for x in self.rep["not_on_screen"]], ["c"])

    def test_owner_actions_only_needing_owner(self):
        names = {x["name"] for x in self.rep["owner_actions"]}
        self.assertIn("架空ポイントP", names)
        self.assertIn("架空電子マネー", names)
        self.assertNotIn("架空銀行D 普通", names)  # 再認証はボットで試せる

    def test_metric_row_has_counts_only(self):
        row = kpi.metric_row(self.rep)
        self.assertEqual(row["metric"], "kpi_zaim_link_ok_ratio")
        self.assertEqual(row["recorded_at"], "2026-12-08")
        self.assertNotIn("架空", str(row["payload"]))

    def test_no_snapshot(self):
        rep = kpi.build(BANK, {}, CFG, NOW)
        self.assertEqual(rep["kpi"]["screen_total"], 0)
        self.assertEqual(rep["off_list"], [])
        self.assertEqual(rep["not_on_screen"], [])


if __name__ == "__main__":
    unittest.main()
