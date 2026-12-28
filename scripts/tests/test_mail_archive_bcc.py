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
        for mode in ("unchanged", "crlf", "once", "every"):
            with self.subTest(mode=mode):
                self._repair_scenario(mode)

    def test_repair_stops_if_recipient_changed(self):
        self._repair_scenario("every", edited=True)

    def _repair_scenario(self, mode, edited=False):
        import hashlib, json, copy
        from types import SimpleNamespace
        from unittest.mock import MagicMock
        from email.mime.text import MIMEText
        import jarvis_inquiry_reminder as r
        msg = MIMEText('Body', _charset='utf-8')
        msg['To'], msg['Subject'] = 'recipient@example.com', 'Test'
        long_id = '<' + 'x' * 120 + '@example.com>'
        msg['In-Reply-To'] = msg['References'] = long_id
        original = msg.as_bytes()
        meta = {'state': 'ready', 'account': 'estate', 'draft_id': 'draft', 'thread_id': 'thread', 'deal_id': 'deal', 'body': 'Body', 'to': 'recipient@example.com', 'subject': 'Test', 'in_reply_to': long_id, 'draft_sha256': hashlib.sha256(original).hexdigest()}
        row = {'id': 'same-id', 'status': 'pending', 'payload': {r.KEY: meta}}
        class DB:
            def __init__(self): self.pending = None; self.fail = True; self.filters = []
            def table(self, name): self.pending = None; return self
            def select(self, *a): return self
            def single(self): return self
            def eq(self, key, value):
                self.assertion = key != 'payload'
                assert self.assertion
                return self
            def filter(self, key, op, value):
                assert isinstance(value, str)
                assert json.loads(value) == row['payload']
                self.filters.append(value)
                return self
            def update(self, value): self.pending = value; return self
            def execute(self):
                if self.pending:
                    if 'repair_expected_content_sha256' not in self.pending['payload'][r.KEY] and self.fail:
                        self.fail = False
                        raise RuntimeError('DB connection lost after Gmail update')
                    row.update(copy.deepcopy(self.pending))
                return SimpleNamespace(data=copy.deepcopy(row))
        sb, svc = DB(), MagicMock()
        stored = {'raw': base64.urlsafe_b64encode(original).decode(), 'threadId': 'thread'}
        svc.users.return_value.getProfile.return_value.execute.return_value = {'emailAddress': ESTATE}
        reads = [0]
        updated = [False]
        def read():
            if updated[0]:
                reads[0] += 1
                raw = base64.urlsafe_b64decode(stored['raw'])
                if mode != 'unchanged':
                    raw = raw.replace(b'\r\n', b'\n').replace(b'\n', b'\r\n')
                if mode == 'every' or (mode == 'once' and reads[0] == 1):
                    raw = (b'From: sender@example.com\r\nDate: Mon, 28 Dec 2026 12:00:00 +0900\r\nReceived: by example.com\r\n' + raw)
                stored['raw'] = base64.urlsafe_b64encode(raw).decode()
            return {'message': stored.copy()}
        svc.users.return_value.drafts.return_value.get.return_value.execute.side_effect = read
        def update(**kw):
            stored.update(kw['body']['message'])
            updated[0] = True
            return SimpleNamespace(execute=lambda: {})
        svc.users.return_value.drafts.return_value.update.side_effect = update
        deal = {'summary_json': {r.KEY: {'state': 'ready', 'draft_id': 'draft'}}}
        with patch.object(r.inquiry, 'get_deal', return_value=deal), patch.object(r.inquiry, 'gmail_for_account', return_value=svc):
            with self.assertRaisesRegex(RuntimeError, 'DB connection'):
                r.repair_archive_draft(sb, 'same-id', apply=True)
            if edited:
                changed = base64.urlsafe_b64decode(stored['raw']).replace(b'recipient@example.com', b'changed@example.com')
                stored['raw'] = base64.urlsafe_b64encode(changed).decode()
                with self.assertRaisesRegex(ValueError, 'repair_draft_changed'):
                    r.repair_archive_draft(sb, 'same-id', apply=True)
                return
            self.assertTrue(r.repair_archive_draft(sb, 'same-id', apply=True)['requires_approval'])
        svc.users.return_value.drafts.return_value.update.assert_called_once()
        svc.users.return_value.drafts.return_value.send.assert_not_called()
        self.assertGreaterEqual(len(sb.filters), 3)
        repaired = base64.urlsafe_b64decode(stored['raw'])
        self.assertNotIn(b'=?utf-8?q?', repaired)
        self.assertIn(long_id.encode(), repaired)
        self.assertEqual(row['payload'][r.KEY]['draft_sha256'], hashlib.sha256(repaired).hexdigest())

    def test_profile_failure_uses_existing_send_failure_recovery(self):
        import ast, inspect, contextlib, io
        from unittest.mock import MagicMock
        import jarvis_kurashift_re_inquiry as inquiry
        tree = ast.parse(inspect.getsource(inquiry.send_inquiry))
        sending = next(n for n in ast.walk(tree) if isinstance(n, ast.Try) and any(isinstance(x, ast.Name) and x.id == 'sent' for x in ast.walk(n)))
        fn = ast.FunctionDef(name='run', args=ast.arguments(posonlyargs=[], args=[], kwonlyargs=[], kw_defaults=[], defaults=[]), body=[sending], decorator_list=[])
        mod = ast.fix_missing_locations(ast.Module(body=[fn], type_ignores=[]))
        factory, record = MagicMock(side_effect=RuntimeError('profile unavailable')), MagicMock()
        env = {**inquiry.__dict__, 'gmail_for_account': factory, 'update_inquiry': record, 'from_acct': 'estate', 'sb': object(), 'deal': {}, 'deal_id': 'sample'}
        exec(compile(mod, '<actual send try block>', 'exec'), env)
        with contextlib.redirect_stdout(io.StringIO()): result = env['run']()
        factory.assert_called_once()
        self.assertIn('send_failed:RuntimeError', result['error'])
        self.assertEqual(record.call_args.kwargs['inquiry_status'], 'draft')
