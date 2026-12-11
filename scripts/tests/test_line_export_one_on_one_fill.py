"""1対1 のトーク履歴で欠けを補う（架空の値のみ。OneDrive には触らない）。"""
import sys
import unittest
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "215_kamiooya" / "C1_cursor" / "1b_Cursorマニュアル"))
import line_export_to_yoritoori as y  # noqa: E402
from line_export_placeholder_repair import ExportMessage, repair_placeholders_in_content  # noqa: E402

PH = "[本文なし · E2EE 未復号]"
MD = (
    "## やり取り（時系列）\n\n"
    f"### 2026/04/03｜架空社｜架空さんから返信（LINE 1:1・CHRLINE sync）｜{PH}\n\n"
    f"<details>\n<summary>本文</summary>\n\n{PH}\n\n</details>\n\n"
    f"### 2026/04/03｜架空社｜架空G（LINEグループ・CHRLINE sync）｜{PH}\n\n"
    f"<details>\n<summary>本文</summary>\n\n{PH}\n\n</details>\n"
)


def msg(day, text, hour=9):
    return ExportMessage(when=datetime(2026, day[0], day[1], hour, 0), username="架空太郎", text=text)


class RepairKindTests(unittest.TestCase):
    def test_one_on_one_export_fills_only_one_on_one_gap(self):
        out, r = repair_placeholders_in_content(MD, [msg((4, 3), "一対一の本文")], chat_kind="1on1")
        self.assertEqual((r.placeholders_total, r.replaced), (1, 1))
        self.assertIn("一対一の本文", out)
        self.assertIn("LINEグループ・CHRLINE sync）｜" + PH, out)  # グループの欠けはそのまま

    def test_group_export_does_not_touch_one_on_one_gap(self):
        out, r = repair_placeholders_in_content(MD, [msg((4, 3), "グループの本文")], chat_kind="group")
        self.assertEqual(r.placeholders_total, 1)
        self.assertIn("LINE 1:1・CHRLINE sync）｜" + PH, out)

    def test_no_kind_keeps_old_behavior(self):
        _, r = repair_placeholders_in_content(MD, [msg((4, 3), "a")])
        self.assertEqual(r.placeholders_total, 2)


class AppendFilterTests(unittest.TestCase):
    def test_since_drops_old_history(self):
        got = y.filter_since([msg((4, 1), "古い"), msg((11, 27), "新しい")], "2026-11-20")
        self.assertEqual([m.text for m in got], ["新しい"])
        self.assertEqual(len(y.filter_since([msg((4, 1), "a")], "")), 1)
        self.assertEqual(len(y.filter_since([msg((4, 1), "a")], "壊れた日付")), 1)

    def test_chrline_text_line_counts_as_already_there_only_when_asked(self):
        md = "<details>\n<summary>本文</summary>\n\nCHRLINEで読めた本文\n\n</details>\n"
        m = [msg((11, 27), "CHRLINEで読めた本文"), msg((11, 27), "打ち切りで無い本文")]
        self.assertEqual([x.text for x in y.filter_new_messages(md, m, match_chrline_text=True)], ["打ち切りで無い本文"])
        self.assertEqual(len(y.filter_new_messages(md, m)), 2)


if __name__ == "__main__":
    unittest.main()
