"""星取表の書き口（scripts/jarvis_hoshitori.py）の純関数と重複防止。値はすべて架空。"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import jarvis_hoshitori as h  # noqa: E402

LOG = """# 出来事の記録 — 架空｜deal 0123abcd
日時(JST)｜出来事｜誰｜根拠
2026-01-02｜資料請求を送った（見本サイト経由）｜記録係｜draft.md
2026-01-03 08:14｜仲介の返事と資料を受けた｜仲介の人｜メール
2026-01-04｜主「先に机の上の確認」｜松野さん（ボタン）｜アイテム
2026-01-04｜机の上の確認が済んだ｜記録係｜deskcheck.md
2026-01-04｜運営への購入相談はまだ（送った記録なし）｜—｜両方を検索。下書き draft.md
2026-01-05 10:00｜unei_consult_sent｜0123abcd｜記録係｜登録完了メール
2026-01-06｜内見の打診の下書きを作った｜記録係｜draft.md
"""


class ParseTest(unittest.TestCase):
    def test_parse_log(self):
        deal, rows, skipped = h.parse_log(LOG)
        self.assertEqual(deal, "0123abcd")
        self.assertEqual(
            [(r["event_type"], r["action"]) for r in rows],
            [("inquiry_sent", None), ("inquiry_reply", None), ("owner_said", None), ("note", "desk_check_done"),
             ("note", "unei_consult_checked_none"), ("unei_consult_sent", None)],
        )
        self.assertEqual(rows[-1]["by"], "記録係")
        self.assertEqual(rows[-1]["basis"], "登録完了メール")
        self.assertEqual(len(skipped), 1)  # 打診の下書きは出来事にしない

    def test_consult_sent_keeps_where_it_was_sent(self):
        args = h.build_parser().parse_args(
            ["consult-sent", "--deal", "0123abcd", "--at", "2026-01-02", "--by", "記録係", "--basis", "控え", "--via", "WeStudy"]
        )
        event_type, summary, extra = h.event_of(args)
        self.assertEqual((event_type, extra), ("unei_consult_sent", {"via": "WeStudy"}))
        self.assertIn("WeStudy", summary)

    def test_receipt_mail(self):
        body = "ご送信ありがとうございました。\r\nフォーム名： 【戸建て購入(物件住所が東海地域)】お問合せフォーム\r\n【物件名（資料格納フォルダ名）】 \r\n \r\n13_見本市の戸建\r\n"
        got = h.parse_receipt("事務局（orange-cloud7.com）", body)
        self.assertEqual(got, {"form": "【戸建て購入(物件住所が東海地域)】", "property": "13_見本市の戸建"})
        self.assertIsNone(h.parse_receipt("someone@example.com", body))
        self.assertIsNone(h.parse_receipt("orange-cloud7.com", "フォーム名： 東海地域 物件紹介申込お問合せフォーム"))

    def test_receipt_already_recorded_by_hand(self):
        receipt = {"message_id": "m1", "at": "2026-01-02T17:53:00+09:00"}
        by_hand = {"event_type": "ops_consult_form_submitted", "payload": {}, "occurred_at": "2026-01-02T09:13:00+00:00"}
        self.assertIs(h.recorded_for([by_hand], receipt), by_hand)
        other_mail = {**by_hand, "payload": {"gmail_id": "m0"}}
        self.assertIsNone(h.recorded_for([other_mail], receipt))

    def test_db_times_with_short_fraction(self):
        for iso in ("2026-01-02T02:05:45.57409+00:00", "2026-01-02T02:05:45.5+00:00", "2026-01-02T02:05:45Z"):
            self.assertEqual(h.jst_minute(iso), "2026-01-02 11:05")

    def test_reply_fix_row_changes_only_the_waiting_status(self):
        calls = []
        real = h._rest
        h._rest = lambda method, table, params, body=None, **kw: calls.append((method, table, body))
        try:
            waiting = {"id": "d1", "inquiry_status": "awaiting_reply", "stage": "inquiry"}
            self.assertEqual(h.fix_reply_row(waiting, dry_run=True)["applied"], False)
            self.assertEqual(calls, [])
            self.assertEqual(h.fix_reply_row(waiting, dry_run=False)["after"], {"inquiry_status": "has_reply"})
            self.assertEqual(calls, [("PATCH", "kurashift_re_deals", {"inquiry_status": "has_reply"})])
            for other in ("has_reply", "awaiting_grok", "sending"):
                self.assertFalse(h.fix_reply_row({"id": "d1", "inquiry_status": other}, dry_run=False)["applied"])
            self.assertEqual(len(calls), 1)
        finally:
            h._rest = real

    def test_pass_row(self):
        calls, stages = [], []
        real, real_stage = h._rest, h.set_stage
        h._rest = lambda method, table, params, body=None, **kw: calls.append(body)
        h.set_stage = lambda deal_id, to, **kw: stages.append(to)
        try:
            deal = {"id": "d1", "status": "viewing", "stage": "inquiry", "inquiry_status": "has_reply",
                    "summary_json": {"inquiry_status": "awaiting_reply", "keep": 1}}
            kw = {"by": "記録係", "at": "2026-01-02T01:00:00+00:00"}
            self.assertFalse(h.pass_row(deal, dry_run=True, **kw)["applied"])
            self.assertEqual((calls, stages), ([], []))
            h.pass_row(deal, dry_run=False, **kw)
            self.assertEqual(calls[0]["status"], "passed")
            self.assertNotIn("inquiry_status", calls[0])
            self.assertEqual(calls[0]["summary_json"]["inquiry_status"], "has_reply")
            self.assertEqual(calls[0]["summary_json"]["property_gate"]["decision"], "no")
            self.assertEqual(calls[0]["summary_json"]["keep"], 1)
            self.assertEqual(stages, ["passed"])
            waiting = {**deal, "inquiry_status": "awaiting_reply"}
            self.assertEqual(h.pass_row(waiting, dry_run=False, **kw)["after"]["summary_json.inquiry_status"], "none")
            self.assertEqual(calls[1]["inquiry_status"], "none")
        finally:
            h._rest, h.set_stage = real, real_stage

    def test_items(self):
        self.assertEqual(h.parse_items(["road=partial:種別"]), {"road": {"state": "partial", "note": "種別"}})
        with self.assertRaises(h.StageError):
            h.parse_items(["road=maybe"])

    def test_add_event_is_idempotent_and_needs_basis(self):
        sent = []
        original = h._rest
        h._rest = lambda *a, **k: sent.append(k.get("body"))
        try:
            deal, have = {"id": "d"}, []
            at, date_only = h.parse_at("2026-01-02 23:51")
            kw = {"at": at, "by": "記録係", "summary": "送った", "basis": "メール", "existing": have}
            self.assertEqual(h.add_event(deal, "inquiry_sent", **kw), "added")
            self.assertEqual(h.add_event(deal, "inquiry_sent", **kw), "exists")
            day, date_only = h.parse_at("2026-01-02")
            self.assertEqual(
                h.add_event(deal, "inquiry_sent", **{**kw, "at": day, "summary": "別の書き方"}, date_only=date_only),
                "exists",
            )
            self.assertEqual(len(sent), 1)
            with self.assertRaises(h.StageError):
                h.add_event(deal, "viewing_done", **{**kw, "basis": " "})
        finally:
            h._rest = original

    def test_fix_row_only_touches_inquiry_fields(self):
        deal = {"id": "d", "inquiry_sent_at": None, "stage": "candidate", "inquiry_status": "has_reply",
                "summary_json": {"keep": 1}}
        out = h.fix_inquiry_row(deal, "2026-01-02T23:51:00+09:00", by="記録係", dry_run=True)
        self.assertEqual(out["after"]["stage"], "replied")
        self.assertEqual(out["after"]["inquiry_status"], "has_reply")
        ahead = h.fix_inquiry_row({**deal, "stage": "viewing"}, "2026-01-02T23:51:00+09:00", by="記録係", dry_run=True)
        self.assertEqual(ahead["after"]["stage"], "viewing")


if __name__ == "__main__":
    unittest.main()
