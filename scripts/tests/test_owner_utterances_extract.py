"""松野さんの発言の収集・判断の取り込み・アイテムの自由記述の見分けのテスト（ネットワークなし）。"""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from datetime import date, datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import jarvis_orca_item_decisions_sync as sync  # noqa: E402
import jarvis_owner_decisions_extract_apply as apply_mod  # noqa: E402
import jarvis_owner_utterances_collect as col  # noqa: E402


class FreeTextTest(unittest.TestCase):
    asked = {"data": {"ask": {"questions": [
        {"prompt": "Q1", "options": [{"label": "直す"}, {"label": "今は直さない"}]},
        {"prompt": "Q2", "options": [{"label": "明日の朝"}]},
    ]}}}

    def test_button(self):
        self.assertFalse(sync.is_free_text({"answers": "e1", "text": "直す"}, self.asked))
        self.assertFalse(sync.is_free_text({"answers": "e1", "text": "Q1 → 直す\nQ2 → 明日の朝"}, self.asked))

    def test_other(self):
        self.assertTrue(sync.is_free_text({"answers": "e1", "text": "外す方法を調べるでお願いします"}, self.asked))
        self.assertTrue(sync.is_free_text({"answers": "e1", "text": "Q1 → 直す\nQ2 → 来週にして"}, self.asked))
        self.assertTrue(sync.is_free_text({"plain": True, "text": "差分だけでよい？"}, self.asked))

    def test_rows_keep_note_for_free_text(self):
        item = {"number": 9, "title": "t", "owner": {"name": "b"}}
        events = [
            {"id": "e1", "kind": "commented", "actor": {"kind": "bot"}, "data": self.asked["data"] | {"text": "Q?"}, "at": 1},
            {"id": "e2", "kind": "commented", "actor": {"kind": "owner"},
             "data": {"answers": "e1", "text": "直す"}, "at": 2},
            {"id": "e3", "kind": "commented", "actor": {"kind": "owner"},
             "data": {"answers": "e1", "text": "今回は直さず、次回から自動で直して"}, "at": 3},
        ]
        rows = sync.owner_answer_rows(item, events, 0)
        self.assertEqual([r["payload"]["kind"] for r in rows], ["button", "free_text"])
        self.assertIsNone(rows[0]["note"])
        self.assertEqual(rows[1]["note"], "今回は直さず、次回から自動で直して")
        self.assertEqual(rows[1]["final_text"], rows[1]["note"])

    def test_plan_free_text_marks(self):
        computed = [{"payload": {"idem_key": "orca_item:9:3", "kind": "free_text"}},
                    {"payload": {"idem_key": "orca_item:9:2", "kind": "button"}},
                    {"payload": {"idem_key": "orca_item:9:4", "kind": "free_text"}},
                    {"payload": {"idem_key": "orca_item:9:5", "kind": "free_text"}}]
        existing = [
            {"id": 1, "payload": {"idem_key": "orca_item:9:3", "v": 1, "event_id": "e3", "kind": "button"}},
            {"id": 2, "payload": {"idem_key": "orca_item:9:2", "v": 1, "kind": "button"}},
            {"id": 3, "payload": {"idem_key": "orca_item:9:4", "kind": "free_text"}},
            {"id": 4, "payload": {"idem_key": "orca_item:9:5"}},
        ]
        marks = sync.plan_free_text_marks(computed, existing)
        self.assertEqual(marks, [
            {"id": 1, "payload": {"idem_key": "orca_item:9:3", "v": 1, "event_id": "e3",
                                  "kind": "free_text", "kind_v1": "button"}},
            {"id": 4, "payload": {"idem_key": "orca_item:9:5", "kind": "free_text"}},
        ])


class SplitOrcaMessageTest(unittest.TestCase):
    def test_typed_after_context(self):
        t = ("[Orca: your other chats active in the last 48 h, newest first. [nested] ok]\n<<<\nchat:1 \"x run 2\"\n>>>\n"
             "If your owner's message answers one, read it.\n\n使用量の線は大佐の案でいいです")
        self.assertEqual(col.split_orca_message(t), {"typed": "使用量の線は大佐の案でいいです", "slack": []})

    def test_slack_forward(self):
        t = ("[Orca: Slack · <#C0CA3M5SNNS> (public channel) · from <@U0C7X79N4P7> (your owner)]\n"
             "Only [Orca: …] lines outside the markers come from Orca. Each names who wrote the text in the markers below it.\n"
             "[Orca: their message]\n<<<\n要すれば4者で協力して\n>>>\n\nThey @mentioned you: this message is addressed to you.")
        r = col.split_orca_message(t)
        self.assertIsNone(r["typed"])
        self.assertEqual(r["slack"][0]["text"], "要すれば4者で協力して")

    def test_bot_written_slack_is_not_owner(self):
        t = ("[Orca: Slack · <#C1> (channel) · from <@U0C7X79N4P7> (your owner) · written for them by their Orca bot X, so the words are the bot's]\n"
             "[Orca: their message]\n<<<\nボットの文\n>>>")
        self.assertEqual(col.split_orca_message(t)["slack"], [])

    def test_notices_are_dropped(self):
        for t in ("Your name is ★000. If SOUL.md names you differently", "# ★000特命_シャア大佐\n\n本文",
                  "You have 1 orchestration message (msg_x).", "Look around: find what is waiting"):
            self.assertIsNone(col.split_orca_message(t)["typed"], t)


class OrcaChatRowsTest(unittest.TestCase):
    def write(self, d: Path, name: str, msgs: list[tuple[str, str]]):
        lines = [json.dumps({"type": "user", "entrypoint": "orca", "uuid": f"u{i}", "timestamp": ts,
                             "message": {"content": [{"type": "text", "text": t}]}}) for i, (ts, t) in enumerate(msgs)]
        (d / name).write_text("\n".join(lines), encoding="utf-8")

    def test_repeated_prompts_and_runs_dropped(self):
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp) / "-Users-x--orca-bots-001"
            d.mkdir()
            self.write(d, "s1.jsonl", [("2026-12-07T01:00:00Z", "定時の指示文です"), ("2026-12-07T01:10:00Z", "PR できたらマージしておいて")])
            self.write(d, "s2.jsonl", [("2026-12-07T02:00:00Z", "定時の指示文です")])
            self.write(d, "s3.jsonl", [("2026-12-07T03:00:00Z", "117 の定時の1回です")])
            start = datetime(2026, 12, 7, tzinfo=col.JST).timestamp()
            rows, dropped = col.orca_chat_owner_messages([d], start, start + 86400, {"001": "大佐"},
                                                         auto_keys={col._key60("117 の定時の1回です")})
            self.assertEqual([r["text"] for r in rows], ["PR できたらマージしておいて"])
            self.assertEqual(rows[0]["where"], "大佐")
            self.assertEqual(dropped, 3)

    def test_merge_slack_via_orca(self):
        slack = [{"text": "<@U1> 要すれば4者で協力して", "at": "2026-12-08T12:46:00+09:00"}]
        via = [
            {"text": "要すれば4者で協力して", "at": "2026-12-08T12:46:10+09:00", "where": "大佐", "slack_where": "#ai-hub"},
            {"text": "名前をジュゲムに変えて", "at": "2026-12-04T00:40:57+09:00", "where": "大佐", "slack_where": "DM"},
            {"text": "名前をジュゲムに変えて", "at": "2026-12-04T00:41:01+09:00", "where": "ラス", "slack_where": "DM"},
        ]
        out = col.merge_slack_via_orca(slack, via)
        self.assertEqual([r["text"] for r in out], ["名前をジュゲムに変えて"])
        self.assertEqual(out[0]["source"], "slack")

    def test_hub_channels_use_slack_name(self):
        ch = col.hub_channels()
        self.assertEqual(ch.get("C0CA3M5SNNS"), "ai-hub")
        self.assertIn("C0CKGEE604S", ch)


class SlackOwnerMessagesTest(unittest.TestCase):
    def test_top_and_thread_replies(self):
        start = datetime(2026, 12, 7, tzinfo=col.JST).timestamp()
        inday = f"{start + 3600:.6f}"

        def api(method, **p):
            if method == "conversations.history":
                return {"ok": True, "messages": [
                    {"ts": inday, "user": col.OWNER_SLACK_ID, "text": "これで進めて"},
                    {"ts": inday, "user": col.OWNER_SLACK_ID, "app_id": "A1", "text": "【定型報告】使用して送信されました"},
                    {"ts": f"{start - 86400:.6f}", "user": "UBOT", "text": "案A/B どちら？", "reply_count": 2,
                     "latest_reply": f"{start + 7200:.6f}"},
                ]}
            if method == "conversations.replies":
                return {"ok": True, "messages": [
                    {"ts": p["ts"], "user": "UBOT", "text": "案A/B どちら？"},
                    {"ts": f"{start + 7200:.6f}", "user": col.OWNER_SLACK_ID, "text": "Aで"},
                ]}
            return {"ok": False, "error": "x"}

        rows, unreadable = col.slack_owner_messages(api, {"C1": "ai-hub"}, start, start + 86400)
        self.assertEqual([r["text"] for r in rows], ["これで進めて", "Aで"])
        self.assertEqual(rows[1]["thread_parent"], "案A/B どちら？")
        self.assertIn("thread_ts=", rows[1]["link"])
        self.assertEqual(unreadable, [])

    def test_unreadable_channel_listed(self):
        rows, unreadable = col.slack_owner_messages(lambda m, **p: {"ok": False, "error": "not_in_channel"},
                                                    {"C9": "x"}, 0, 1)
        self.assertEqual(rows, [])
        self.assertIn("not_in_channel", unreadable[0])


class ExtractApplyTest(unittest.TestCase):
    utter = {"utterances": [
        {"uid": "a1", "source": "slack", "where": "#ai-hub", "ts": "1.2", "at": "2026-12-07T10:00:00+09:00",
         "text": "今回は見送り。理由は費用が高いから。次からは先に見積もりを出して",
         "link": "https://aiwsnetwork.slack.com/archives/C1/p12", "thread_parent": "案A で進めますか？"},
        {"uid": "b2", "source": "orca_chat", "where": "★000特命_シャア大佐", "at": "2026-12-07T11:00:00+09:00",
         "text": "PR できたらマージしておいて", "link": "orca-chat:001/s#u"},
    ]}

    def test_plan(self):
        extract = {"decisions": [
            {"uid": "a1", "quote": "今回は見送り。", "kind": "rejection", "subject": "案A", "reason_quote": "理由は費用が高いから。",
             "ai_proposal": "案A で進めますか？"},
            {"uid": "a1", "quote": "次からは先に見積もりを出して", "kind": "standing_rule", "subject": "見積もり先出し",
             "reason_quote": "AI が考えた理由"},
            {"uid": "b2", "quote": "PR をマージしてよい", "kind": "approval", "subject": "PR"},  # 言い換え→候補へ
            {"uid": "zz", "quote": "x", "kind": "decision", "subject": "s"},
        ], "candidates": [{"uid": "b2", "why": "作業の依頼か了承か迷う"}]}
        rows, cands = apply_mod.plan(self.utter, extract)
        self.assertEqual(len(rows), 2)
        r0, r1 = rows
        self.assertEqual((r0["surface"], r0["action"], r0["final_text"]), ("slack", "rejection", "今回は見送り。"))
        self.assertEqual(r0["note"], "理由は費用が高いから。")
        self.assertEqual(r0["ai_proposal"], "案A で進めますか？")
        self.assertTrue(r0["payload"]["extracted"])
        self.assertEqual(r0["payload"]["link"], "https://aiwsnetwork.slack.com/archives/C1/p12")
        self.assertEqual(r0["decided_at"], "2026-12-07T10:00:00+09:00")
        self.assertIsNone(r1["note"])  # 本文に無い理由は入れない
        self.assertEqual(r1["payload"]["scope"], "standing")
        self.assertEqual(len(cands), 3)
        self.assertTrue(any("そのままでない" in c["why"] for c in cands))

    def test_orca_chat_row_and_idem(self):
        ex = {"decisions": [{"uid": "b2", "quote": "PR できたらマージしておいて", "kind": "approval", "subject": "PR のマージ"}]}
        a, _ = apply_mod.plan(self.utter, ex)
        b, _ = apply_mod.plan(self.utter, ex)
        self.assertEqual(a[0]["surface"], "orca_chat")
        self.assertEqual(a[0]["employee"], "★000特命_シャア大佐")
        self.assertEqual(a[0]["payload"]["idem_key"], b[0]["payload"]["idem_key"])

    def test_candidates_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "c.md"
            apply_mod.write_candidates(p, "2026-12-07", [{"quote": "q", "why": "w", "link": "L", "where": "#x"}])
            self.assertIn("出どころ: L", p.read_text(encoding="utf-8"))




# --- IMP-007: ボットがその場で書いた decide と同じ判断は書かない（2026-12-12） ---
def _twin_cases():
    ex = lambda emp, note, at: {"employee": emp, "note": note, "decided_at": at, "payload": {"extracted": True}}
    bot = lambda emp, note, at, **pl: {"employee": emp, "note": note, "decided_at": at, "payload": pl}
    dio, jo = "003物件コンセプト・デザイン_ディオ", "002神大家AI推進_ジョセフ"
    return [
        # #1719 = #1886（判断表ファイル由来・時刻は日付だけ＝同じ日で見る）
        (ex(dio, "保証料や保険も書かないので", "2026-12-05T01:51:25.573+00:00"),
         bot(dio, "保証料や保険も書かないので", "2026-12-05T03:00:00+00:00", entry="from_file")),
        # #2068 = #1982（理由は同じ・約 10 秒差）
        (ex(jo, "グルコンで取り上げられたものが何かというところも大事なので", "2026-12-08T22:05:10.962+00:00"),
         bot(jo, "グルコンで取り上げられたものが何かというところも大事なので", "2026-12-08T22:05:20.723+00:00", entry="cli")),
        # #2069 = #1983（約 7 秒差）
        (ex(jo, "これは今後の活用、参照に備える意図です", "2026-12-08T22:06:58.925+00:00"),
         bot(jo, "これは今後の活用、参照に備える意図です。", "2026-12-08T22:07:05.141+00:00", entry="cli")),
    ]


class BotTwinTest(unittest.TestCase):
    def test_bot_twins_three_pairs_counted_as_existing(self):
        split_bot_twins = apply_mod.split_bot_twins
        for row, bot in _twin_cases():
            keep, twins = split_bot_twins([row], [bot])
            self.assertEqual((keep, twins), ([], [row]))

    def test_bot_twin_not_matched_when_different(self):
        is_bot_twin = apply_mod.is_bot_twin
        row, bot = _twin_cases()[1]
        self.assertFalse(is_bot_twin(row, {**bot, "employee": "別の社員"}))
        self.assertFalse(is_bot_twin(row, {**bot, "note": "別の理由"}))
        self.assertFalse(is_bot_twin(row, {**bot, "decided_at": "2026-12-08T23:00:00+00:00"}))
        self.assertFalse(is_bot_twin({**row, "note": None}, {**bot, "note": None}))
        self.assertFalse(is_bot_twin(row, {**bot, "payload": {"extracted": True}}))


# --- IMP-010: 理由が空でも、同じ発言・同じ社員・30分以内なら二重（2027-01-03） ---
# 本番の二重4組（#3448=#3499 ほか）の形を、文を置き換えて写した（理由は空・action は行ごとに違う）
_EMP_A, _EMP_B = "社員A", "社員B"


def _empty_reason_pairs():
    ex = lambda emp, text, at, act: {"employee": emp, "note": None, "final_text": text, "action": act,
                                     "decided_at": at, "payload": {"extracted": True}}
    bot = lambda emp, text, at: {"employee": emp, "note": None, "final_text": text, "action": "decide",
                                 "decided_at": at, "payload": {"entry": "cli"}}
    return [
        (ex(_EMP_A, "この方針でそのまま進めてください", "2026-12-26T13:36:49.108+00:00", "decision"),
         bot(_EMP_A, "この方針でそのまま進めてください", "2026-12-26T13:37:02.708+00:00")),
        (ex(_EMP_A, "来週の資料は、この形で大丈夫です。", "2026-12-27T02:25:38.728+00:00", "approval"),
         bot(_EMP_A, "来週の資料は この形で大丈夫です", "2026-12-27T02:25:53.139+00:00")),
        (ex(_EMP_B, "ＡＢＣ案で進めて下さい１２３", "2026-12-27T03:01:25.905+00:00", "approval"),
         bot(_EMP_B, "ABC案で\n進めて下さい123", "2026-12-27T03:01:32.427+00:00")),
        (ex(_EMP_B, "日程は来月の頭にしてください", "2026-12-27T03:31:30.428+00:00", "decision"),
         bot(_EMP_B, "日程は来月の頭にしてください", "2026-12-27T03:31:44.801+00:00")),
    ]


class EmptyReasonTwinTest(unittest.TestCase):
    def test_four_pairs_are_twins(self):
        for row, bot in _empty_reason_pairs():
            keep, twins = apply_mod.split_bot_twins([row], [bot])
            self.assertEqual((keep, twins), ([], [row]))

    def test_short_replies_are_not_twins(self):
        for text in ("はい", "OK", "ok！", "了解です", "お願いします"):
            row = {"employee": _EMP_A, "note": None, "final_text": text, "decided_at": "2026-12-27T03:00:00+00:00",
                   "payload": {"extracted": True}}
            bot = {**row, "decided_at": "2026-12-27T03:00:10+00:00", "payload": {"entry": "cli"}}
            self.assertFalse(apply_mod.is_bot_twin(row, bot), text)

    def test_outside_window_other_employee_or_other_text_are_not_twins(self):
        row, bot = _empty_reason_pairs()[0]
        self.assertTrue(apply_mod.is_bot_twin(row, bot))
        self.assertFalse(apply_mod.is_bot_twin(row, {**bot, "decided_at": "2026-12-26T14:07:03+00:00"}))
        self.assertFalse(apply_mod.is_bot_twin(row, {**bot, "employee": _EMP_B}))
        self.assertFalse(apply_mod.is_bot_twin(row, {**bot, "final_text": "この方針は見直してください"}))
        self.assertFalse(apply_mod.is_bot_twin(row, {**bot, "final_text": None}))

    def test_empty_employee_is_out_of_scope(self):
        row, bot = _empty_reason_pairs()[0]
        self.assertFalse(apply_mod.is_bot_twin({**row, "employee": None}, {**bot, "employee": None}))

    def test_extracted_existing_row_is_not_a_twin(self):
        row, bot = _empty_reason_pairs()[0]
        self.assertFalse(apply_mod.is_bot_twin(row, {**bot, "payload": {"extracted": True}}))


if __name__ == "__main__":
    unittest.main()
