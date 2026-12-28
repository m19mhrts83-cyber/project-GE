"""業者の返信の取込の穴（アイテム740 PR1）。見本データだけ（架空のドメイン・地名）。DB・Gmail には触らない。"""
import io
import re
import sys
import unittest
from contextlib import redirect_stdout
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

SCRIPTS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SCRIPTS))

import jarvis_kurashift_property_mail_match as pmm  # noqa: E402
import jarvis_kurashift_re_cleanup as cleanup  # noqa: E402
import jarvis_kurashift_re_inquiry as inq  # noqa: E402
from jarvis_kurashift_re_reply_shape import is_vendor_reply  # noqa: E402

NOW = datetime(2030, 2, 1, tzinfo=timezone.utc)
# 宛名の決まりは本物の姓で書かれているので、テストの間だけ架空の宛名に置き換える
_HEAD = mock.patch("jarvis_kurashift_re_inquiry_channel._ADDRESSED_TO_SELF_HEAD", re.compile(r"架空様"))
setUpModule = _HEAD.start
tearDownModule = _HEAD.stop

THANKS = "架空様\nみほん市の物件へのお問い合わせをいただきありがとうございます。担当の見本です。"


def _row(title="見本不動産です", snippet=THANKS, **kw):
    sj = {"from": "担当 <tanto@agent-a.example.jp>", "snippet": snippet}
    sj.update(kw.pop("sj", {}))
    row = {
        "id": "d1", "title": title, "area": None, "source": "mail_estate", "status": "info",
        "match_score": 0.5, "updated_at": "2030-01-31T00:00:00+00:00", "summary_json": sj,
    }
    row.update(kw)
    return row


class ShapeTest(unittest.TestCase):
    def test_form_reply_without_re_or_price(self):
        self.assertTrue(is_vendor_reply(_row()))

    def test_re_subject_and_in_reply_to(self):
        self.assertTrue(is_vendor_reply(_row("Re: 新しいメッセージ", "本文")))
        self.assertTrue(is_vendor_reply(_row("資料送付", "本文", sj={"in_reply_to": True})))

    def test_newsletter_addressed_to_me_is_not_reply(self):
        self.assertFalse(is_vendor_reply(_row("新着物件", "架空様\n今週の新着です。お問い合わせはこちら。")))

    def test_portal_self_intro_and_grok_are_not_reply(self):
        self.assertFalse(is_vendor_reply(_row(sj={"from": "x <no-reply@mail.rakumachi.jp>"})))
        self.assertFalse(is_vendor_reply(_row("[KURASHIFT問合せ依頼] 見本")))
        self.assertFalse(is_vendor_reply(_row(sj={"kamiooya_intro": True})))
        self.assertFalse(is_vendor_reply(_row(source="mail_grok")))

    def test_rental_and_loan_threads_are_not_purchase_reply(self):
        for t in ("RE: 101号室 募集継続のご案内", "Re: 空室対策のご相談", "RE: 融資の件"):
            self.assertFalse(is_vendor_reply(_row(t)))


class CleanupTest(unittest.TestCase):
    def reason(self, **kw):
        return cleanup.check_cleanup_reason(_row(**kw), NOW)[0]

    def test_reply_is_not_dropped_by_score_or_area(self):
        self.assertIsNone(self.reason())
        self.assertIsNone(self.reason(match_score=None))

    def test_same_row_without_reply_shape_is_still_dropped(self):
        self.assertEqual(self.reason(snippet="新着です"), "out_of_area")
        self.assertEqual(self.reason(title="愛知の物件", snippet="新着です"), "low_score")

    def test_stale_and_closed_reply_is_still_dropped(self):
        self.assertEqual(self.reason(updated_at="2029-12-01T00:00:00+00:00"), "stale_30d")
        self.assertEqual(self.reason(title="※受付終了※ 見本"), "uketsuke_shuryo")


def _gmail_list(messages):
    svc = mock.MagicMock()
    api = svc.users.return_value.messages.return_value
    api.list.return_value.execute.return_value = {"messages": [{"id": m["id"]} for m in messages]}
    by_id = {m["id"]: m for m in messages}
    api.get.side_effect = lambda userId, id, format: SimpleNamespace(execute=lambda: by_id[id])
    return svc


def _mail(mid, subject, body):
    import base64

    return {"id": mid, "threadId": f"t-{mid}", "labelIds": [], "payload": {
        "mimeType": "text/plain",
        "headers": [{"name": "Subject", "value": subject}, {"name": "From", "value": "a <tanto@agent-a.example.jp>"}],
        "body": {"data": base64.urlsafe_b64encode(body.encode()).decode()}}}


class IngestTest(unittest.TestCase):
    def fetch(self, *mails):
        with mock.patch.object(pmm, "gmail_service", return_value=_gmail_list(mails)):
            return pmm.fetch_account("t", "mail_estate", days=1, limit=10, criteria_blob="",
                                     partner_emails=set(), partner_domains=set(), partner_names={})

    def test_low_score_reply_is_kept_and_marked(self):
        keep, passed = self.fetch(_mail("m1", "見本不動産です", THANKS))
        self.assertEqual((len(keep), len(passed)), (1, 0))
        self.assertEqual(keep[0]["status"], "info")
        self.assertTrue(keep[0]["summary_json"]["vendor_reply"])
        self.assertEqual(keep[0]["summary_json"]["gmail_thread_id"], "t-m1")

    def test_low_score_notice_is_still_passed(self):
        keep, passed = self.fetch(_mail("m2", "お知らせ", "今週の案内です"))
        self.assertEqual((len(keep), len(passed)), (0, 1))
        self.assertEqual(passed[0]["status"], "passed")
        self.assertEqual(passed[0]["summary_json"]["auto_pass_reason"], "low_score")
        self.assertNotIn("vendor_reply", passed[0]["summary_json"])


class NotFound(Exception):
    resp = SimpleNamespace(status=404)


class PollTest(unittest.TestCase):
    def test_targets_are_paged_to_the_end(self):
        calls = []

        class Q:
            def __getattr__(self, name):
                def f(*a):
                    calls.append((name, a))
                    return self
                return f

            def execute(self):
                start = [a for n, a in calls if n == "range"][-1][0]
                n = 2 if start == 0 else 1
                return SimpleNamespace(data=[{"id": f"d{start + i}"} for i in range(n)])

        with mock.patch.object(inq, "POLL_PAGE", 2):
            rows = inq.poll_target_deals(SimpleNamespace(table=lambda _: Q()))
        self.assertEqual([r["id"] for r in rows], ["d0", "d1", "d2"])
        cond = next(a[0] for n, a in calls if n == "or_")
        want = "in.(awaiting_reply,has_reply,sending,sent)"
        self.assertEqual(cond, f"inquiry_status.{want},summary_json->>inquiry_status.{want}")  # JSON 側だけの行も拾う
        self.assertIn(("order", ("id",)), calls)

    def poll(self, boxes):
        """boxes: 箱の名前 → 返すスレッド（例外も可）"""
        def service(acct):
            svc = mock.MagicMock()
            ex = svc.users.return_value.threads.return_value.get.return_value.execute
            v = boxes[acct]
            ex.side_effect = v if isinstance(v, Exception) else None
            ex.return_value = v
            return svc

        deal = {"id": "d1", "inquiry_status": "awaiting_reply", "inquiry_thread_id": "t1", "summary_json": {}}
        with mock.patch.object(inq, "poll_target_deals", return_value=[deal]), \
                mock.patch.object(inq, "account_for_deal_with_sb", return_value="estate"), \
                mock.patch.object(inq, "list_messages", return_value=[]), \
                mock.patch.object(inq, "gmail_for_account", side_effect=service), \
                redirect_stdout(io.StringIO()):
            return inq.poll_replies(None, dry_run=True)

    def test_missing_thread_is_read_from_the_other_box(self):
        r = self.poll({"estate": NotFound(), "admin": {"messages": []}})
        self.assertEqual((r["scanned_threads"], r["failed_threads"]), (1, 0))

    def test_pdf_is_read_from_the_box_that_worked(self):
        import jarvis_kurashift_re_deal_pdf_fetch as pdf

        used = []
        svc = mock.MagicMock()
        svc.users.return_value.threads.return_value.get.return_value.execute.return_value = {"messages": []}
        with mock.patch.object(pdf, "gmail_for_account", side_effect=lambda a: used.append(a) or svc), \
                mock.patch.object(pdf, "account_for_deal_with_sb", return_value="estate"), \
                mock.patch.object(pdf, "existing_keys", return_value=set()):
            d = {"id": "d1", "inquiry_thread_id": "t1", "summary_json": {}}
            pdf.fetch_pdfs_for_deal(None, d, account="admin")
            pdf.fetch_pdfs_for_deal(None, d)
        self.assertEqual(used, ["admin", "estate"])

    def test_poll_hands_the_working_box_to_pdf_fetch(self):
        mail = _mail("m9", "Re: 見本", "本文")
        svc = {"estate": mock.MagicMock(), "admin": mock.MagicMock()}
        for a, v in (("estate", NotFound()), ("admin", {"messages": [mail]})):
            ex = svc[a].users.return_value.threads.return_value.get.return_value.execute
            ex.side_effect, ex.return_value = (v, None) if isinstance(v, Exception) else (None, v)
        deal = {"id": "d1", "inquiry_status": "awaiting_reply", "inquiry_thread_id": "t1", "summary_json": {}}
        fetch = mock.Mock(return_value={"saved": 0})
        module = SimpleNamespace(fetch_pdfs_for_deal=fetch)
        spec = SimpleNamespace(loader=SimpleNamespace(exec_module=lambda m: None))
        with mock.patch.object(inq, "poll_target_deals", return_value=[deal]), \
                mock.patch.object(inq, "account_for_deal_with_sb", return_value="estate"), \
                mock.patch.object(inq, "list_messages", return_value=[]), \
                mock.patch.object(inq, "gmail_for_account", side_effect=svc.get), \
                mock.patch.object(inq, "insert_message", return_value="ok"), \
                mock.patch.object(inq, "get_deal", return_value=deal), \
                mock.patch.object(inq, "update_inquiry"), \
                mock.patch.dict(sys.modules, {
                    "jarvis_deal_stage": mock.Mock(), "jarvis_kurashift_deal_events": mock.Mock(),
                    "jarvis_kurashift_re_reply_extract": mock.Mock()}), \
                mock.patch("importlib.util.spec_from_file_location", return_value=spec), \
                mock.patch("importlib.util.module_from_spec", return_value=module), \
                redirect_stdout(io.StringIO()):
            inq.poll_replies(None)
        self.assertEqual(fetch.call_args.kwargs["account"], "admin")

    def test_missing_in_both_boxes_is_counted(self):
        self.assertEqual(self.poll({"estate": NotFound(), "admin": NotFound()})["failed_threads"], 1)

    def test_other_errors_do_not_switch_box(self):
        self.assertEqual(self.poll({"estate": RuntimeError("x"), "admin": {"messages": []}})["failed_threads"], 1)


if __name__ == "__main__":
    unittest.main()
