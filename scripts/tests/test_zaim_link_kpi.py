#!/usr/bin/env python3
"""Zaim 連携 KPI（アイテム366）: 画面の全口座を分母にした数え方。架空の値だけ。ネットワーク不要。"""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "scripts"))

import jarvis_zaim_link_kpi as kpi  # noqa: E402

NOW = datetime(2026, 12, 8, 12, 0, 0, tzinfo=kpi.JST)

CFG = {
    "default_stale_days": 12,
    "accounts": [
        {"id": "a", "label": "架空銀行A", "match": "★架空銀行A"},
        {"id": "b", "label": "架空カードB", "match": "CARD B", "online_match": ["架空カードB"]},
        {"id": "c", "label": "架空銀行C", "match": "★架空銀行C"},
        {"id": "h", "label": "架空銀行H（束の中）", "match": "★架空銀行H"},
        {"id": "x", "label": "連携しない口座", "match": "架空連携不可", "unlinkable": True},
    ],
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
        acc("架空銀行C", "★架空銀行C 支店", "2026-11-18T09:00:00+0900", group="更新再開の操作待ち",
            notice="ログインの有効期限が切れました。"),
        acc("架空ポイントP", "", "2026-11-26T10:00:00+0900", group="更新再開の操作待ち", link_broken=True,
            notice="ログイン情報に誤りがありました。連携設定からログイン情報を修正してください。"),
        acc("架空電子マネー", "架空電子マネー", "2026-09-01T10:00:00+0900", group="自分で更新", auto_unsupported=True),
        acc("架空銀行E", "架空銀行E(廃止)", "2020-01-01T10:00:00+0900", group="更新再開の操作待ち"),
        acc("架空証券", "", "2026-12-07T10:00:00+0900"),
        acc("架空連携不可", "架空連携不可 口座", "2026-01-01T10:00:00+0900"),
        acc("架空古い財布", "架空古い財布", "2026-11-01T10:00:00+0900"),
    ],
}

BANK = {
    "updated_at": "2026-12-08T12:00:00+0900",
    "ok": [{"id": "a", "label": "架空銀行A"}, {"id": "b", "label": "架空カードB"},
           {"id": "h", "label": "架空銀行H（束の中）", "zaim_update_age_days": 1.0}],
    "stale": [{"id": "c", "label": "架空銀行C", "zaim_update_age_days": 20.0, "zaim_group": "更新再開の操作待ち",
               "zaim_notice": "ログインの有効期限が切れました。"}],
    "missing": [],
    "unlinkable": [{"id": "x", "label": "連携しない口座"}],
}


class ZaimLinkKpiTest(unittest.TestCase):
    def setUp(self):
        self.rep = kpi.build(BANK, SNAP, CFG, NOW)
        self.by = {r["name"]: r for r in self.rep["accounts"]}

    def test_denominator_is_whole_screen(self):
        k = self.rep["kpi"]
        # 画面9＋束の中1 − 既知の連携不可1 = 9
        self.assertEqual(k["linkable"], 9)
        self.assertEqual(k["excluded"], 1)
        # 正常: A・B・H・証券
        self.assertEqual(k["ok"], 4)
        self.assertAlmostEqual(k["ok_ratio"], 44.4)
        # 止まり: C（名簿）・P（名簿外・エラー）・古い財布（名簿外・37日更新なし）
        self.assertEqual(k["stopped"], 3)
        self.assertEqual((k["manual_only"], k["long_dead"], k["needs_decision"]), (1, 1, 2))
        self.assertEqual(k["off_list"], 5)
        self.assertEqual(k["off_list_stopped"], 2)

    def test_watch_status_comes_from_bank_sync(self):
        c = self.by["★架空銀行C 支店"]
        self.assertEqual((c["status"], c["on_list"], c["age_days"], c["cause"]), ("stopped", True, 20.0, "再認証"))
        self.assertTrue(self.by["架空銀行H（束の中）"]["not_on_screen"])

    def test_top_stopped_longest_first(self):
        days = [x["days"] for x in self.rep["top_stopped"]]
        self.assertEqual(days, sorted(days, reverse=True))
        self.assertEqual(self.rep["top_stopped"][0]["name"], "架空古い財布")

    def test_decisions(self):
        rep = kpi.build(BANK, SNAP, CFG, NOW, {"架空銀行E": "unlink", "架空電子マネー": "manual", "架空証券": "watch"})
        k = rep["kpi"]
        by = {r["name"]: r for r in rep["accounts"]}
        self.assertEqual(by["架空銀行E(廃止)"]["status"], "excluded")
        self.assertEqual(by["架空電子マネー"]["status"], "manual_kept")
        self.assertTrue(by["架空証券"]["on_list"])
        self.assertEqual((k["linkable"], k["ok"], k["needs_decision"], k["excluded"]), (8, 5, 0, 2))

    def test_owner_actions(self):
        names = {x["name"] for x in self.rep["owner_actions"]}
        self.assertIn("架空ポイントP", names)
        self.assertIn("架空電子マネー", names)
        self.assertIn("架空銀行E(廃止)", names)
        self.assertNotIn("★架空銀行C 支店", names)  # 再認証はボットで試せる

    def test_metric_row_has_counts_only(self):
        row = kpi.metric_row(self.rep)
        self.assertEqual(row["metric"], "kpi_zaim_link_ok_ratio")
        self.assertEqual(row["recorded_at"], "2026-12-08")
        self.assertNotIn("架空", json.dumps(row, ensure_ascii=False))

    def test_off_list_summary_has_no_names(self):
        s = kpi.off_list_summary(self.rep)
        self.assertEqual(s["off_list"], 5)
        self.assertNotIn("架空", json.dumps(s, ensure_ascii=False))

    def test_no_snapshot_falls_back_to_watch(self):
        rep = kpi.build(BANK, {}, CFG, NOW)
        self.assertEqual(rep["kpi"]["screen_total"], 0)
        self.assertEqual(rep["kpi"]["linkable"], 4)  # 名簿の A・B・C・H

    def test_hidden_unreadable_by_default(self):
        k = self.rep["kpi"]
        self.assertEqual((k["hidden"], k["hidden_status"]), (0, "unreadable"))
        self.assertTrue(self.rep["hidden_reason"])

    def test_hidden_check_reason_and_partial(self):
        snap = {**SNAP, "accounts": [dict(a) for a in SNAP["accounts"]],
                "hidden_check": {"status": "unreadable", "reason": "架空の理由"}}
        rep = kpi.build(BANK, snap, CFG, NOW)
        self.assertEqual((rep["kpi"]["hidden_status"], rep["hidden_reason"]), ("unreadable", "架空の理由"))
        snap["hidden_check"] = {"status": "ok"}
        for a in snap["accounts"]:
            a["hidden"] = False
            a["hidden_partial"] = a["account"] == "架空カードB ほか2件"
        rep = kpi.build(BANK, snap, CFG, NOW)
        by = {r["name"]: r for r in rep["accounts"]}
        self.assertEqual(rep["kpi"]["hidden_status"], "ok")
        self.assertEqual(rep["kpi"]["hidden"], 0)
        self.assertTrue(by["架空カードB ほか2件"]["hidden_partial"])
        self.assertNotEqual(by["架空カードB ほか2件"]["status"], "excluded")

    def test_hidden_flag_excludes(self):
        snap = {**SNAP, "accounts": [dict(a) for a in SNAP["accounts"]]}
        for a in snap["accounts"]:
            a["hidden"] = a["account"] == "架空銀行E(廃止)"
        rep = kpi.build(BANK, snap, CFG, NOW)
        k = rep["kpi"]
        self.assertEqual((k["hidden"], k["hidden_status"], k["linkable"], k["long_dead"]), (1, "ok", 8, 0))
        self.assertIsNone(rep["hidden_reason"])
        by = {r["name"]: r for r in rep["accounts"]}
        self.assertEqual(by["架空銀行E(廃止)"]["excluded_why"], "非表示")

    def test_hidden_decision_excludes(self):
        rep = kpi.build(BANK, SNAP, CFG, NOW, {"架空電子マネー": "hidden"})
        self.assertEqual(rep["kpi"]["hidden"], 1)
        self.assertEqual(rep["kpi"]["hidden_status"], "unreadable")  # 写しから読めたわけではない

    def test_load_decisions(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "x.json"
            self.assertEqual(kpi.load_decisions(p), ({}, None))
            p.write_text('{"decisions": {"架空": "unlink", "変": "bad"}}', encoding="utf-8")
            self.assertEqual(kpi.load_decisions(p), ({"架空": "unlink"}, None))
            p.write_text("{", encoding="utf-8")
            got, err = kpi.load_decisions(p)
            self.assertEqual(got, {})
            self.assertIn("読めない", err)


if __name__ == "__main__":
    unittest.main()
