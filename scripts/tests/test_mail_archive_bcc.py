"""控え先の追加・重複回避。ネットワークは使わない。"""
import base64
import email
import sys
import unittest
from email.message import Message
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from jarvis_mail_archive import apply_archive_bcc, assert_archive_bcc
from gmail_archive_bcc import DEFAULT_ARCHIVE_BCC, DEFAULT_SOURCE_ACCOUNTS
import jarvis_cloud_gmail_send as cloud

ESTATE = next(x for x in DEFAULT_SOURCE_ACCOUNTS if 'estate' in x)

class ArchiveTest(unittest.TestCase):
    def test_add_once_and_preserve_bcc(self):
        msg = Message()
        msg['To'] = 'recipient@example.com'
        msg['Bcc'] = 'Other <other@example.com>'
        self.assertTrue(apply_archive_bcc(msg, ESTATE))
        self.assertEqual(msg['Bcc'], 'Other <other@example.com>, ' + DEFAULT_ARCHIVE_BCC)
        self.assertFalse(apply_archive_bcc(msg, ESTATE))
        self.assertEqual(len(msg.get_all('Bcc')), 1)

    def test_all_headers_case_and_display_name(self):
        for header in ('To', 'Cc', 'Bcc'):
            with self.subTest(header=header):
                msg = Message()
                msg[header] = 'Archive <' + DEFAULT_ARCHIVE_BCC.upper() + '>'
                self.assertFalse(apply_archive_bcc(msg, 'Estate <' + ESTATE.upper() + '>'))
                self.assertEqual(len(msg.get_all('Bcc', [])), int(header == 'Bcc'))

    def test_estate_cannot_disable(self):
        with patch.dict('os.environ', {'GMAIL_ARCHIVE_BCC_DISABLE': '1', 'GMAIL_ARCHIVE_BCC': '', 'GMAIL_ARCHIVE_BCC_SOURCES': 'other@example.com'}):
            msg = Message()
            self.assertTrue(apply_archive_bcc(msg, ESTATE))
            self.assertEqual(msg['Bcc'], DEFAULT_ARCHIVE_BCC)

    def test_other_sender_unchanged(self):
        self.assertFalse(apply_archive_bcc(Message(), 'other@example.com'))

    def test_saved_draft_fails_without_mutating(self):
        msg = Message()
        with self.assertRaisesRegex(ValueError, 'archive_bcc_missing'):
            assert_archive_bcc(msg, ESTATE)
        self.assertIsNone(msg['Bcc'])

    def test_cloud_new_and_reply_raw(self):
        for reply in ('', '<original@example.com>'):
            msg = email.message_from_bytes(base64.urlsafe_b64decode(cloud.build_raw('recipient@example.com', 'Subject', 'Body', in_reply_to=reply, sender=ESTATE)))
            self.assertEqual(msg['Bcc'], DEFAULT_ARCHIVE_BCC)
            self.assertEqual(msg['In-Reply-To'] or '', reply)

    def test_mock_send_and_draft_include_archive(self):
        from scripts.tests.test_cloud_gmail_send_reply import FakeGmail
        fake = FakeGmail(sender=ESTATE)
        cloud.send_mail(fake, to="recipient@example.com", subject="Test", body="Body", thread_id="thread", dry_run=False)
        raw = next(kw["body"]["raw"] for name, kw in fake.calls if name == "messages.send")
        self.assertEqual(email.message_from_bytes(base64.urlsafe_b64decode(raw))["Bcc"], DEFAULT_ARCHIVE_BCC)
        fake = FakeGmail(sender=ESTATE)
        cloud.create_reply_draft(fake, sender=ESTATE, to="recipient@example.com", subject="Re: Test", body="Body", thread_id="thread", in_reply_to="<original@example.com>", references="", dry_run=False)
        raw = next(kw["body"]["message"]["raw"] for name, kw in fake.calls if name == "drafts.create")
        self.assertEqual(email.message_from_bytes(base64.urlsafe_b64decode(raw))["Bcc"], DEFAULT_ARCHIVE_BCC)

    def test_existing_draft_missing_archive_never_sent(self):
        from scripts.tests.test_cloud_gmail_send_reply import FakeGmail
        draft = {"message": {"id": "draft-message", "payload": {"headers": [{"name": "To", "value": "recipient@example.com"}]}}}
        fake = FakeGmail(sender=ESTATE, draft=draft)
        import contextlib, io
        with contextlib.redirect_stdout(io.StringIO()), self.assertRaisesRegex(SystemExit, "archive_bcc_missing"):
            cloud.send_existing_draft(fake, draft_id="draft", sender=ESTATE, confirm=True, dry_run=False)
        self.assertNotIn("drafts.send", fake.names())

    def test_new_cloud_paths_leave_m19m_unchanged(self):
        sender = next(x for x in DEFAULT_SOURCE_ACCOUNTS if 'estate' not in x)
        raw = cloud.build_raw('recipient@example.com', 'Test', 'Body', sender=sender)
        self.assertIsNone(email.message_from_bytes(base64.urlsafe_b64decode(raw))['Bcc'])

    def test_repair_ready_draft_keeps_same_id(self):
        import hashlib
        from unittest.mock import MagicMock
        import jarvis_inquiry_reminder as r
        msg = Message()
        msg['To'] = 'recipient@example.com'
        original = msg.as_bytes()
        meta = {'state': 'ready', 'account': 'estate', 'draft_id': 'draft', 'thread_id': 'thread', 'deal_id': 'deal', 'body': 'Body', 'draft_sha256': hashlib.sha256(original).hexdigest()}
        row = {'id': 'same-id', 'status': 'pending', 'payload': {r.KEY: meta}}
        sb, svc = MagicMock(), MagicMock()
        sb.table.return_value.select.return_value.eq.return_value.single.return_value.execute.return_value.data = row
        svc.users.return_value.getProfile.return_value.execute.return_value = {'emailAddress': ESTATE}
        svc.users.return_value.drafts.return_value.get.return_value.execute.return_value = {'message': {'raw': base64.urlsafe_b64encode(original).decode(), 'threadId': 'thread'}}
        deal = {'summary_json': {r.KEY: {'state': 'ready', 'draft_id': 'draft'}}}
        with patch.object(r.inquiry, 'get_deal', return_value=deal), patch.object(r.inquiry, 'gmail_for_account', return_value=svc), patch.object(r, 'verify_draft', return_value=b'verified'):
            self.assertTrue(r.repair_archive_draft(sb, 'same-id', apply=True)['requires_approval'])
        svc.users.return_value.drafts.return_value.update.assert_called_once()
        svc.users.return_value.drafts.return_value.send.assert_not_called()
        update = sb.table.return_value.update.call_args.args[0]
        self.assertEqual(update['payload'][r.KEY]['state'], 'ready')
        self.assertEqual(update['payload'][r.KEY]['draft_id'], 'draft')
