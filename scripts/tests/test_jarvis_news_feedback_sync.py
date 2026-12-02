#!/usr/bin/env python3
"""jarvis_news_feedback_sync.py のテスト（ネットワーク不要）。"""
from __future__ import annotations

import sys
import unittest
from datetime import datetime
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "scripts"))

import jarvis_news_feedback_sync as nf  # noqa: E402

BANTO = {"user": nf.BANTO_USER_ID, "bot_id": nf.BANTO_BOT_ID}

PARENT_3 = dict(BANTO, ts="1796218351.657119", reply_count=2, text=(
    "【ニュース③】宇宙・防衛・AIデイリー（12月2日）｜画像：<https://x>\n"
    "① NVIDIA×SpaceX、軌道上AI基盤「Kyber Galaxy」発表\n"
    "② JAXA、イプシロンS初飛行は2027年2月1日\n"
    "詳しくはスレッドへ。各項目への評価は、各返信に :+1:＝興味あり／:-1:＝いまいち でお願いします"))
REPLIES_3 = [
    dict(BANTO, ts="1796218360.791149", text="【1】NVIDIA×SpaceX、軌道上AIデータセンター基盤「Kyber Galaxy」を発表\n\n本文"),
    dict(BANTO, ts="1796218373.446279", text="【2】JAXA、イプシロンS実証機の初飛行を2027年2月1日に決定\n\n本文",
         reactions=[{"name": "+1", "users": [nf.OWNER_USER_ID], "count": 1}]),
    {"user": nf.OWNER_USER_ID, "ts": "1796218400.000001", "text": "イプシロンはもっと追って"},
]
PARENT_4 = dict(BANTO, ts="1796219040.041959", text=(
    "防衛宇宙・製造管理職 外部環境ブリーフ（12月2日）\n"
    "1. 防衛費：関連支出を2031年度にGDP比3%へ\n"
    "2. 防衛装備品の輸出、2035年メドに年1兆円\n"))


class ParseTests(unittest.TestCase):
    def test_detect_feed(self):
        self.assertEqual(nf.detect_feed(PARENT_3["text"]), "space_defense_daily")
        self.assertEqual(nf.detect_feed(PARENT_4["text"]), "defense_mgr")
        self.assertEqual(nf.detect_feed("天気お知らせ"), nf.FEED_UNKNOWN)

    def test_item_head(self):
        self.assertEqual(nf.parse_item_head("【2】JAXA、イプシロン"), (2, "JAXA、イプシロン"))
        self.assertEqual(nf.parse_item_head("3. 中国、軌道上で"), (3, "中国、軌道上で"))
        self.assertEqual(nf.parse_item_head("④ イスラエル軍"), (4, "イスラエル軍"))
        self.assertEqual(nf.parse_item_head("## 1. 防衛費"), (1, "防衛費"))
        self.assertIsNone(nf.parse_item_head("2031年度にGDP比3%"))
        self.assertIsNone(nf.parse_item_head("詳しくはスレッドへ"))

    def test_parent_items(self):
        self.assertEqual(nf.parse_parent_items(PARENT_4["text"]),
                         {1: "防衛費：関連支出を2031年度にGDP比3%へ", 2: "防衛装備品の輸出、2035年メドに年1兆円"})

    def test_build_items_and_owner_votes(self):
        items = nf.build_items(PARENT_3, REPLIES_3)
        self.assertEqual([i["item_key"] for i in items], ["20261202-00", "20261202-01", "20261202-02"])
        self.assertEqual(items[2]["slack_ts"], "1796218373.446279")
        self.assertEqual(items[2]["payload"]["parent_ts"], PARENT_3["ts"])
        self.assertEqual(items[2]["payload"]["summary_head"], "JAXA、イプシロンS初飛行は2027年2月1日")
        self.assertIn("ロケット・打上げ", items[2]["topics"])
        self.assertIn("JAXA・日本の宇宙", items[2]["topics"])
        self.assertEqual(nf.owner_reactions(items[2]["_msg"]), [("plus1", "+1")])
        self.assertEqual(nf.owner_reactions(items[1]["_msg"]), [])
        self.assertEqual(len(nf.owner_comments(PARENT_3, REPLIES_3)), 1)

    def test_only_owner_counts(self):
        msg = {"reactions": [{"name": "+1", "users": [nf.BANTO_USER_ID]},
                             {"name": "-1::skin-tone-2", "users": [nf.OWNER_USER_ID]},
                             {"name": "eyes", "users": [nf.OWNER_USER_ID]}]}
        self.assertEqual(nf.owner_reactions(msg), [("minus1", "-1::skin-tone-2")])


class SlackParamTests(unittest.TestCase):
    def test_oldest_six_decimals(self):
        self.assertEqual(nf.slack_oldest(1796220424.8549602, 3), "1795961224.854960")


class SummaryTests(unittest.TestCase):
    def test_summary(self):
        posts = [
            {"id": 1, "feed_id": "space_defense_daily", "title": "イプシロンS", "topics": ["ロケット・打上げ"],
             "payload": {"role": "item"}, "posted_at": "2026-12-02T22:32:53+09:00"},
            {"id": 2, "feed_id": "defense_mgr", "title": "研究基盤", "topics": ["研究開発・大学"],
             "payload": {"role": "item"}, "posted_at": "2026-12-02T22:44:45+09:00"},
            {"id": 3, "feed_id": "defense_mgr", "title": "親", "topics": [],
             "payload": {"role": "parent"}, "posted_at": "2026-12-02T22:44:00+09:00"},
        ]
        events = [{"post_id": 1, "kind": "plus1"}, {"post_id": 2, "kind": "minus1"},
                  {"post_id": 3, "kind": "comment", "text": "読みやすくなった"}]
        md, st = nf.summarize(posts, events, now=datetime(2026, 12, 2, 23, 0, tzinfo=nf.JST), run_id="r1")
        self.assertEqual(st["items"], 2)
        self.assertEqual((st["plus1"], st["minus1"]), (1, 1))
        self.assertEqual(st["like_topics"], ["ロケット・打上げ"])
        self.assertEqual(st["dislike_topics"], ["研究開発・大学"])
        self.assertIn("ロケット・打上げ(👍1)", md)
        self.assertIn("読みやすくなった", md)

    def test_summary_empty(self):
        md, st = nf.summarize([], [], now=datetime(2026, 12, 2, tzinfo=nf.JST))
        self.assertEqual(st["rated"], 0)
        self.assertIn("まだ評価なし", md)


if __name__ == "__main__":
    unittest.main()
