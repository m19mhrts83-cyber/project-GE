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


# すべて架空。希望予算・引用の物件情報があっても控えは紹介物件ではない。
NEW_NON_LISTINGS = (
    ("架空不動産-お問い合わせ", "[希望種別]：中古住宅\n[希望地域]：架空市\n[お名前]：見本\n[質問事項]\n賃貸運用の戸建てを探しており、予算700万円です。", "own_inquiry_copy"),
    ("新着物件のご連絡", "<div>物件情報をご案内します。</div><div>【物件情報の配信について】</div>"
     "<div>ご希望に合わせて配信条件を変更することが可能です。</div>", "multi_listing_digest"),
    ("架空不動産の物件情報", "<html><body>本メールはマッチングメールです。<br>登録時のご希望条件に近い物件情報をお送りしています。</body></html>", "multi_listing_digest"),
    ("ホームページの『お問い合わせ』より送信", "架空ホームページの『お問い合わせ』よりメールがありました。\n"
     "お問い合わせ内容：戸建を探しています。予算700万円です。", "own_inquiry_copy"),
    ("[Grok修繕候補] 架空市 内装", "bot: 修繕業者開拓\n候補一覧：架空施工店", "vendor_directory"),
    ("値下げ＆新着物件（7件）", "架空地域の物件まとめ", "multi_listing_digest"),
    ("お問い合わせの控え", "戸建を探しています。予算は700万円、土地100㎡を希望します。", "own_inquiry_copy"),
    ("お問い合わせ内容のご確認", "お問い合わせをいただき誠にありがとうございます。自動返信メールです。\n"
     "お問い合わせ内容：戸建を探しています。予算700万円。", "own_form_receipt"),
    ("修繕業者の一覧まとめ", "架空工務店A：内装工事\n架空修理店B：設備修理", "vendor_directory"),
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


class AdditionalNotListingTest(unittest.TestCase):
    def test_three_non_listing_shapes(self):
        for subject, body, reason in NEW_NON_LISTINGS:
            with self.subTest(subject=subject):
                self.assertEqual(nl.not_listing_reason(subject, body), reason)
                self.assertEqual(nl.not_listing_reason(subject, body, is_intro=True), "")

    def test_receipt_with_property_echo_is_excluded(self):
        body = "以下の内容でお問い合わせを受け付けました。\nお問い合わせ内容：所在地 架空市\n価格 700万円"
        self.assertEqual(nl.not_listing_reason("受付完了", body), "own_form_receipt")

    def test_listings_and_ambiguous_replies_are_kept(self):
        cases = (
            ("Re: お問い合わせ", "お問い合わせありがとうございます。下記の物件はいかがでしょうか。価格700万円"),
            ("お問い合わせありがとうございます", "お問い合わせ内容：戸建。物件資料をお送りいたします。"),
            ("Re: お問い合わせの控え", "物件資料を添付しました。\n> 戸建を探しています。"),
            ("新着物件（1件）", "架空市の戸建"),
            ("架空ホームページのお問い合わせ", "こちらの物件資料をお送りいたします。価格700万円"),
            ("新着物件", "所在地：架空市。価格700万円。\n【物件情報の配信について】ご希望に合わせて配信条件を変更できます。"),
            ("ご希望条件", "本メールへの返信で希望条件をお知らせください。戸建を紹介します。"),
            ("お問い合わせ", "[お名前] 見本\n[質問事項] 戸建を探しています。"),
            ("物件一覧まとめ", "架空市の戸建2件をご案内します。"),
            ("修繕業者一覧付き物件紹介", "所在地：架空市\n価格700万円"),
            ("物件のご紹介", "架空市の戸建です。修繕業者一覧もご案内できます。"),
            ("Re: ご相談", "承知しました。\n> お問い合わせを受け付けました。自動返信です。"),
            ("Re: ご相談", "ありがとうございます。\n> お問い合わせの控え\n> 戸建を探しています。"),
            ("戸建を探しています", "希望に合う物件がありましたらご紹介ください。"),
        )
        for subject, body in cases:
            with self.subTest(subject=subject, body=body):
                self.assertEqual(nl.not_listing_reason(subject, body), "")

    def test_receipt_guard_switch_is_preserved(self):
        subject, body, _ = next(x for x in NEW_NON_LISTINGS if x[2] == "own_form_receipt")
        with patch.dict(os.environ, {nl.RECEIPT_GUARD_DISABLE_ENV: "1"}):
            self.assertEqual(nl.not_listing_reason(subject, body), "")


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
        msgs.extend(_msg(f"new{i}", subject, body) for i, (subject, body, _) in enumerate(NEW_NON_LISTINGS))
        with patch.object(mm, "gmail_service", lambda _t: _Svc(msgs)):
            keep, passed = mm.fetch_account("tok", "mail_admin", days=3, limit=10, criteria_blob="戸建 愛知",
                                            partner_emails=set(), partner_domains=set(), partner_names={})
        ids = {r["summary_json"]["gmail_id"] for r in keep + passed}
        self.assertNotIn("a", ids)
        self.assertNotIn("b", ids)
        self.assertIn("c", ids)
        self.assertEqual(ids, {"c"})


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
