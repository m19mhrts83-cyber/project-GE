"""python3 -m unittest scripts/tests/test_kurashift_mail_not_listing.py
物件ではないメール（自分たちの問合せ依頼の控え・「紹介できる物件はない」返信）の判定と、取込で行にしないこと。
文面はすべて架空。DB・Gmail は呼ばない。
"""
import base64
import os
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import jarvis_kurashift_mail_not_listing as nl  # noqa: E402

HANDOFF_SUBJECT = "[KURASHIFT問合せ依頼] [Grok調査] 架空市 架空町 500万（土地100㎡・3DK）"
HANDOFF_BODY = "KURASHIFT からの物件第一問合せ依頼です。\r\n仲介メールが取れないため、Webフォーム問合せまたは調査フローで対応してください。\r\n\r\ndeal_id: 0000\r\n"
NO_LISTING_BODY = (
    "架空 様\r\n\r\nお問合せいただきありがとうございます。\r\n架空不動産の架空でございます。\r\n\r\n"
    "せっかくお問い合わせいただきましたが、現時点ではご希望の条件に合う物件のご紹\r\n介が難しい状況です。\r\n\r\n"
    "今後、新たに条件に合う物件がでてまいりましたら、改めてご連絡させていただきます。\r\n"
    "------\r\n架空不動産株式会社\r\n架空県架空市架空町1丁目2番地3\r\nTEL 000-0000-0000\r\n"
)


class NotListingTest(unittest.TestCase):
    def test_own_handoff_copy_by_subject_or_body(self):
        self.assertEqual(nl.not_listing_reason(HANDOFF_SUBJECT, HANDOFF_BODY), "own_handoff_copy")
        self.assertEqual(nl.not_listing_reason("転送", "前置き\n" + HANDOFF_BODY), "own_handoff_copy")

    def test_no_listing_reply_with_line_break_in_word_and_company_address(self):
        self.assertEqual(nl.not_listing_reason("RE: お問い合わせメール", NO_LISTING_BODY), "no_listing_reply")

    def test_wish_form_is_not_no_listing(self):
        body = "承知しました。引き続き、希望条件に合う物件がございましたらご紹介いただけますと幸いです。"
        self.assertEqual(nl.not_listing_reason("Re: お問い合わせの件", body), "")

    def test_reply_with_listing_details_is_kept(self):
        body = ("ご希望のエリアはご紹介が難しいのですが、近くで次の物件がございます。\n"
                "価格 480万円 土地 120㎡ 築35年 4DK")
        self.assertEqual(nl.not_listing_reason("Re: お問い合わせ", body), "")

    def test_quoted_part_does_not_decide(self):
        body = ("ありがとうございます。物件資料をお送りします。\n"
                "> ご紹介が難しい状況でしたらご放念ください。")
        self.assertEqual(nl.not_listing_reason("Re: 資料", body), "")
        # 引用に物件の価格があっても、相手の本文が「紹介なし」なら外す
        body2 = "現在ご紹介できる物件はございません。\n\n2026年12月1日 架空 様:\n> 価格 500万円 の物件について"
        self.assertEqual(nl.not_listing_reason("Re: 問合せ", body2), "no_listing_reply")

    def test_intro_form_is_never_excluded(self):
        self.assertEqual(nl.not_listing_reason(HANDOFF_SUBJECT, NO_LISTING_BODY, is_intro=True), "")

    def test_ordinary_listing_mail_is_kept(self):
        self.assertEqual(nl.not_listing_reason("【新着】戸建 架空市 800万円", "表面利回り 12%\n所在地: 架空市"), "")


class _Exec:
    def __init__(self, data):
        self.data = data

    def execute(self):
        return self.data


def _msg(mid, subject, body, from_hdr="架空 <someone@example.invalid>"):
    return {"id": mid, "payload": {"mimeType": "text/plain",
                                   "headers": [{"name": "Subject", "value": subject},
                                               {"name": "From", "value": from_hdr}],
                                   "body": {"data": base64.urlsafe_b64encode(body.encode()).decode()}}}


class _Svc:
    def __init__(self, msgs):
        self.msgs = {m["id"]: m for m in msgs}

    def users(self):
        return self

    def messages(self):
        return self

    def list(self, **_k):
        return _Exec({"messages": [{"id": k} for k in self.msgs]})

    def get(self, userId, id, format):  # noqa: A002,N803
        return _Exec(self.msgs[id])


class FetchAccountSkipsNotListing(unittest.TestCase):
    def test_no_row_for_handoff_copy_and_no_listing_reply(self):
        import jarvis_kurashift_property_mail_match as mm

        msgs = [
            _msg("a", HANDOFF_SUBJECT, HANDOFF_BODY),
            _msg("b", "RE: お問い合わせメール", NO_LISTING_BODY),
            _msg("c", "【新着】戸建 架空県架空市 480万円", "戸建 価格 480万円 土地 120㎡ 築35年 表面利回り 15%"),
        ]
        with patch.object(mm, "gmail_service", lambda _t: _Svc(msgs)):
            keep, passed = mm.fetch_account("tok", "mail_admin", days=3, limit=10, criteria_blob="戸建 愛知",
                                            partner_emails=set(), partner_domains=set(), partner_names={})
        ids = {r["summary_json"]["gmail_id"] for r in keep + passed}
        self.assertNotIn("a", ids)
        self.assertNotIn("b", ids)
        self.assertIn("c", ids)


class FetchGrokSkipsOwnHandoff(unittest.TestCase):
    SELF = "self-dummy@example.invalid"
    OTHER = "架空 <vendor-dummy@example.invalid>"

    def _run(self, msgs):
        import jarvis_kurashift_property_mail_match as mm

        with patch.dict(os.environ, {"INQUIRY_GROK_HANDOFF_TO": self.SELF}), \
                patch.object(mm, "gmail_service", lambda _t: _Svc(msgs)):
            rows = mm.fetch_grok_mails(days=3, limit=10, criteria_blob="戸建")
        return {r["summary_json"]["gmail_id"] for r in rows}

    def test_own_handoff_skipped_and_reply_from_other_kept(self):
        ids = self._run([
            _msg("own", HANDOFF_SUBJECT, HANDOFF_BODY, from_hdr=f"自分 <{self.SELF}>"),
            _msg("reply", "Re: " + HANDOFF_SUBJECT, "ご連絡ありがとうございます。", from_hdr=self.OTHER),
        ])
        self.assertNotIn("own", ids)
        self.assertIn("reply", ids)

    def test_own_grok_report_without_handoff_mark_is_kept(self):
        ids = self._run([_msg("g", "[Grok調査] 架空市 戸建", "調査結果", from_hdr=f"自分 <{self.SELF}>")])
        self.assertIn("g", ids)

    def test_subject_match_from_other_sender_kept(self):
        ids = self._run([_msg("x", HANDOFF_SUBJECT, HANDOFF_BODY, from_hdr=self.OTHER)])
        self.assertIn("x", ids)


if __name__ == "__main__":
    unittest.main()
