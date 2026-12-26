"""問いが2つあるアイテムに1つだけ答えた時の取り込み（外部送信なし・orca にも Supabase にも触れない）。"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import jarvis_decision_hints as hints  # noqa: E402
import jarvis_orca_item_decisions_sync as sync  # noqa: E402

Q1 = "直しをマージしてよいですか?"
Q2 = "改善案を承認しますか?"
ITEM = {"number": 1, "title": "週次レビュー", "owner": {"name": "bot"}, "status": "done"}
ASKED = {
    "id": "e1", "kind": "commented", "actor": {"kind": "bot"}, "at": 1000,
    "data": {
        "text": f"1. {Q1}\n   - マージする\n\n2. {Q2}\n   - 承認",
        "ask": {"questions": [
            {"prompt": Q1, "options": [{"label": "マージする"}, {"label": "内容を見てから"}]},
            {"prompt": Q2, "options": [{"label": "承認"}, {"label": "見送り"}]},
        ]},
    },
}


def row_for(text: str, skipped: list[str]) -> dict:
    ans = {"id": "e2", "kind": "commented", "actor": {"kind": "owner"}, "at": 2000,
           "data": {"text": text, "answers": "e1", "skipped": skipped}}
    [row] = sync.owner_answer_rows(ITEM, [ASKED, ans], 0)
    return row


class PartialAnswerTests(unittest.TestCase):
    def test_answered_one_of_two(self) -> None:
        row = row_for(f"{Q1} → マージする", [Q2])
        self.assertEqual(row["action"], "answer")
        self.assertNotEqual(row["payload"]["outcome"], "ng")
        self.assertEqual(row["final_text"], f"{Q1} → マージする")
        self.assertEqual(row["payload"]["unanswered"], [Q2])
        self.assertNotIn("skipped", row["payload"])
        self.assertEqual(row["payload"]["kind"], "button")
        # 次の問いの参考には、答えた1問だけが出る
        units = hints.units_of({**row, "id": 1})
        self.assertEqual([(u.question, u.answer) for u in units], [(Q1, "マージする")])

    def test_partial_answer_in_own_words_is_free_text(self) -> None:
        row = row_for(f"{Q1} → 明日の朝に見てから決めます", [Q2])
        self.assertEqual(row["action"], "answer")
        self.assertEqual(row["payload"]["kind"], "free_text")
        self.assertEqual(row["note"], row["final_text"])

    def test_nothing_answered_stays_skip(self) -> None:
        row = row_for("見送り", [Q1, Q2])
        self.assertEqual(row["action"], "skip")
        self.assertEqual(row["payload"]["outcome"], "ng")
        self.assertEqual(row["payload"]["skipped"], [Q1, Q2])

    def test_desk_row_stays_open_while_a_question_is_left(self) -> None:
        calls: list = []

        def closer(*args, **kwargs):
            calls.append(args)
            return "closed", "ok"

        rows = [row_for(f"{Q1} → マージする", [Q2])]
        self.assertEqual(sync.close_answered_desk_rows(rows, {}, closer), [])
        self.assertEqual(calls, [])


if __name__ == "__main__":
    unittest.main()
