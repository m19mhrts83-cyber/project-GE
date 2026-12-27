#!/usr/bin/env python3
"""KPI「通勤ブリーフ」（jarvis_kpi_commute_brief.py・アイテム589）: 載せた・話した件数の数え方。架空の文だけ。ネットワーク不要。"""
from __future__ import annotations

import sys
import unittest
from datetime import datetime
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "scripts"))

import jarvis_kpi_commute_brief as cb  # noqa: E402

BOT = "UTESTJUGEMU"
T0 = datetime(2026, 12, 1, 6, 31, tzinfo=cb.JST).timestamp()
HEAD = f"<@{BOT}> ジュゲムへ：通勤ブリーフ（読み上げ用）\n"
BRIEF = HEAD + """
【メールの聞き方（この順で）】
1. 要約する。
2. 全文を読むか聞く。
【第1部 メール（まず2件）】
1. 青空工務店から見積もりの返事。12. 5 の数字は番号ではない。
2. みどり図書館の返却のお願い。
――ここまでで2件。続きは余裕があれば――
3. 港町クラブの会報。
【第2部 判断待ちのアイテム（まず2件）】
1. 書庫の並べ替え。進めてよいですか。
2. 花壇の水やり当番。どちらにしますか。
続きが要る時の残りは、机の修理（日付は不明）、椅子の修理の件です。
【第3部 ニュースのヘッドライン】
1. 架空のニュース。
2. もう1つの架空のニュース。
【着いたら見る（読み上げ対象外）】
メール: ①gha-0123456789ab
アイテム: 901（900を含む）・902（残り: 903・904）
"""


def msg(text, minutes, user=BOT):
    return {"ts": f"{T0 + minutes * 60:.6f}", "text": text, "user": user}


def day(replies, voice=(), brief=BRIEF):
    m = {**msg(brief, 0, "UCOLONEL"), "reply_count": len(replies)}
    return cb.build([m], lambda ts: replies, BOT, list(voice))[0]


class LoadedTest(unittest.TestCase):
    def test_counts_mail_and_decisions_only(self):
        b = cb.parse_brief(BRIEF)
        self.assertEqual(len(b["entries"]), 5)
        self.assertEqual(b["loaded"], 7)  # 続きの2件を足す。聞き方の手順とニュースは数えない
        self.assertEqual(b["items"], ["901", "902", "903", "904"])

    def test_early_format_without_headings(self):
        b = cb.parse_brief(HEAD + "おはようございます。\n1件目。青空の件です。\n質問です。\n\n2件目。みどりの件です。\n")
        self.assertEqual(b["loaded"], 2)

    def test_more_count_in_words(self):
        self.assertEqual(cb._more_count("次の4件です。"), 4)
        self.assertEqual(cb._more_count("ありません。"), 0)


class SpokenTest(unittest.TestCase):
    def test_no_summary_is_null_not_zero(self):
        self.assertEqual((day([])["spoken"], day([])["how"]), (None, "none"))
        ack = day([msg("受領しました。通話後にまとめます。青空工務店から始めます。", 1)])
        self.assertIsNone(ack["spoken"])

    def test_stated_number_wins(self):
        r = day([msg("音声ブリーフ結果。青空工務店・901・902。話した判断事項2件／載せた件数2件。", 60)])
        self.assertEqual((r["spoken"], r["loaded"], r["how"]), (2, 7, "stated"))

    def test_template_text_is_not_a_number(self):
        self.assertIsNone(cb.STATED.search("最後に「話した件数 N／載せた件数 N」を書く"))

    def test_matched_by_name_and_item_number_without_double_count(self):
        r = day([msg("確定まとめ。\n1. 青空工務店へ返事。\n2. 901：書庫は進める。\n3. 903は保留。\n4. 新しい話題。", 60)])
        self.assertEqual((r["spoken"], r["how"]), (3, "matched"))

    def test_not_discussed_line_is_skipped(self):
        r = day([msg("まとめ。\n902は今回の通話では未協議。\n901は了承。", 60)])
        self.assertEqual(r["spoken"], 1)

    def test_summary_without_any_match_stays_null(self):
        self.assertIsNone(day([msg("まとめ。別の話だけでした。", 60)])["spoken"])

    def test_other_user_and_next_day_are_ignored(self):
        self.assertIsNone(day([msg("まとめ。901は了承。", 60, "UOTHER"), msg("まとめ。901は了承。", 60 * 25)])["spoken"])

    def test_decision_log_adds_exact_ids(self):
        voice = [{"decided_at": "2026-11-30T22:30:00.68633+00:00", "target_id": "902"}]
        self.assertEqual(day([msg("まとめ。901は了承。", 60)], voice)["spoken"], 2)


class OutputTest(unittest.TestCase):
    def test_row_has_no_text(self):
        self.assertEqual(set(day([])), {"day", "loaded", "spoken", "how"})

    def test_reader_is_taken_from_brief(self):
        self.assertEqual(cb.jugemu_user([msg(BRIEF, 0, "UCOLONEL")]), BOT)


if __name__ == "__main__":
    unittest.main()
