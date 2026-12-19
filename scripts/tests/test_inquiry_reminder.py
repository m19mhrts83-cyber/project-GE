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

    def gmail(self, inbound=False):
        svc = MagicMock()
        headers = [{"name": "From", "value": "self@example.invalid"},
                   {"name": "To", "value": "recipient@example.invalid"},
                   {"name": "Subject", "value": "Sample inquiry"},
                   {"name": "Message-ID", "value": "<original@example.invalid>"}]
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
