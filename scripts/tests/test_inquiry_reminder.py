"""511 催促の境界日・下書きのみ・重複・返信・報告抑制をモックで検証。"""
import base64
import sys
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import jarvis_inquiry_reminder as r

NOW = datetime.now(timezone.utc)


FROM_SAME = {"name": "From", "value": "Agent <recipient@example.invalid>"}  # public-ok: テスト用の架空アドレス

def deal(days=8, **patches):
    return {"id": "sample-id", "status": "info", "inquiry_status": "awaiting_reply",
            "inquiry_thread_id": "sample-thread", "inquiry_sent_at": (NOW - timedelta(days=days)).isoformat(),
            "summary_json": {}, **patches}


class ReminderTest(unittest.TestCase):
    def setUp(self):
        self.cfg = r.policy()

    def test_exact_boundary_and_summary_fallback(self):
        self.assertEqual(r.classify(deal(7), NOW, self.cfg), "candidate")
        self.assertEqual(r.classify(deal(7 - 1 / 86400), NOW, self.cfg), "waiting")
        d = deal(inquiry_status=None, inquiry_sent_at=None,
                 summary_json={"inquiry_status": "awaiting_reply", "inquiry_sent_at": (NOW-timedelta(days=7)).isoformat()})
        self.assertEqual(r.classify(d, NOW, self.cfg), "candidate")

    def test_reply_pass_and_113_are_excluded(self):
        for d in [deal(inquiry_status="has_reply"), deal(status="passed"), deal(status="purchased"),
                  deal(status="archived"),
                  deal(summary_json={"viewing": {"step": "requested"}}), deal(inquiry_status="awaiting_grok")]:
            self.assertEqual(r.classify(d, NOW, self.cfg), "excluded")

    def test_invalid_and_future_dates_fail_closed(self):
        for val in [None, "oops", "2026-12-01T12:00:00"]:
            self.assertEqual(r.classify(deal(inquiry_sent_at=val), NOW, self.cfg), "invalid_date")
        self.assertEqual(r.classify(deal(-1), NOW, self.cfg), "waiting")

    def test_any_reservation_prevents_second_draft(self):
        for state in ["creating", "ready", "sending", "sent", "unknown"]:
            d = deal(summary_json={r.KEY: {"state": state}})
            self.assertEqual(r.classify(d, NOW, self.cfg), "reserved")
        d = deal(summary_json={r.KEY: {"state": "sent", "sent_at": (NOW-timedelta(days=7)).isoformat()}})
        self.assertEqual(r.classify(d, NOW, self.cfg), "pass_candidate")
        d["summary_json"][r.KEY]["sent_at"] = (NOW-timedelta(days=7)+timedelta(seconds=1)).isoformat()
        self.assertEqual(r.classify(d, NOW, self.cfg), "reserved")

    def test_dry_run_never_calls_write_gmail_report(self):
        sb = MagicMock()
        with patch.object(r, "fetch_deals", return_value=[deal(), deal(2), deal(inquiry_status="has_reply")]), \
             patch.object(r, "create_draft") as draft, patch.object(r, "report") as report:
            out = r.run(sb)
        self.assertEqual((out["awaiting_reply"], out["overdue_7_days"]), (2, 1))
        sb.table.assert_not_called()
        draft.assert_not_called()
        report.assert_not_called()

    def test_pagination(self):
        sb = MagicMock()
        sb.table.return_value.select.return_value.order.return_value.range.return_value.execute.side_effect = [
            SimpleNamespace(data=[{}] * 500), SimpleNamespace(data=[{}])]
        self.assertEqual(len(r.fetch_deals(sb)), 501)

    def test_duplicate_property_has_same_reservation_id(self):
        self.assertEqual(r.triage_id(deal(property_fingerprint="sample-property")),
                         r.triage_id(deal(id="another", property_fingerprint="sample-property")))

    def test_cas_conflict_stops(self):
        sb = MagicMock()
        sb.table.return_value.update.return_value.eq.return_value.eq.return_value.eq.return_value.filter.return_value.execute.return_value.data = []
        with self.assertRaisesRegex(RuntimeError, "state_changed"):
            r.cas_follow(sb, deal(), {"state": "creating"})

    def gmail(self, inbound=False, message_id="<original@example.invalid>"):
        svc = MagicMock()
        headers = [{"name": "From", "value": "self@example.invalid"},
                   {"name": "To", "value": "recipient@example.invalid"},
                   {"name": "Subject", "value": "Sample inquiry"},
                   {"name": "Message-ID", "value": message_id}]
        msgs = [{"id": "original", "internalDate": "1", "payload": {"headers": headers}, "labelIds": ["SENT"]}]
        if inbound:
            msgs.append({"id": "new-reply", "payload": {"headers": [{"name": "From", "value": "recipient@example.invalid"}]}})
        svc.users.return_value.threads.return_value.get.return_value.execute.return_value = {"messages": msgs}
        return svc

    def test_live_thread_reply_blocks_drafting(self):
        with patch.object(r.inquiry, "is_self_email", side_effect=lambda addr: addr == "self@example.invalid"):
            with self.assertRaisesRegex(ValueError, "has_reply"):
                r.reply_context(self.gmail(inbound=True), "sample-thread")

    def test_create_only_draft_with_reply_headers_and_stable_hash(self):
        svc, sb = self.gmail(), MagicMock()
        drafts = svc.users.return_value.drafts.return_value
        captured = {}
        def create(**kwargs):
            captured.update(kwargs["body"]["message"])
            return SimpleNamespace(execute=lambda: {"id": "sample-draft"})
        drafts.create.side_effect = create
        drafts.get.return_value.execute.side_effect = lambda: {"message": {**captured, "raw": captured["raw"].rstrip("=")}}
        sb.table.return_value.select.return_value.eq.return_value.execute.return_value.data = []
        d = deal()
        with patch.object(r.inquiry, "get_deal", return_value=d), \
             patch.object(r.inquiry, "account_for_deal_with_sb", return_value="estate"), \
             patch.object(r.inquiry, "gmail_for_account", return_value=svc), \
             patch.object(r.inquiry, "is_self_email", side_effect=lambda a: a == "self@example.invalid"), \
             patch.object(r, "cas_follow", side_effect=lambda sb, d, follow: {**d, "summary_json": {r.KEY: follow}}) as cas:
            self.assertTrue(r.create_draft(sb, d, self.cfg))
        raw = base64.urlsafe_b64decode(captured["raw"]).decode()
        self.assertIn("In-Reply-To: <original@example.invalid>", raw)
        self.assertIn("References: <original@example.invalid>", raw)
        self.assertEqual(captured["threadId"], "sample-thread")
        self.assertEqual(cas.call_args.args[2]["state"], "ready")
        svc.users.return_value.messages.return_value.send.assert_not_called()
        drafts.send.assert_not_called()

    def _create_with(self, svc):
        drafts = svc.users.return_value.drafts.return_value
        captured = {}
        def create(**kwargs):
            captured.update(kwargs["body"]["message"])
            return SimpleNamespace(execute=lambda: {"id": "sample-draft"})
        drafts.create.side_effect = create
        drafts.get.return_value.execute.side_effect = lambda: {"message": {**captured}}
        sb = MagicMock()
        sb.table.return_value.select.return_value.eq.return_value.execute.return_value.data = []
        d = deal()
        with patch.object(r.inquiry, "get_deal", return_value=d), \
             patch.object(r.inquiry, "account_for_deal_with_sb", return_value="estate"), \
             patch.object(r.inquiry, "gmail_for_account", return_value=svc), \
             patch.object(r.inquiry, "is_self_email", side_effect=lambda a: a == "self@example.invalid"), \
             patch.object(r, "cas_follow", side_effect=lambda sb, d, follow: {**d, "summary_json": {r.KEY: follow}}) as cas:
            done = r.create_draft(sb, d, self.cfg)
        return done, cas, drafts

    def test_long_message_id_folded_on_read_back_is_not_a_mismatch(self):
        # 2026-12-20 初回: 68字の Message-ID は読み戻すと折り返され頭に空白が付き、照合で全件止まった
        long_id = "<" + "a" * 40 + "__" + "b" * 10 + "@mail.example.invalid>"
        done, cas, drafts = self._create_with(self.gmail(message_id=long_id))
        self.assertTrue(done)
        self.assertEqual(cas.call_args.args[2]["state"], "ready")
        drafts.send.assert_not_called()

    def test_real_mismatch_still_stops_with_stage_and_field(self):
        svc = self.gmail()
        drafts = svc.users.return_value.drafts.return_value
        drafts.create.return_value.execute.return_value = {"id": "sample-draft"}
        other = base64.urlsafe_b64encode(b"To: other@example.invalid\r\nSubject: Re: Sample inquiry\r\n"
                                         b"In-Reply-To: <original@example.invalid>\r\n\r\nchanged").decode()
        drafts.get.return_value.execute.return_value = {"message": {"threadId": "sample-thread", "raw": other}}
        sb = MagicMock()
        sb.table.return_value.select.return_value.eq.return_value.execute.return_value.data = []
        with patch.object(r.inquiry, "get_deal", return_value=deal()), \
             patch.object(r.inquiry, "account_for_deal_with_sb", return_value="estate"), \
             patch.object(r.inquiry, "gmail_for_account", return_value=svc), \
             patch.object(r.inquiry, "is_self_email", side_effect=lambda a: a == "self@example.invalid"), \
             patch.object(r, "cas_follow", side_effect=lambda sb, d, follow: {**d, "summary_json": {r.KEY: follow}}):
            with self.assertRaises(r.DraftError) as cm:
                r.create_draft(sb, deal(), self.cfg)
        self.assertEqual(cm.exception.stage, "verify")
        self.assertEqual(cm.exception.code, "stored_draft_mismatch_to_body")
        self.assertTrue(cm.exception.reserved)

    def test_reply_in_thread_is_a_skip_not_an_error(self):
        with patch.object(r.inquiry, "is_self_email", side_effect=lambda a: a == "self@example.invalid"):
            with self.assertRaises(r.Skip):
                r.reply_context(self.gmail(inbound=True), "sample-thread", first_reminder=True)

    def test_too_old_inquiry_gets_no_reminder(self):
        """2026-12-26: 8〜11月の問合せ（最長121日前）にも初回の催促下書きが出ていた。"""
        self.assertEqual(self.cfg["maxInquiryAgeDays"], 30)
        self.assertEqual(r.classify(deal(30), NOW, self.cfg), "candidate")
        self.assertEqual(r.classify(deal(31), NOW, self.cfg), "too_old")
        self.assertEqual(r.classify(deal(121), NOW, self.cfg), "too_old")
        for bad in [7, 0, "30", True]:
            with patch.object(r.Path, "read_text", return_value=r.json.dumps({**self.cfg, "maxInquiryAgeDays": bad})):
                with self.assertRaises(ValueError):
                    r.policy()

    def _other_thread(self, svc, headers):
        msgs = svc.users.return_value.messages.return_value
        msgs.list.return_value.execute.return_value = {"messages": [{"id": "m1", "threadId": "other-thread"}]}
        msgs.get.return_value.execute.return_value = {"payload": {"headers": [FROM_SAME] + headers}}
        return msgs

    def test_reply_in_another_thread_with_reference_is_a_skip(self):
        """先方が件名を変えて別スレッドで返事をした物には催促しない（References に問合せの Message-ID）。"""
        svc = self.gmail()
        msgs = self._other_thread(svc, [{"name": "Subject", "value": "物件について"},
                                        {"name": "In-Reply-To", "value": "<original@example.invalid>"}])
        with self.assertRaisesRegex(r.Skip, "sender_replied_elsewhere"):
            self._create_with(svc)
        self.assertTrue(msgs.list.call_args.kwargs["q"].startswith("(from:example.invalid OR to:example.invalid) after:"))
        svc.users.return_value.drafts.return_value.create.assert_not_called()

    def test_reply_in_another_thread_with_same_subject_counts(self):
        svc = self.gmail()
        self._other_thread(svc, [{"name": "Subject", "value": "RE： Re: Sample   inquiry"}])
        ctx = {"to": "recipient@example.invalid", "subject": "Re: Sample inquiry", "in_reply_to": "<original@example.invalid>"}
        self.assertTrue(r.replied_elsewhere(svc, ctx, NOW, "sample-thread"))

    def test_other_property_reply_from_same_company_is_not_counted(self):
        """2026-12-26 点検: 同じ会社の別物件の返事（件名も参照も違う）は数えない。"""
        svc = self.gmail()
        self._other_thread(svc, [{"name": "Subject", "value": "Re: 別の物件のご依頼"},
                                 {"name": "References", "value": "<another@example.invalid>"}])
        ctx = {"to": "recipient@example.invalid", "subject": "Re: Sample inquiry", "in_reply_to": "<original@example.invalid>"}
        self.assertFalse(r.replied_elsewhere(svc, ctx, NOW, "sample-thread"))
        done, _cas, drafts = self._create_with(svc)
        self.assertTrue(done)
        drafts.create.assert_called_once()

    def test_reply_on_second_page_is_found(self):
        """2026-12-26: メルマガの多い送り元で、返事が1ページ目に入らなくても見つける。"""
        svc = self.gmail()
        msgs = svc.users.return_value.messages.return_value
        pages = [{"messages": [{"id": f"n{i}", "threadId": f"news{i}"} for i in range(100)], "nextPageToken": "p2"},
                 {"messages": [{"id": "reply", "threadId": "other-thread"}]}]
        msgs.list.return_value.execute.side_effect = pages
        news = {"payload": {"headers": [FROM_SAME, {"name": "Subject", "value": "新着物件のお知らせ"}]}}
        reply = {"payload": {"headers": [FROM_SAME, {"name": "In-Reply-To", "value": "<original@example.invalid>"}]}}
        msgs.get.return_value.execute.side_effect = [news] * 100 + [reply]
        ctx = {"to": "recipient@example.invalid", "subject": "Re: Sample inquiry", "in_reply_to": "<original@example.invalid>"}  # public-ok: テスト用の架空アドレス
        self.assertTrue(r.replied_elsewhere(svc, ctx, NOW, "sample-thread"))
        self.assertEqual(msgs.list.call_args_list[1].kwargs["pageToken"], "p2")

    def test_reply_search_stops_at_page_cap(self):
        svc = self.gmail()
        msgs = svc.users.return_value.messages.return_value
        msgs.list.return_value.execute.return_value = {"messages": [], "nextPageToken": "again"}
        ctx = {"to": "recipient@example.invalid", "subject": "Re: Sample inquiry", "in_reply_to": "<original@example.invalid>"}  # public-ok: テスト用の架空アドレス
        self.assertFalse(r.replied_elsewhere(svc, ctx, NOW, "sample-thread"))
        self.assertEqual(msgs.list.call_count, r.REPLY_SEARCH_PAGES)

    # 2026-12-27: 同じ会社の別の担当者が、件名を変えて返事をしていた
    def _same_company(self, svc, headers):
        msgs = svc.users.return_value.messages.return_value
        msgs.list.return_value.execute.return_value = {"messages": [{"id": "m1", "threadId": "other-thread"}]}
        msgs.get.return_value.execute.return_value = {"payload": {"headers": headers}}
        return msgs

    CO_CTX = {"to": "agent-a@sample-co.example.test", "subject": "Re: 物件資料のご依頼（新着物件：架空県見本市／見本線試験町／350万円）",  # public-ok: テスト用の架空アドレス
              "in_reply_to": "<original@sample-co.example.test>"}  # public-ok: テスト用の架空アドレス
    CO_DEAL = {"title": "新着物件：架空県見本市／見本線試験町／350万円", "price_man": 350}

    def test_other_staff_same_company_same_property_counts(self):
        svc = self.gmail()
        msgs = self._same_company(svc, [{"name": "From", "value": "<agent-b@sample-co.example.test>"},  # public-ok: テスト用の架空アドレス
                                        {"name": "Subject", "value": "RE: 見本市試験町の物件（350万円）の件"}])
        self.assertTrue(r.replied_elsewhere(svc, self.CO_CTX, NOW, "sample-thread", self.CO_DEAL))
        self.assertTrue(msgs.list.call_args.kwargs["q"].startswith("(from:sample-co.example.test OR to:sample-co.example.test) after:"))

    def test_our_sent_mail_to_same_company_counts(self):
        """こちらから同じ会社の別担当へ送った物も、この物件の話が進んでいる印として数える。"""
        svc = self.gmail()
        self._same_company(svc, [{"name": "From", "value": "<me@mail.example.test>"},  # public-ok: テスト用の架空アドレス
                                 {"name": "To", "value": "B <agent-b@sample-co.example.test>"},  # public-ok: テスト用の架空アドレス
                                 {"name": "Subject", "value": "【ご確認】見本市試験町の物件（350万円）の件"}])
        self.assertTrue(r.replied_elsewhere(svc, self.CO_CTX, NOW, "sample-thread", self.CO_DEAL))

    def test_same_company_other_property_is_not_counted(self):
        svc = self.gmail()
        for subject in ["RE: 別町の物件（520万円）の件", "見本市の物件（1350万円）のご案内", "350万円の新着のお知らせ"]:
            self._same_company(svc, [{"name": "From", "value": "<agent-b@sample-co.example.test>"},  # public-ok: テスト用の架空アドレス
                                     {"name": "Subject", "value": subject}])
            self.assertFalse(r.replied_elsewhere(svc, self.CO_CTX, NOW, "sample-thread", self.CO_DEAL), subject)

    def test_lookalike_domain_is_not_counted(self):
        """Gmail の検索の部分一致で別会社が混じっても、ドメインを見直して数えない。"""
        svc = self.gmail()
        for sender in ["<x@sample-co.example.test.other.test>", "<x@notsample-co.example.test>"]:  # public-ok: テスト用の架空アドレス
            self._same_company(svc, [{"name": "From", "value": sender},
                                     {"name": "Subject", "value": "RE: 見本市試験町の物件（350万円）の件"}])
            self.assertFalse(r.replied_elsewhere(svc, self.CO_CTX, NOW, "sample-thread", self.CO_DEAL), sender)

    def test_free_mail_keeps_exact_address_only(self):
        """フリーメールの宛先は会社のドメインとみなさず、同じアドレスからの返事だけ見る。"""
        svc = self.gmail()
        msgs = self._same_company(svc, [{"name": "From", "value": "<someone-else@gmail.com>"},  # public-ok: テスト用の架空アドレス
                                        {"name": "Subject", "value": "RE: 見本市試験町の物件（350万円）の件"}])
        ctx = {**self.CO_CTX, "to": "agent@gmail.com"}  # public-ok: テスト用の架空アドレス
        self.assertFalse(r.replied_elsewhere(svc, ctx, NOW, "sample-thread", self.CO_DEAL))
        self.assertTrue(msgs.list.call_args.kwargs["q"].startswith("from:agent@gmail.com after:"))  # public-ok: テスト用の架空アドレス

    def test_property_keys(self):
        price, grams = r.property_keys(self.CO_DEAL)
        self.assertEqual(price, "350万")
        self.assertIn("試験町", grams)
        self.assertFalse(any("県" in g or "物件" in g for g in grams))
        self.assertEqual(r.property_keys({"title": "x", "price_man": None}), ("", set()))

    def test_same_thread_only_still_drafts(self):
        svc = self.gmail()
        svc.users.return_value.messages.return_value.list.return_value.execute.return_value = {
            "messages": [{"id": "original", "threadId": "sample-thread"}]}
        ctx = {"to": "recipient@example.invalid", "subject": "Re: Sample inquiry", "in_reply_to": "<original@example.invalid>"}
        self.assertFalse(r.replied_elsewhere(svc, ctx, NOW, "sample-thread"))
        self.assertFalse(r.replied_elsewhere(svc, {**ctx, "to": ""}, NOW, "sample-thread"))
        svc.users.return_value.messages.return_value.get.assert_not_called()

    def test_existing_property_triage_does_not_create_again(self):
        sb = MagicMock()
        sb.table.return_value.select.return_value.eq.return_value.execute.return_value.data = [{"id": "sample"}]
        with patch.object(r.inquiry, "get_deal", return_value=deal()), patch.object(r.inquiry, "gmail_for_account") as gmail:
            self.assertFalse(r.create_draft(sb, deal(), self.cfg))
        gmail.assert_not_called()

    def test_no_candidates_no_slack(self):
        with patch("jarvis_action_keys.signing_key", return_value="sample"), patch("jarvis_property_gate_lib.post_slack") as post:
            self.assertEqual(r.report(MagicMock(), [], self.cfg), 0)
        post.assert_not_called()

class DailyLimitTest(unittest.TestCase):
    def setUp(self):
        self.cfg = r.policy()
        self.deals = [deal(8 + i, id=f"d{i}") for i in range(7)]  # d0 が最も新しい返事待ち

    def test_policy_default_is_five_and_rejects_bad_limit(self):
        self.assertEqual(self.cfg["dailyDraftLimit"], 5)
        for bad in [0, -1, "5", True]:
            with patch.object(r.Path, "read_text", return_value=r.json.dumps({**self.cfg, "dailyDraftLimit": bad})):
                with self.assertRaises(ValueError):
                    r.policy()

    def test_dry_run_counts_limit_and_deferred(self):
        sb = MagicMock()
        with patch.object(r, "fetch_deals", return_value=self.deals + [deal(inquiry_sent_at="oops", id="x")]), \
             patch.object(r, "create_draft") as draft:
            out = r.run(sb)
        self.assertEqual((out["draft_candidates"], out["daily_limit"], out["today_planned"], out["deferred"]), (7, 5, 5, 2))
        self.assertEqual(out["invalid_dates"], 1)
        draft.assert_not_called()
        sb.table.assert_not_called()

    def test_apply_picks_newest_five(self):
        created = []
        with patch.object(r, "fetch_deals", return_value=list(reversed(self.deals))), \
             patch.object(r, "create_draft", side_effect=lambda sb, d, cfg: created.append(d["id"]) or True), \
             patch.object(r, "report", return_value=0):
            out = r.run(MagicMock(), apply=True)
        self.assertEqual(created, ["d0", "d1", "d2", "d3", "d4"])
        self.assertEqual((out["created"], out["deferred"]), (5, 2))

    def test_reservations_today_use_the_limit(self):
        today = deal(summary_json={r.KEY: {"state": "ready", "reserved_at": NOW.isoformat()}}, id="t")
        old = deal(summary_json={r.KEY: {"state": "ready", "reserved_at": (NOW - timedelta(days=2)).isoformat()}}, id="o")
        created = []
        with patch.object(r, "fetch_deals", return_value=self.deals + [today] * 3 + [old]), \
             patch.object(r, "create_draft", side_effect=lambda sb, d, cfg: created.append(d["id"]) or True), \
             patch.object(r, "report", return_value=0):
            out = r.run(MagicMock(), apply=True)
        self.assertEqual(created, ["d0", "d1"])
        self.assertEqual((out["daily_used"], out["deferred"]), (3, 5))

    def test_skip_before_reservation_refills_but_failure_after_reservation_counts(self):
        reserved = {"summary_json": {r.KEY: {"reserved_at": NOW.isoformat()}}}
        def attempt(sb, d, cfg):
            if d["id"] == "d0":
                return False  # 予約前に除外（他レコードが同じ物件を予約済み等）
            if d["id"] == "d1":
                raise RuntimeError("draft_failed")  # 予約後の失敗
            return True
        with patch.object(r, "fetch_deals", return_value=self.deals), \
             patch.object(r, "create_draft", side_effect=attempt) as draft, \
             patch.object(r.inquiry, "get_deal", side_effect=lambda sb, i: {**deal(id=i), **(reserved if i == "d1" else {})}), \
             patch.object(r, "report", return_value=0):
            out = r.run(MagicMock(), apply=True)
        self.assertEqual([c.args[1]["id"] for c in draft.call_args_list], ["d0", "d1", "d2", "d3", "d4", "d5"])
        self.assertEqual((out["created"], out["errors"], out["deferred"]), (4, 1, 1))


    def test_ineligible_value_error_is_skip_not_error(self):
        def attempt(sb, d, cfg):
            if d["id"] == "d0":
                raise ValueError("thread_has_reply")
            return True
        with patch.object(r, "fetch_deals", return_value=self.deals), \
             patch.object(r, "create_draft", side_effect=attempt), \
             patch.object(r.inquiry, "get_deal", side_effect=lambda sb, i: deal(id=i)), \
             patch.object(r, "report", return_value=0):
            out = r.run(MagicMock(), apply=True)
        self.assertEqual((out["errors"], out["skipped"], out["created"]), (0, 1, 5))

class LoggingAndSkipTest(unittest.TestCase):
    def setUp(self):
        self.cfg = r.policy()

    def test_no_thread_is_its_own_kind_and_not_a_candidate(self):
        self.assertEqual(r.classify(deal(inquiry_thread_id=None), NOW, self.cfg), "no_thread")
        with patch.object(r, "fetch_deals", return_value=[deal(inquiry_thread_id=None), deal()]):
            out = r.run(MagicMock())
        self.assertEqual((out["no_thread"], out["draft_candidates"], out["today_planned"]), (1, 1, 1))

    def test_skips_do_not_count_as_errors_and_keep_the_limit(self):
        deals = [deal(id=f"d{i}", days=8 + i) for i in range(12)]
        def attempt(sb, d, cfg):
            if int(d["id"][1:]) % 2:
                raise r.Skip("thread_has_reply")
            return True
        with patch.object(r, "fetch_deals", return_value=deals), \
             patch.object(r, "create_draft", side_effect=attempt), \
             patch.object(r, "report", return_value=0):
            out = r.run(MagicMock(), apply=True)
        self.assertEqual((out["created"], out["skipped"], out["errors"]), (5, 4, 0))
        self.assertEqual(out["skip_reasons"], {"thread_has_reply": 4})

    def test_error_reason_has_stage_and_no_free_text(self):
        def attempt(sb, d, cfg):
            raise r.DraftError("gmail_draft_create", r.error_code(RuntimeError("to someone@example.invalid failed")), True)
        with patch.object(r, "fetch_deals", return_value=[deal()]), \
             patch.object(r, "create_draft", side_effect=attempt), \
             patch.object(r.inquiry, "get_deal", return_value=deal(summary_json={r.KEY: {"reserved_at": NOW.isoformat()}})), \
             patch.object(r, "report", return_value=0):
            out = r.run(MagicMock(), apply=True)
        self.assertEqual(out["error_reasons"], {"gmail_draft_create:RuntimeError": 1})
        self.assertEqual(r.error_code(ValueError("missing_thread")), "ValueError:missing_thread")
        self.assertEqual(r.error_code(SimpleNamespace(resp=SimpleNamespace(status=403))), "SimpleNamespace:403")


class ReconcileTest(unittest.TestCase):
    def _setup(self, drafts_in_thread=1, sent_ids=("original",)):
        cfg = r.policy()
        msg = r.MIMEText(cfg["body"], _charset="utf-8")
        long_id = "<" + "a" * 60 + "@mail.example.invalid>"
        msg["To"], msg["Subject"], msg["In-Reply-To"] = "recipient@example.invalid", "Re: Sample inquiry", long_id
        raw = base64.urlsafe_b64encode(msg.as_bytes()).decode()
        svc = MagicMock()
        msgs = [{"id": i, "labelIds": ["SENT"]} for i in sent_ids] + [{"id": f"m{i}", "labelIds": ["DRAFT"]} for i in range(drafts_in_thread)]
        svc.users.return_value.threads.return_value.get.return_value.execute.return_value = {"messages": msgs}
        svc.users.return_value.drafts.return_value.list.return_value.execute.return_value = {"drafts": [{"id": "dr0", "message": {"id": "m0"}}]}
        svc.users.return_value.drafts.return_value.get.return_value.execute.return_value = {"message": {"threadId": "sample-thread", "raw": raw}}
        meta = {"state": "creating", "thread_id": "sample-thread", "account": "estate", "to": "recipient@example.invalid",
                "subject": "Re: Sample inquiry", "in_reply_to": long_id, "message_ids": ["original"]}
        sb = MagicMock()
        sb.table.return_value.select.return_value.eq.return_value.execute.return_value.data = [{"id": "t1", "status": "pending", "payload": {r.KEY: meta}}]
        d = deal(summary_json={r.KEY: {"state": "creating", "triage_id": "t1", "reserved_at": NOW.isoformat()}})
        return svc, sb, d

    def test_dry_run_finds_ready_without_writing(self):
        svc, sb, d = self._setup()
        with patch.object(r, "fetch_deals", return_value=[d]), patch.object(r.inquiry, "gmail_for_account", return_value=svc), \
             patch.object(r, "record_ready") as rec:
            out = r.reconcile(sb)
        self.assertEqual((out["creating"], out["ready"], out["recorded"]), (1, 1, 0))
        rec.assert_not_called()
        svc.users.return_value.drafts.return_value.send.assert_not_called()

    def test_apply_records_and_never_sends(self):
        svc, sb, d = self._setup()
        with patch.object(r, "fetch_deals", return_value=[d]), patch.object(r.inquiry, "gmail_for_account", return_value=svc), \
             patch.object(r, "record_ready") as rec:
            out = r.reconcile(sb, apply=True)
        self.assertEqual(out["recorded"], 1)
        self.assertEqual(rec.call_args.args[5], "dr0")
        svc.users.return_value.drafts.return_value.send.assert_not_called()

    def test_new_reply_or_extra_draft_is_left_for_people(self):
        for kw, code in [({"sent_ids": ("original", "reply")}, "thread_changed"), ({"drafts_in_thread": 2}, "drafts_in_thread_2")]:
            svc, sb, d = self._setup(**kw)
            with patch.object(r, "fetch_deals", return_value=[d]), patch.object(r.inquiry, "gmail_for_account", return_value=svc), \
                 patch.object(r, "record_ready") as rec:
                out = r.reconcile(sb, apply=True)
            self.assertEqual(out["skipped"], {code: 1})
            rec.assert_not_called()


class ReportTest(unittest.TestCase):
    def setUp(self):
        self.cfg = r.policy()

    def test_reports_individual_signed_buttons_and_does_not_repeat(self):
        d = deal(summary_json={r.KEY: {"state": "ready", "triage_id": "inquiry-reminder-sample"}})
        row = {"id": "inquiry-reminder-sample", "status": "pending", "subject": "Sample inquiry",
               "payload": {r.KEY: {"state": "ready"}}}
        sb = MagicMock()
        sb.table.return_value.select.return_value.eq.return_value.execute.return_value.data = [row]
        sb.table.return_value.update.return_value.eq.return_value.eq.return_value.filter.return_value.execute.return_value.data = [{"id": row["id"]}]
        with patch("jarvis_action_keys.signing_key", return_value="sample"), \
             patch("jarvis_mail_action_slack_post.ma_url", return_value="https://example.invalid/approve"), \
             patch("jarvis_property_gate_lib.post_slack", return_value={"ok": True}) as post:
            self.assertEqual(r.report(sb, [d], self.cfg), 1)
            self.assertEqual(post.call_args.args[0], "report")
            self.assertIn("1件", post.call_args.args[1])
            buttons = post.call_args.kwargs["blocks"][-1]["elements"]
            self.assertEqual(len(buttons), 1)
            self.assertIn("了承", buttons[0]["text"]["text"])
            row["payload"][r.KEY]["report_started_at"] = NOW.isoformat()
            self.assertEqual(r.report(sb, [d], self.cfg), 0)
            self.assertEqual(post.call_count, 1)

    def test_pass_candidate_is_only_one_line_and_no_status_write(self):
        d = deal(summary_json={r.KEY: {"state": "sent", "sent_at": (NOW-timedelta(days=8)).isoformat()}})
        with patch.object(r.inquiry, "account_for_deal_with_sb", return_value="estate"), \
             patch.object(r.inquiry, "gmail_for_account"), patch.object(r, "reply_context"), \
             patch.object(r, "cas_follow") as cas, patch("jarvis_action_keys.signing_key", return_value="sample"), \
             patch("jarvis_property_gate_lib.post_slack", return_value={"ok": True}) as post:
            self.assertEqual(r.report(MagicMock(), [d], self.cfg), 0)
        self.assertIn("見送り候補 1件", post.call_args.args[1])
        self.assertNotIn("催促候補 0件", post.call_args.args[1])
        self.assertIn("pass_report_started_at", cas.call_args.args[2])
        self.assertEqual(len(post.call_args.kwargs["blocks"]), 1)

    def test_report_claim_lost_does_not_post_zero_cards(self):
        d = deal(summary_json={r.KEY: {"state": "ready", "triage_id": "sample"}})
        sb = MagicMock()
        sb.table.return_value.select.return_value.eq.return_value.execute.return_value.data = [
            {"id": "sample", "status": "pending", "payload": {r.KEY: {"state": "ready"}}}]
        sb.table.return_value.update.return_value.eq.return_value.eq.return_value.filter.return_value.execute.return_value.data = []
        with patch("jarvis_action_keys.signing_key", return_value="sample"), patch("jarvis_property_gate_lib.post_slack") as post:
            self.assertEqual(r.report(sb, [d], self.cfg), 0)
        post.assert_not_called()


if __name__ == "__main__":
    unittest.main()
