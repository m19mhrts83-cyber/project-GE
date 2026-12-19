"""jarvis_cloud_gmail_send の返信下書き・下書き送信（モックの Gmail service。宛先・本文は架空）。"""

from __future__ import annotations

import base64
import contextlib
import email
import io
import sys
import tempfile
import unittest
from email.header import decode_header, make_header
from pathlib import Path
from unittest.mock import patch

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "scripts"))

import jarvis_cloud_gmail_send as g  # noqa: E402

SENDER = "owner@example.com"
ORIG = {
    "id": "msg123",
    "threadId": "thr456",
    "payload": {
        "headers": [
            {"name": "From", "value": "Partner <partner@example.net>"},
            {"name": "To", "value": SENDER},
            {"name": "Subject", "value": "見積もりの件"},
            {"name": "Message-ID", "value": "<orig-1@example.net>"},
            {"name": "References", "value": "<root-0@example.net>"},
        ]
    },
}


class _Call:
    def __init__(self, result):
        self._result = result

    def execute(self):
        return self._result


class FakeGmail:
    """users() 以下の呼び出しを記録する。"""

    def __init__(self, *, sender=SENDER, listed=None, original=ORIG, draft=None):
        self.sender = sender
        self.listed = [{"id": "msg123"}] if listed is None else listed
        self.original = original
        self.draft = draft
        self.calls: list[tuple[str, dict]] = []

    # chain
    def users(self):
        return self

    def messages(self):
        return _Messages(self)

    def drafts(self):
        return _Drafts(self)

    def getProfile(self, **kw):
        self.calls.append(("getProfile", kw))
        return _Call({"emailAddress": self.sender})

    def names(self):
        return [c[0] for c in self.calls]


class _Messages:
    def __init__(self, fake):
        self.f = fake

    def list(self, **kw):
        self.f.calls.append(("messages.list", kw))
        return _Call({"messages": self.f.listed})

    def get(self, **kw):
        self.f.calls.append(("messages.get", kw))
        return _Call(self.f.original)

    def send(self, **kw):
        self.f.calls.append(("messages.send", kw))
        return _Call({"id": "sent1", "threadId": "thr456"})


class _Drafts:
    def __init__(self, fake):
        self.f = fake

    def create(self, **kw):
        self.f.calls.append(("drafts.create", kw))
        return _Call({"id": "r-99", "message": {"id": "dm1", "threadId": kw["body"]["message"].get("threadId")}})

    def get(self, **kw):
        self.f.calls.append(("drafts.get", kw))
        return _Call(self.f.draft)

    def send(self, **kw):
        self.f.calls.append(("drafts.send", kw))
        return _Call({"id": "sent2", "threadId": "thr456"})


def run(argv, fake):
    out, err = io.StringIO(), io.StringIO()
    with patch.object(g, "materialize_account_creds", return_value=(Path("c"), Path("t"))), patch.object(
        g, "materialize_creds", return_value=(Path("c"), Path("t"))
    ), patch.object(g, "build_service", return_value=fake), contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = g.main(argv)
    return code, out.getvalue(), err.getvalue()


def decode_raw(raw: str) -> email.message.Message:
    return email.message_from_bytes(base64.urlsafe_b64decode(raw))


class ReplyDraftTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.body = Path(self.tmp.name) / "body.txt"
        self.body.write_text("ご連絡ありがとうございます。\n", encoding="utf-8")

    def tearDown(self):
        self.tmp.cleanup()

    def test_draft_by_message_id_sets_thread_and_headers(self):
        fake = FakeGmail()
        code, out, _ = run(
            ["--account", "estate", "--reply-to-message", "msg123", "--body-file", str(self.body), "--draft"], fake
        )
        self.assertEqual(code, 0)
        self.assertNotIn("messages.send", fake.names())
        self.assertNotIn("drafts.send", fake.names())
        get = dict(fake.calls)["messages.get"]
        self.assertEqual(get["id"], "msg123")
        body = dict(fake.calls)["drafts.create"]["body"]["message"]
        self.assertEqual(body["threadId"], "thr456")
        m = decode_raw(body["raw"])
        self.assertEqual(m["In-Reply-To"], "<orig-1@example.net>")
        self.assertEqual(m["References"], "<root-0@example.net> <orig-1@example.net>")
        self.assertEqual(str(make_header(decode_header(m["Subject"]))), "Re: 見積もりの件")
        self.assertIn("partner@example.net", m["To"])
        self.assertIn('"draft_id": "r-99"', out)
        self.assertIn("#drafts?compose=dm1", out)

    def test_rfc822_message_id_is_searched(self):
        fake = FakeGmail()
        run(["--account", "m19m", "--reply-to-message", "<orig-1@example.net>", "--body-file", str(self.body), "--draft"], fake)
        self.assertEqual(dict(fake.calls)["messages.list"]["q"], "rfc822msgid:orig-1@example.net")

    def test_search_must_match_exactly_one(self):
        fake = FakeGmail(listed=[{"id": "a"}, {"id": "b"}])
        with self.assertRaises(SystemExit):
            run(["--account", "estate", "--reply-search", "from:x", "--body-file", str(self.body), "--draft"], fake)
        self.assertNotIn("drafts.create", fake.names())
        fake = FakeGmail(listed=[])
        with self.assertRaises(SystemExit):
            run(["--account", "estate", "--reply-search", "from:x", "--body-file", str(self.body), "--draft"], fake)

    def test_re_not_doubled(self):
        self.assertEqual(g.reply_subject("Re: 件名"), "Re: 件名")
        self.assertEqual(g.reply_subject("RE：件名"), "RE：件名")
        self.assertEqual(g.reply_subject("件名"), "Re: 件名")

    def test_japanese_display_name_keeps_address_plain(self):
        raw = g.build_raw('"山田 太郎" <partner@example.net>, b@example.org', "件名", "本文")
        to = decode_raw(raw)["To"]
        self.assertIn("<partner@example.net>", to)
        self.assertIn("b@example.org", to)
        self.assertTrue(to.isascii())
        self.assertIn("山田 太郎", str(make_header(decode_header(to))))

    def test_dry_run_creates_nothing(self):
        fake = FakeGmail()
        code, out, _ = run(
            ["--account", "estate", "--reply-to-message", "msg123", "--body-file", str(self.body), "--draft", "--dry-run"],
            fake,
        )
        self.assertEqual(code, 0)
        self.assertNotIn("drafts.create", fake.names())
        self.assertIn('"dry_run": true', out)

    def test_noreply_original_is_refused(self):
        orig = {**ORIG, "payload": {"headers": [*ORIG["payload"]["headers"][1:], {"name": "From", "value": "no-reply@example.net"}]}}
        fake = FakeGmail(original=orig)
        with self.assertRaises(SystemExit):
            run(["--account", "estate", "--reply-to-message", "msg123", "--body-file", str(self.body), "--draft"], fake)
        self.assertNotIn("drafts.create", fake.names())

    def test_admin_token_is_refused(self):
        fake = FakeGmail(sender="admin" + g.ADMIN_DOMAIN)
        with self.assertRaises(SystemExit):
            run(["--account", "estate", "--reply-to-message", "msg123", "--body-file", str(self.body), "--draft"], fake)
        self.assertNotIn("drafts.create", fake.names())

    def test_reply_needs_account_and_no_confirm(self):
        fake = FakeGmail()
        with self.assertRaises(SystemExit):
            run(["--reply-to-message", "msg123", "--body-file", str(self.body), "--draft"], fake)
        with self.assertRaises(SystemExit):
            run(
                ["--account", "estate", "--reply-to-message", "msg123", "--body-file", str(self.body), "--draft", "--i-confirm-send"],
                fake,
            )
        self.assertEqual(fake.calls, [])


DRAFT = {
    "id": "r-99",
    "message": {
        "id": "dm1",
        "threadId": "thr456",
        "snippet": "ご連絡ありがとうございます。",
        "payload": {"headers": [{"name": "To", "value": "partner@example.net"}, {"name": "Subject", "value": "Re: 件"}]},
    },
}


class SendDraftTest(unittest.TestCase):
    def test_without_confirm_does_not_send(self):
        fake = FakeGmail(draft=DRAFT)
        code, out, _ = run(["--account", "estate", "--send-draft", "r-99"], fake)
        self.assertEqual(code, 0)
        self.assertNotIn("drafts.send", fake.names())
        self.assertIn('"sent": false', out)

    def test_with_confirm_sends_that_draft(self):
        fake = FakeGmail(draft=DRAFT)
        code, out, _ = run(["--account", "estate", "--send-draft", "r-99", "--i-confirm-send"], fake)
        self.assertEqual(code, 0)
        self.assertEqual(dict(fake.calls)["drafts.send"]["body"], {"id": "r-99"})
        self.assertIn('"sent": true', out)

    def test_dry_run_with_confirm_does_not_send(self):
        fake = FakeGmail(draft=DRAFT)
        run(["--account", "estate", "--send-draft", "r-99", "--i-confirm-send", "--dry-run"], fake)
        self.assertNotIn("drafts.send", fake.names())

    def test_noreply_draft_is_refused(self):
        d = {**DRAFT, "message": {**DRAFT["message"], "payload": {"headers": [{"name": "To", "value": "noreply@example.net"}]}}}
        fake = FakeGmail(draft=d)
        with self.assertRaises(SystemExit):
            run(["--account", "estate", "--send-draft", "r-99", "--i-confirm-send"], fake)
        self.assertNotIn("drafts.send", fake.names())

    def test_send_draft_needs_account(self):
        with self.assertRaises(SystemExit):
            run(["--send-draft", "r-99", "--i-confirm-send"], FakeGmail(draft=DRAFT))


class LegacySendTest(unittest.TestCase):
    def test_default_does_not_send(self):
        with tempfile.TemporaryDirectory() as d:
            body = Path(d) / "b.txt"
            body.write_text("x", encoding="utf-8")
            fake = FakeGmail()
            run(["--to", "partner@example.net", "--subject", "s", "--body-file", str(body)], fake)
            self.assertNotIn("messages.send", fake.names())
            fake = FakeGmail(sender="admin" + g.ADMIN_DOMAIN)
            with self.assertRaises(SystemExit):
                run(["--to", "partner@example.net", "--subject", "s", "--body-file", str(body), "--i-confirm-send"], fake)
            self.assertNotIn("messages.send", fake.names())


if __name__ == "__main__":
    unittest.main()
