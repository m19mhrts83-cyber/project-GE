"""114/511: 自分の問合せの受付控えを再問合せの候補にしない（2026-12-27）。通信なし・見本の値だけ。"""
from __future__ import annotations

import os
import sys
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import jarvis_inquiry_reminder as reminder  # noqa: E402
import jarvis_kurashift_mail_not_listing as nl  # noqa: E402
import jarvis_property_gate_114 as gate  # noqa: E402
import jarvis_property_gate_lib as lib  # noqa: E402

AUTO = (
    "※このメールは見本不動産ホームページよりお問い合せを頂きましたお客様へ\n"
    "確認のためシステムから送信している自動配信メールです。\n"
    "この度はお問い合わせをいただき誠にありがとうございます。\n"
    "▼以下の《お問い合せ内容》を当社担当へ送信いたしましたので内容のご確認をお願いします。\n"
)
PORTAL = (
    "以下の内容でお問合せを受け付けました。\n【お問合せ内容】\n"
    "所在地　　　：愛知県見本市見本町1-2\n販売価格　　：480万円\n"
)
OFF = {nl.RECEIPT_GUARD_DISABLE_ENV: "1"}


def deal(title="【見本不動産】お問い合わせ内容のご確認", snippet=AUTO, did="d1", **sj):
    return {"id": did, "title": title, "status": "viewing", "inquiry_status": "none", "price_man": 480.0,
            "summary_json": {"from": "見本不動産 <info@mihon.example>", "snippet": snippet,
                             "research_source": "orca", **sj}}


class Query:
    def __init__(self, data):
        self.data = data

    def __getattr__(self, _):
        return lambda *a, **k: self

    def execute(self):
        return self


class SB:
    def __init__(self, ledger=(), deals=()):
        self.ledger, self.deals = list(ledger), list(deals)

    def table(self, name):
        return Query(self.ledger if name == "comm_items" else self.deals)


def ledger_row(body=PORTAL, addr="noreply@mihon.example", **kw):
    return {"subject": "お問合せを受け付けました", "body_text": body,
            "source_ref": {"from_email": addr}, **kw}


LISTING = deal("物件のご紹介", "所在地：愛知県見本市見本町1-2\n価格：480万円", location="")


def ledger_reason(sb, **kw):
    return lib.ledger_receipt_reason(sb, LISTING, location="愛知県見本市見本町1-2", **kw)


class DetectTest(unittest.TestCase):
    def test_missed_wording_is_detected(self):
        self.assertFalse(nl.is_own_form_receipt(deal()["title"], AUTO))  # 元の版の見落とし
        self.assertTrue(nl.is_form_receipt(deal()["title"], AUTO))

    def test_human_replies_and_listings_are_not(self):
        for subject, body in (
            ("Re: 物件の件", "お問い合わせありがとうございます。下記の物件はいかがでしょうか。\n価格：980万円"),
            ("物件資料送付の件", "お問い合わせをいただきありがとうございます。物件の資料をお送りいたします。\n受付番号：1"),
            ("物件のご紹介", "所在地：愛知県見本市見本町1-2\n価格：480万円"),
            ("Re: ご相談", "お問い合わせありがとうございます。担当の見本です。\n> 以下の内容で受け付けました"),
        ):
            self.assertFalse(nl.is_form_receipt(subject, body), subject)


class LaneTest(unittest.TestCase):
    def test_orca_receipt_goes_to_c_with_reason(self):
        lane = lib.classify_lane(deal())
        self.assertEqual((lane["lane"], lane["reason_code"]), ("C", lib.RECEIPT_CODE))
        self.assertIn("再問合せしない", lane["reason"])
        self.assertIn("受付控えあり・再問合せしない 1", lib.format_c_digest([(deal(), lane)]))

    def test_kill_switch_and_owner_requeue_restore_b(self):
        with mock.patch.dict(os.environ, OFF):
            self.assertEqual(lib.classify_lane(deal())["lane"], "B")
        self.assertEqual(lib.classify_lane(deal(owner_requeue=True))["lane"], "B")

    def test_enqueue_is_stopped(self):
        with mock.patch("jarvis_kurashift_re_inquiry_rules.inquiry_send_stop_reason", return_value=""):
            r = lib.enqueue_inquiry_job(SB(), deal(), source="t", dry_run=True)
            self.assertEqual(r["skipped"], lib.RECEIPT_CODE)
            r = lib.enqueue_inquiry_job(SB(), deal(owner_requeue=True), source="t", dry_run=True)
            self.assertTrue(r.get("dry_run"))

    def test_card_is_not_posted_when_ledger_has_receipt(self):
        pre = {"facts": {"location": {"value": "愛知県見本市見本町1-2"}}, "price_man": 480.0}
        with mock.patch.object(gate, "heal_handoff_status", return_value=None), \
                mock.patch("jarvis_property_gate_precheck.run_precheck", return_value=pre), \
                mock.patch.object(gate, "post_slack") as post:
            r = gate.process_deal(SB([ledger_row()]), LISTING, st={"deals": {}}, post=True, dry_run=True,
                                  force=False, run_a511=False)
        post.assert_not_called()
        self.assertEqual((r["lane"], r["reason_code"]), ("C", lib.RECEIPT_CODE))


class LedgerTest(unittest.TestCase):
    def test_same_company_and_property(self):
        self.assertIn("やり取り台帳", ledger_reason(SB([ledger_row()])))
        other = {"id": "d2", "title": "お問合せを受け付けました",
                 "mail_from": "info@mihon.example", "snippet": PORTAL}
        self.assertIn("取込済みメール", ledger_reason(SB(deals=[other])))

    def test_117_row_without_sender_matches_by_listing_url(self):
        d = {"id": "d9", "title": "[117調査] 見本", "price_man": 480.0,
             "summary_json": {"listing_url": "https://www.mihon.example/s_1/index.html"}}
        body = "以下の内容でお問合せを受け付けました。\n物件URL：https://mihon.example/{}/index.html"
        self.assertTrue(lib.ledger_receipt_reason(SB([ledger_row(body.format("s_1"))]), d))
        self.assertEqual(lib.ledger_receipt_reason(SB([ledger_row(body.format("s_12"))]), d), "")

    def test_not_matched(self):
        for row in (
            ledger_row(addr="x@other.example"),  # 別の会社
            ledger_row(PORTAL.replace("480万円", "900万円")),  # 価格が違う
            ledger_row(PORTAL.replace("見本町1-2", "見本町7-1")),  # 番地が違う
            ledger_row(AUTO),  # 会社だけ同じ（物件が書かれていない）
        ):
            self.assertEqual(ledger_reason(SB([row])), "")
        with mock.patch.dict(os.environ, OFF):
            self.assertEqual(ledger_reason(SB([ledger_row()])), "")


class PendingTest(unittest.TestCase):
    def test_reconcile_drops_and_restores(self):
        st = {"deals": {"d1": {"lane": "B", "b_card_posted_at": "2026-12-01T00:00:00+00:00"}}}
        sb = SB(deals=[deal()])
        cleaned, dm = lib.reconcile_pending(sb, st)
        self.assertEqual(cleaned["receipt"], 1)
        self.assertNotIn("decision", st["deals"]["d1"])
        self.assertEqual(lib.pending_b_items(sb, st, deal_map=dm), [])
        self.assertIn("受付控えあり", lib.format_reminder([], cleaned=cleaned))
        self.assertEqual(lib.reconcile_pending(sb, st)[0]["receipt"], 0)  # 2回目は数えない
        with mock.patch.dict(os.environ, OFF):
            _, dm = lib.reconcile_pending(sb, st)
            self.assertNotIn("cleaned_at", st["deals"]["d1"])
            self.assertEqual(len(lib.pending_b_items(sb, st, deal_map=dm)), 1)

    def test_511_reminder_skips_receipt(self):
        cfg = reminder.policy()
        sent = (datetime.now(timezone.utc) - timedelta(days=cfg["waitDays"] + 1)).isoformat()
        d = {**deal(), "inquiry_status": "awaiting_reply", "inquiry_sent_at": sent, "inquiry_thread_id": "t"}
        now = datetime.now(timezone.utc)
        self.assertEqual(reminder.classify(d, now, cfg), "receipt")
        with mock.patch.dict(os.environ, OFF):
            self.assertEqual(reminder.classify(d, now, cfg), "candidate")


if __name__ == "__main__":
    unittest.main()
