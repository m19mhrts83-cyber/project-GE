"""Grok 調査メールの「聞く価値」読み取り（2026-12-09・アイテム373 A）。

10/28 ごろから Grok の書式が「## 総合 / - 聞く価値: 聞く」から
「■結論 / 聞く（…）」「■総合 / - 判定：保留（…）」に変わり、listen_value が空のまま取り込まれて
114 の振分で全部 C（判定材料不足）になっていた。Bカードが出ない原因。
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from jarvis_kurashift_property_mail_match import (  # noqa: E402
    normalize_listen_keyword,
    parse_grok_report,
)

OLD = """## 物件
- 所在: テスト市
## 総合
- 聞く価値: 聞く
- 理由1行: 土地値が価格を上回る
"""

NEW_CONCLUSION = """■物件概要（テスト）
- 価格：500万
■結論
聞く（📌 今日一番のおすすめ）
- ハザード：色なし
- 保留の理由：なし
■問合せ
- 状態：問合せする
"""

NEW_SOUGOU = """■総合
- 角地で駅徒歩圏
- 判定：保留（番地が分かれば再判定）
■問合せ
- 状態：問合せしない（判定「保留」→ investigate_only）
"""

NEW_MIOKURI = """■結論
見送り（問合せはしない）
- 見送りの理由：土地値が価格に届かない
"""

NO_VERDICT = """■結論
- 路線価 R08：テスト
■問合せ
- 判定：聞く
"""


class GrokListenParseTest(unittest.TestCase):
    def test_old_format_unchanged(self) -> None:
        g = parse_grok_report(OLD)
        self.assertEqual(g["listen_value"], "聞く")
        self.assertNotIn("listen_note", g)

    def test_new_conclusion_first_line(self) -> None:
        g = parse_grok_report(NEW_CONCLUSION)
        self.assertEqual(g["listen_value"], "聞く")
        self.assertTrue(g["listen_note"].startswith("聞く（"))

    def test_new_sougou_hantei_label(self) -> None:
        self.assertEqual(parse_grok_report(NEW_SOUGOU)["listen_value"], "保留")

    def test_new_miokuri(self) -> None:
        self.assertEqual(parse_grok_report(NEW_MIOKURI)["listen_value"], "見送り")

    def test_verdict_only_read_inside_conclusion(self) -> None:
        # ■問合せ の「判定：聞く」は拾わない・結論の箇条書き本文からも拾わない
        self.assertEqual(parse_grok_report(NO_VERDICT)["listen_value"], "")

    def test_normalize(self) -> None:
        self.assertEqual(normalize_listen_keyword("保留相当（路線価）"), "保留")
        self.assertEqual(normalize_listen_keyword("見送り候補"), "見送り候補")
        self.assertEqual(normalize_listen_keyword("**聞く**（2番手）"), "聞く")
        self.assertEqual(normalize_listen_keyword("算定せず"), "")


if __name__ == "__main__":
    unittest.main()
