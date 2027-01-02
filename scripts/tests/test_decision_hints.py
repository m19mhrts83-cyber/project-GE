"""判断ログ → ボタン選択肢のヒント（jarvis_decision_hints）のテスト（ネットワークなし）。"""
from __future__ import annotations

import argparse
import sys
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import jarvis_decision_hints as h  # noqa: E402

JST = timezone(timedelta(hours=9))
NOW = datetime(2026, 12, 8, 12, 0, tzinfo=JST)


def item_row(rid, at, question, options, answer, rec=None, scope=None, kind="button", target="1", **pl):
    opts = "\n".join(f"   - {o}{' (recommended)' if o == rec else ''}" for o in options)
    payload = {"kind": kind, **pl}
    if scope:
        payload["scope"] = scope
    return {"id": rid, "decided_at": at, "surface": "orca_item", "action": "answer", "employee": "800俯瞰UI_ポン隊長",
            "subject": "ダッシュボードのホームを直す", "ai_proposal": f"説明です。\n\n1. {question}\n{opts}",
            "final_text": answer, "note": answer if kind == "free_text" else None, "target_type": "item", "target_id": target, "payload": payload}


def chat_row(rid, at, subject, final, scope=None, note=None, **pl):
    payload = dict(pl)
    if scope:
        payload["scope"] = scope
    return {"id": rid, "decided_at": at, "surface": "orca_chat", "action": "decide", "employee": "001DX",
            "subject": subject, "ai_proposal": None, "final_text": final, "note": note, "target_type": "item", "target_id": "-",
            "payload": payload}


Q = "締切の線は何日前からにしますか？"
OPTS = ["3日前から", "5日前から", "7日前から"]


class ParseTest(unittest.TestCase):
    def test_parse_questions_and_recommended(self):
        qs = h.parse_questions("前置き\n\n1. 締切は？\n   - A (recommended)\n   - B\n\n2. 色は？\n   - 赤\n   - 青")
        self.assertEqual([q["question"] for q in qs], ["締切は？", "色は？"])
        self.assertEqual(qs[0]["options"], ["A", "B"])
        self.assertEqual(qs[0]["recommended"], "A")

    def test_norm_label_strips_both_marks(self):
        self.assertEqual(h.norm_label("理由付きの時だけ0（おすすめ） (recommended)"), "理由付きの時だけ0")

    def test_multi_answer_units(self):
        row = item_row(1, "2026-12-08T03:00:00.12+00:00", Q, OPTS, f"{Q} → 3日前から")
        row["ai_proposal"] += "\n\n2. 色は？\n   - 赤\n   - 青"
        row["final_text"] = f"{Q} → 3日前から\n色は？ → 緑がいい"
        us = h.units_of(row)
        self.assertEqual([(u.answer, u.kind) for u in us], [("3日前から", "button"), ("緑がいい", "free_text")])

    def test_parse_time_short_fraction(self):
        self.assertIsNotNone(h.parse_time("2026-12-08T12:39:09.742+00:00"))
        self.assertIsNotNone(h.parse_time("2026-12-08T12:39:09+00:00"))


class HintTest(unittest.TestCase):
    def rows(self):
        return [
            item_row(1, "2026-12-01T03:00:00+00:00", Q, OPTS, "3日前から", rec="5日前から", target="11"),
            item_row(2, "2026-12-05T03:00:00+00:00", Q, OPTS, "3日前から", target="12"),
            item_row(3, "2026-12-06T03:00:00+00:00", Q, OPTS, "前日だけでいい", kind="free_text", target="13"),
            chat_row(4, "2026-12-02T03:00:00+00:00", "締切の線は何日前からか", "締切は3日前からで固定", scope="standing",
                     note="朝に見るから"),
            chat_row(5, "2026-12-07T03:00:00+00:00", "締切の線は何日前から", "やっぱり別", scope="standing", revoked=True),
            chat_row(6, "2026-12-07T03:00:00+00:00", "まったく別の話題の物件", "買う"),
        ]

    def test_hints(self):
        units = h.find_similar(self.rows(), "締切の線を何日前からにするか", [], now=NOW)
        ids = [u.row_id for u in units]
        self.assertNotIn(5, ids)          # 取消は除く
        self.assertNotIn(6, ids)          # 似ていない
        self.assertEqual(units[0].row_id, 4)  # standing が先
        hints = h.build_hints(units, options=["5日前から", "3日前から", "7日前から"])
        self.assertEqual(hints["standing"]["answer"], "締切は3日前からで固定")
        self.assertEqual(hints["recommended"]["label"], "3日前から")
        self.assertEqual(hints["add_options"], ["前日だけでいい"])
        self.assertEqual(set(hints["demote_options"]), {"5日前から", "7日前から"})
        self.assertEqual(hints["ordered_options"][0], "3日前から")
        self.assertIn("前日だけでいい", hints["ordered_options"])
        self.assertTrue(hints["comment"].startswith("前回の判断: 12/2"))
        self.assertIn("理由（本人）:『朝に見るから』", hints["comment"])

    def test_options_capped_at_four(self):
        units = h.find_similar(self.rows(), "締切の線を何日前からにするか", [], now=NOW)
        hints = h.build_hints(units, options=["7日前から", "5日前から", "3日前から", "1日前から", "当日"])
        self.assertEqual(len(hints["ordered_options"]), 4)
        self.assertEqual(hints["ordered_options"][0], "3日前から")
        self.assertEqual(hints["recommended_label"], "3日前から")
        self.assertTrue(set(hints["dropped_options"]) <= {"5日前から", "7日前から"})

    def test_suggest_without_options(self):
        units = h.find_similar(self.rows(), "締切の線を何日前からにするか", [], now=NOW)
        hints = h.build_hints(units)
        self.assertEqual(hints["ordered_options"], ["3日前から", "前日だけでいい"])
        self.assertLessEqual(len(hints["ordered_options"]), 4)

    def hints_of(self, rows, **kw):
        return h.build_hints(h.find_similar(rows, Q, [], now=NOW), **kw)

    def test_older_standing_answer_is_not_followed_without_asking(self):
        old = item_row(1, "2026-12-01T00:00:00+00:00", Q, OPTS, "3日前から", scope="standing")
        later = item_row(2, "2026-12-02T00:00:00+00:00", "色は？", ["赤", "青"], "青")
        hints = self.hints_of([later, old])
        self.assertIsNone(hints["standing"])
        self.assertEqual(hints["confirm_first"]["row_id"], 1)
        self.assertIn("今も有効か確かめる", hints["advice"][0])
        self.assertFalse(any("事後報告" in a for a in hints["advice"]))
        self.assertIn("同じ件で後から別の答えあり", hints["comment"])
        # 後の行が無い・操作の答えだけ・同じ問いなら、今までどおり
        merge = item_row(3, "2026-12-02T00:00:00+00:00", "入れますか", ["マージしてよい"], "マージしてよい")
        same = item_row(4, "2026-12-02T00:00:00+00:00", Q, OPTS, "3日前から", scope="standing")
        for rows in ([old], [merge, old], [same, old]):
            hints = self.hints_of(rows)
            self.assertIsNotNone(hints["standing"])
            self.assertIsNone(hints["confirm_first"])
        # 同じ日・同じ答えのチャットの「次回も」がそのまま使えるなら、進めてよい
        chat = chat_row(5, "2026-12-01T01:00:00+00:00", Q, "3日前から", scope="standing")
        self.assertIsNotNone(self.hints_of([later, chat, dict(old, payload={"kind": "button"})])["standing"])

    def test_older_answers_still_count_for_recommendation(self):
        rows = [item_row(1, "2026-12-01T00:00:00+00:00", Q, OPTS, "3日前から"), item_row(2, "2026-12-03T00:00:00+00:00", Q, OPTS, "3日前から", target="2")]
        later = item_row(3, "2026-12-04T00:00:00+00:00", "色は？", ["赤", "青"], "青")
        before, after = (self.hints_of(r, options=["5日前から", "3日前から", "7日前から"]) for r in (rows, rows + [later]))
        for k in ("recommended", "ordered_options", "demote_options", "add_options", "recommended_label"):
            self.assertEqual(before[k], after[k], k)
        self.assertEqual(after["recommended"]["times"], 2)
        self.assertEqual(before["option_notes"], {})
        self.assertEqual(after["option_notes"], {"3日前から": "同じ件で後から別の答えあり"})
        self.assertIn("3日前から（おすすめ・同じ件で後から別の答えあり）", h.render_text(h.find_similar(rows + [later], Q, [], now=NOW), after, 3))
        # おすすめの元が、後の答えの無い別のアイテムだけなら添えない
        other = [dict(r, target_id=str(20 + n)) for n, r in enumerate(rows)]
        self.assertEqual(self.hints_of(other + [later])["option_notes"], {})

    def test_old_mission_version_does_not_come_back_after_revoke(self):
        m = lambda rid, at, text, subject="ミッション901 結論：締切の線は何日前からにするか", **o: {
            **chat_row(rid, at, subject, text, scope="standing"), "target_type": "mission", "target_id": "1700000001.000001:11:p1", **o}
        v1, v2 = m(1, "2026-12-01T00:00:00+00:00", "3日前から"), m(2, "2026-12-02T00:00:00+00:00", "5日前から")
        self.assertEqual(self.hints_of([v2, v1])["standing"]["row_id"], 2)
        self.assertEqual([u.row_id for u in h.find_similar([v2, v1], Q, [], now=NOW)], [2])
        undo = m(3, "2026-12-03T00:00:00+00:00", "やめる", action="revoke", payload={"revokes": 2})
        renamed = dict(v2, subject="ミッション901 結論：締切の線は何日前からか（言い直し）")  # 題が変わっても同じ論点
        for rows in ([undo, v2, v1], [dict(undo, subject=renamed["subject"]), renamed, v1]):
            self.assertEqual(h.find_similar(rows, Q, [], now=NOW), [])
            self.assertIsNone(self.hints_of(rows)["standing"])
        # 同じ時刻の直しの行は ID が後の方。使い始める日の前は候補に出さない
        fix = dict(m(4, v1["decided_at"], "3日前から"), payload={"scope": "standing", "prev_id": 1, "valid_from": "2026-12-20T00:00:00+09:00"})
        self.assertEqual(h.find_similar([fix, v1], Q, [], now=NOW), [])
        self.assertEqual([u.row_id for u in h.find_similar([fix, v1], Q, [], now=datetime(2026, 12, 21, tzinfo=JST))], [4])
        # 候補に出さない入口の行でも、前の版は置き換わる
        voice = dict(v2, surface="commute_voice", judge_only=True)
        self.assertEqual(h.find_similar([voice, v1], Q, [], now=NOW), [])

    def test_changed_answer_to_the_same_question_replaces_the_old_one(self):
        old = item_row(1, "2026-12-01T00:00:00+00:00", Q, OPTS, "3日前から", rec="3日前から", scope="standing")
        new = item_row(2, "2026-12-02T00:00:00+00:00", Q, OPTS, "5日前から", rec="5日前から", scope="standing")
        self.assertEqual([u.row_id for u in h.find_similar([new, old], Q, [], now=NOW)], [2])
        hints = self.hints_of([new, old])
        self.assertEqual(hints["standing"]["answer"], "5日前から")
        self.assertNotIn("3日前から", hints["ordered_options"] or [])
        undo = dict(new, id=3, decided_at="2026-12-03T00:00:00+00:00", action="revoke", final_text="やめる", payload={"revokes": 2})
        self.assertEqual(h.find_similar([undo, new, old], Q, [], now=NOW), [])
        # 後の行が ID で指した前の答えも外す。「もう一回出して」は前の答えを消さない
        fix = item_row(4, "2026-12-04T00:00:00+00:00", "締切の線は結局いつからにしますか？", OPTS, "7日前から", prev_id=1)
        self.assertNotIn(1, [u.row_id for u in h.find_similar([fix, old], Q, [], now=NOW)])
        again = item_row(5, "2026-12-04T00:00:00+00:00", Q, OPTS, "もう一回出して", kind="free_text")
        self.assertIn(1, [u.row_id for u in h.find_similar([again, old], Q, [], now=NOW)])

    def test_no_reason_invented(self):
        units = h.find_similar(self.rows()[:2], "締切の線を何日前からにするか", [], now=NOW)
        self.assertNotIn("理由", h.build_hints(units)["comment"])

    def test_expired_is_dead(self):
        r = chat_row(9, "2026-12-01T00:00:00+00:00", "x", "y", scope="standing", expires_at="2026-12-05")
        self.assertTrue(h.is_dead(r, NOW))
        r["payload"]["expires_at"] = "2027-01-01"
        self.assertFalse(h.is_dead(r, NOW))

    def test_proposal_scope_is_not_standing(self):
        r = chat_row(9, "2026-12-01T00:00:00+00:00", "x", "y", scope="standing", scope_raw="提案")
        self.assertIsNone(h._scope(r))


class RunTest(unittest.TestCase):
    def args(self, **kw):
        base = dict(subject="締切の線を何日前からにするか", keywords=None, employee=None, options=None,
                    limit=5, days=180, min_score=0.34, all_surfaces=False)
        base.update(kw)
        return argparse.Namespace(**base)

    def test_read_error_is_not_zero(self):
        def boom(days, all_surfaces):
            raise RuntimeError("接続できない")
        res, code = h.run(self.args(), fetch=boom)
        self.assertEqual((res["status"], code), ("read_error", 2))
        self.assertIn("読めなかった", res["text"])

    def test_no_match(self):
        res, code = h.run(self.args(), fetch=lambda d, a: [chat_row(1, "2026-12-01T00:00:00+00:00", "物件", "買う")])
        self.assertEqual((res["status"], code), ("no_match", 0))
        self.assertIn("0件", res["text"])


if __name__ == "__main__":
    unittest.main()
