"""業者の返信を既存の案件へつなぐ・同じ物件の別案件が見送り/送信済みなら送らない（2026-12-28）。

見本データだけ（架空のドメイン・地名・値段）。DB・Gmail には触らない。
"""
import io
import sys
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

SCRIPTS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SCRIPTS))

import jarvis_kurashift_re_sibling_deals as sib  # noqa: E402

VENDOR = "agent-a.example.jp"
OTHER = "agent-b.example.jp"


def _deal(id_, **kw):
    base = {
        "id": id_,
        "title": "新着物件：見本県みほん市／見本線／300万円",
        "area": "みほん",
        "price_man": 300.0,
        "status": "viewing",
        "first_seen_at": "2030-01-01T00:00:00+00:00",
        "summary_json": {"from": "portal <news@portal.example.com>"},
    }
    base.update(kw)
    return base


def _reply(**kw):
    sj = {"from": f"担当 <tanto@{VENDOR}>", "gmail_id": "g-reply"}
    sj.update(kw.pop("sj", {}))
    row = {
        "title": "RE: みほん市見本町の物件（300万円）の件",
        "area": "みほん",
        "price_man": 300.0,
        "source": "mail_admin",
        "first_seen_at": "2030-01-10T00:00:00+00:00",
        "summary_json": sj,
    }
    row.update(kw)
    return row


SENT_TO_VENDOR = [{"deal_id": "d1", "direction": "outbound", "to_email": f"eigyo@{VENDOR}", "thread_id": "t1"}]


class ReplyLinkTest(unittest.TestCase):
    def link(self, row, deals, messages=SENT_TO_VENDOR):
        return sib.find_reply_link(
            row, deals, outbound=sib.outbound_hosts_by_deal(messages), threads=sib.threads_by_deal(messages)
        )

    def test_same_vendor_price_place_reply_links(self):
        # 元の案件はポータル由来。問合せを送った宛先のドメインと返信の差出が同じ
        self.assertEqual(self.link(_reply(), [_deal("d1")]), ("d1", "vendor_price_place"))

    def test_same_thread_links_even_without_reply_subject(self):
        row = _reply(title="資料送付", sj={"gmail_thread_id": "t1"}, price_man=None)
        self.assertEqual(self.link(row, [_deal("d1")]), ("d1", "thread"))

    def test_not_reply_shape_does_not_link(self):
        self.assertEqual(self.link(_reply(title="みほん市の物件（300万円）"), [_deal("d1")]), ("", ""))

    def test_in_reply_to_header_counts_as_reply(self):
        row = _reply(title="みほん市の物件（300万円）", sj={"in_reply_to": True})
        self.assertEqual(self.link(row, [_deal("d1")])[0], "d1")

    def test_other_vendor_price_or_place_does_not_link(self):
        self.assertEqual(self.link(_reply(sj={"from": f"x <y@{OTHER}>"}), [_deal("d1")]), ("", ""))
        self.assertEqual(self.link(_reply(price_man=310.0), [_deal("d1")]), ("", ""))
        self.assertEqual(self.link(_reply(area="べつ", title="RE: べつ市の物件"), [_deal("d1")]), ("", ""))

    def test_freemail_sender_is_not_a_vendor_hint(self):
        msgs = [{"deal_id": "d1", "direction": "outbound", "to_email": "someone@gmail.com"}]  # public-ok: 架空のフリーメール
        row = _reply(sj={"from": "x <other@gmail.com>"})  # public-ok: 架空のフリーメール
        self.assertEqual(self.link(row, [_deal("d1")], msgs), ("", ""))

    def test_two_candidates_is_ambiguous(self):
        msgs = SENT_TO_VENDOR + [{"deal_id": "d2", "direction": "outbound", "to_email": f"b@{VENDOR}"}]
        self.assertEqual(self.link(_reply(), [_deal("d1"), _deal("d2")], msgs), ("", ""))

    def test_two_candidates_narrow_to_the_one_inquired(self):
        # 業者の受付メールから出来た行（問合せ未送信）と、問合せを送った元の案件。送った方へつなぐ
        auto = _deal("d3", title="お問い合わせありがとうございます", summary_json={"from": f"x <c@{VENDOR}>"})
        self.assertEqual(self.link(_reply(), [_deal("d1"), auto]), ("d1", "vendor_price_place"))

    def test_archived_duplicate_and_old_are_not_targets(self):
        for d in (_deal("d1", status="archived"), _deal("d1", summary_json={"duplicate_of": "x"}),
                  _deal("d1", first_seen_at="2029-01-01T00:00:00+00:00")):
            self.assertEqual(self.link(_reply(), [d]), ("", ""))

    def test_passed_deal_is_still_a_target(self):
        # 見送り済みの案件へもつなぐ（つないだ側は見送りのまま。新しい「未判断」の案件を作らない）
        self.assertEqual(self.link(_reply(), [_deal("d1", status="passed")])[0], "d1")

    def test_place_from_title_when_area_missing(self):
        self.assertEqual(self.link(_reply(area=None), [_deal("d1")])[0], "d1")


class SiblingSendBlockTest(unittest.TestCase):
    def block(self, deal, to, deals, messages=SENT_TO_VENDOR):
        return sib.sibling_send_block(deal, to, deals, outbound=sib.outbound_hosts_by_deal(messages))

    def test_sibling_sent_to_same_vendor_blocks(self):
        me = _deal("d2", title="RE: みほん市見本町の物件（300万円）の件", summary_json={"from": f"x <a@{VENDOR}>"})
        sent = _deal("d1", summary_json={"inquiry_sent_at": "2030-01-02T00:00:00+00:00"})
        self.assertEqual(self.block(me, f"b@{VENDOR}", [me, sent]), {"reason": "sibling_sent", "sibling_id": "d1"})

    def test_sibling_passed_same_vendor_blocks(self):
        me = _deal("d2", title="RE: みほん市の件")
        passed = _deal("d1", status="passed")
        self.assertEqual(self.block(me, f"b@{VENDOR}", [me, passed])["reason"], "sibling_passed")

    def test_sibling_passed_same_fingerprint_blocks_any_vendor(self):
        me = _deal("d2", property_fingerprint="tp:x|300|みほん")
        passed = _deal("d1", status="passed", property_fingerprint="tp:x|300|みほん")
        self.assertEqual(self.block(me, f"b@{OTHER}", [me, passed], [])["reason"], "sibling_passed")

    def test_own_inquiry_copy_passed_does_not_block(self):
        # 自分たちの問合せ依頼の控えの行（見送り扱い）は、同じ指紋でも止める理由にしない
        me = _deal("d2", property_fingerprint="tp:x|300|みほん")
        copy = _deal("d1", status="passed", title="[KURASHIFT問合せ依頼] 新着物件：見本", property_fingerprint="tp:x|300|みほん")
        self.assertIsNone(self.block(me, f"b@{VENDOR}", [me, copy], []))

    def test_portal_sender_is_not_a_vendor(self):
        # 同じサイトの新着メール（差出が同じ）・同じ値段・地名でも、送った記録が無ければ別物件として止めない
        portal = "news <n@portal.example.com>"
        me = _deal("d2", title="新着物件：見本県みほん市／見本線東駅／300万円", summary_json={"from": portal})
        other_title = "新着物件：見本県みほん市／見本線西駅／300万円"
        for other in (_deal("d1", title=other_title, inquiry_status="awaiting_reply", summary_json={"from": portal}),
                      _deal("d1", title=other_title, status="passed", summary_json={"from": portal})):
            self.assertIsNone(self.block(me, "n@portal.example.com", [me, other], []))

    def test_reply_shaped_passed_sibling_blocks(self):
        me = _deal("d2")
        passed = _deal("d1", status="passed", title="RE: みほん市の物件の件", summary_json={"from": f"x <c@{VENDOR}>"})
        self.assertEqual(self.block(me, f"b@{VENDOR}", [me, passed], [])["reason"], "sibling_passed")

    def test_other_vendor_sent_does_not_block(self):
        me = _deal("d2")
        sent = _deal("d1", summary_json={"inquiry_sent_at": "2030-01-02T00:00:00+00:00"})
        self.assertIsNone(self.block(me, f"b@{OTHER}", [me, sent]))

    def test_different_price_or_self_or_archived_does_not_block(self):
        me = _deal("d2")
        for other in (_deal("d1", price_man=999.0, status="passed"), _deal("d1", status="archived")):
            self.assertIsNone(self.block(me, f"b@{VENDOR}", [me, other]))
        self.assertIsNone(self.block(_deal("d1", status="passed"), f"b@{VENDOR}", [_deal("d1", status="passed")]))


class SendInquiryWiringTest(unittest.TestCase):
    def test_send_stops_before_gmail_when_sibling_sent(self):
        import jarvis_kurashift_re_inquiry as inq

        deal = _deal("d2", summary_json={"from": f"x <a@{VENDOR}>"})
        with mock.patch.object(inq, "get_deal", return_value=deal), \
                mock.patch.object(inq, "build_preview", return_value={"to": f"b@{VENDOR}", "subject": "s", "body": "b", "inquiry_channel": "agent_email"}), \
                mock.patch.object(inq, "list_messages", return_value=[]), \
                mock.patch.object(inq, "sibling_block", return_value={"reason": "sibling_sent", "sibling_id": "d1"}), \
                mock.patch.object(inq, "gmail_for_account") as gmail, \
                mock.patch.object(inq, "update_inquiry") as upd, \
                mock.patch("jarvis_kurashift_re_inquiry_rules.inquiry_send_stop_reason", return_value=""), \
                mock.patch.object(inq, "_run_inquiry_311_gate", return_value={"ok": True}):
            with redirect_stdout(io.StringIO()):
                out = inq.send_inquiry(object(), "d2", to_email=None, subject=None, body=None, confirm=True, dry_run=False)
        self.assertEqual(out["error"], "sibling_sent")
        gmail.assert_not_called()
        upd.assert_not_called()

    def test_sibling_block_read_failure_stops(self):
        import jarvis_kurashift_re_inquiry as inq

        with mock.patch("jarvis_kurashift_re_deal_dedupe_merge.fetch_all_deals", side_effect=RuntimeError("x")):
            out = inq.sibling_block(object(), _deal("d2"), f"b@{VENDOR}")
        self.assertTrue(out["reason"].startswith("sibling_check_failed"))


class ImportWiringTest(unittest.TestCase):
    def test_reply_link_target_skips_grok_rows(self):
        import jarvis_kurashift_property_mail_match as pm

        self.assertEqual(pm.reply_link_target({**_reply(), "source": "mail_grok"}, [_deal("d1")], SENT_TO_VENDOR), ("", ""))
        self.assertEqual(pm.reply_link_target(_reply(), [_deal("d1")], SENT_TO_VENDOR)[0], "d1")

    def test_link_reply_records_gmail_and_note_without_status_change(self):
        import jarvis_kurashift_property_mail_match as pm

        with mock.patch.object(pm, "record_duplicate_gmail") as rec, \
                mock.patch("jarvis_kurashift_deal_events.insert_deal_event") as ev:
            pm.link_reply_to_deal(object(), "d1", "vendor_price_place", _reply())
        rec.assert_called_once()
        self.assertEqual(rec.call_args.args[1:3], ("d1", "g-reply"))
        kw = ev.call_args.kwargs
        self.assertEqual((kw["event_type"], kw["payload"]["action"]), ("note", "reply_linked"))
        self.assertNotIn("to_status", kw)


if __name__ == "__main__":
    unittest.main()
