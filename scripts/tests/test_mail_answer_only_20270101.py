"""116 の赤の判定ずれの続き: 運営事務局の回答（読むだけ）と「この内容で募集します」の了承メール。例は全て架空。"""
from __future__ import annotations

import sys
import unittest
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import jarvis_chat_ack as ack  # noqa: E402
import jarvis_mail_ops_signal as ms  # noqa: E402

FOOT = ("\n\n\n---------※ お願い ※---------\nお問い合わせへの回答は3営業日以内にお送りいたします。\n"
        "ご協力の程よろしくお願いいたします。\n------------------------------------\n\n> 下記の内容で送信がありました。\n> 見本\n")
ANSWER = ("運営事務局です。\n\n＞物置の塗り直しは必要かどうか。\n\n→写真がないため、傷み具合は分かりません。\n"
          "　見に行った後に見積もりを取りましょう。\n\n＞棚の数はこれで妥当か。\n\n→問題ないと思います。\n　近くの店にも確認しましょう。\n")
SIGN = "\n\n■ ■ ■ ■ ■ ■ ■ ■\n見本商店\n〒 見本県見本市\nTEL 見本\n営業時間 10：00～19：00\n駐車場をご利用くださいませ♪\n■ ■ ■ ■ ■ ■ ■ ■\n"
ACCEPT = "山田 様\n\n募集要項有難う御座います。\n\nこちらの内容で募集させて頂きます。\n今後とも引き続き宜しくお願い致します。\n"


class OfficeAnswerTests(unittest.TestCase):
    def test_answer_only(self):
        self.assertTrue(ack.is_office_answer_only(ANSWER + FOOT))
        self.assertTrue(ack.is_office_answer_only(ANSWER))
        self.assertTrue(ack.is_office_answer_only((ANSWER + FOOT).replace("＞", "> ").replace("\n", "\r\n")))

    def test_question_request_or_schedule_is_kept(self):
        for tail in ("→道の幅は確認しましたか？", "→道の幅は確認しましたか。", "→それは別の商品でしょうか", "→写真など、資料欲しいです",
                     "写真をメールに添付して送っていただけないでしょうか？", "図面を送ってください。", "→図面の資料が必要です。",
                     "打ち合わせの候補日を3つお知らせください。", "→次回の日程は改めて相談しましょう。", "5日までにご返信をお願いします。"):
            self.assertFalse(ack.is_office_answer_only(ANSWER + "\n" + tail + "\n" + FOOT), tail)

    def test_other_shapes_are_kept(self):
        self.assertFalse(ack.is_office_answer_only("運営事務局です。\n\n会場が変わりました。" + FOOT))
        self.assertFalse(ack.is_office_answer_only(ANSWER.replace("運営事務局です。", "見本商店です。")))
        self.assertFalse(ack.is_office_answer_only(""))


class AcceptMailTests(unittest.TestCase):
    def test_accept_without_quote(self):
        for body in (
            "募集要項ありがとうございます。この内容で募集させていただきます。引き続きよろしく",
            "募集要項ありがとうございます。\nこの内容で募集させていただきます。\n引き続きよろしくお願いいたします。",
            ACCEPT, ACCEPT + SIGN, (ACCEPT + SIGN).replace("\n", "\r\n") + "\n  山田 様  募集要項有難う御座います。 ■ ■ 見本商店",
        ):
            self.assertTrue(ack.is_mail_ack_only(body), body)

    def test_question_or_request_is_kept(self):
        for extra in ("礼金は下げられますか？", "図面を送ってください。", "鍵の場所を教えてください。", "内見の日程をご相談させてください。",
                      "ただ、写真が足りません。", "賃料は5万円にします。"):
            self.assertFalse(ack.is_mail_ack_only(ACCEPT + extra + "\n" + SIGN), extra)
        self.assertFalse(ack.is_mail_ack_only(ACCEPT + SIGN + "\n追伸 図面はありますか？"))
        self.assertFalse(ack.is_mail_ack_only("この内容で募集させていただきます。図面の写しも必要"))
        self.assertFalse(ack.is_mail_ack_only("この内容で募集させていただきますが、写真が足りません。"))
        self.assertFalse(ack.is_mail_ack_only("この内容で募集させていただいてよろしいでしょうか。"))

    def test_plain_ack_without_quote_is_still_kept(self):
        self.assertFalse(ack.is_mail_ack_only("承知しました。" + SIGN))


class SignalTests(unittest.TestCase):
    def classify(self, body, **kw):
        row = {"id": "x", "lane": "general", "kind": "mail", "status": "pending", "from_email": "x@example.com",
               "received_at": "2026/12/01 09:00", "subject": "Re: 見本", "original_body": body, **kw}
        return ms.classify([row], date(2026, 12, 31))

    def test_reference_not_red(self):
        for body in (ANSWER + FOOT, ACCEPT + SIGN):
            s = self.classify(body)
            self.assertEqual((s["stale"], s["human"], s["other"]), ([], [], 1))

    def test_red_when_question_or_truncated(self):
        self.assertEqual(self.classify(ANSWER + "→写真はありますか？" + FOOT)["level"], "red")
        self.assertEqual(self.classify(ANSWER, payload={"original_body_truncated": True})["level"], "red")


if __name__ == "__main__":
    unittest.main()
