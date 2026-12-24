# -*- coding: utf-8 -*-
"""見出しの先頭が 🟢 の #consult 投稿を 🔴 にしない（2026-12-24 アイテム589）。

313「🟢 Todoist の片付けを反映しました」は判定行を持たず、投稿部品が #consult の既定で
「判定: 🔴 要対応」を足していた。/kpi/red に「313 Todoist の片付け」の赤が出ていた。
"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import jarvis_red_streaks as R  # noqa: E402
import jarvis_slack_webhook_post as W  # noqa: E402

OK_313 = "🟢 *Todoist の片付けを反映しました*\n完了 1／削除 0／日を変更 0"


class WebhookLeadIconTest(unittest.TestCase):
    def test_green_head_on_consult_stays_green(self):
        out = W.ensure_signal(OK_313, "consult")
        self.assertEqual(out.splitlines()[1], "判定: 🟢 回っています")

    def test_yellow_head_on_consult(self):
        self.assertEqual(W.guess_signal("🟡 *Todoist の片付けを反映しました*\n失敗 1", "consult"), "yellow")

    def test_no_icon_on_consult_still_red(self):
        self.assertEqual(W.guess_signal("【配車案】5件\n1.", "consult"), "red")

    def test_shortcode_head(self):
        self.assertEqual(W.lead_color(":large_green_circle: *x*"), "green")


class RedStreaksLeadIconTest(unittest.TestCase):
    def test_old_post_with_auto_red_reads_green(self):
        # 12/24 までに Slack に残った形（Slack は印を :shortcode: で返す）
        old = ":large_green_circle: *Todoist の片付けを反映しました*\n判定: :red_circle: 要対応\n完了 1／削除 0／日を変更 0"
        obs = R.parse_message(old)
        self.assertEqual(len(obs), 1)
        self.assertEqual(obs[0].key, "313 Todoist の片付け")
        self.assertEqual(obs[0].color, "green")
        self.assertEqual(obs[0].line, "完了 1／削除 0／日を変更 0")

    def test_explicit_red_reason_kept(self):
        # 判定に理由が書いてある赤は、書いた側の判定なので見出しの印より優先
        txt = "🟢 *x の報告*\n判定: 🔴 要対応 — 3件止まっています\n本文"
        self.assertEqual(R.parse_message(txt)[0].color, "red")

    def test_no_lead_icon_keeps_auto_red(self):
        txt = "【ops】516 業者開拓フォロー｜S2地場紹介\n判定: :red_circle: 要対応\n送信が止まっています"
        self.assertEqual(R.parse_message(txt)[0].color, "red")


if __name__ == "__main__":
    unittest.main()
