"""全文の再掲・投稿予算・429を、通信なしの偽物で確認する。"""
import argparse
import contextlib
import io
import sys
import unittest
import urllib.error
from pathlib import Path
from unittest.mock import MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import jarvis_mail_action_slack_post as ma
from jarvis_mail_full_text import body_metadata


class MemoryDB:
    def __init__(self, rows):
        self.rows = {row['id']: row for row in rows}

    def table(self, _):
        db = self
        class Query:
            def select(self, *_): return self
            def eq(self, _, value): self.id = value; return self
            def limit(self, *_): return self
            def update(self, data): self.data = data; return self
            def execute(self):
                if hasattr(self, 'data'): db.rows[self.id].update(self.data)
                return type('Result', (), {'data': [db.rows[self.id]]})()
        return Query()


class DeliveryTest(unittest.TestCase):
    def row(self, ident, body):
        return {'id': ident, 'kind': 'mail', 'original_body': body, 'payload': body_metadata(body), '_extract_summary': '架空'}

    def run_post(self, db, send, mark, read, remember):
        args = argparse.Namespace(url_buttons=False, id=None, from_triage=True, limit=5,
                                  dry_run=False, webhook=False, no_digest=False, thread_ts=None, morning=False)
        rows = [r for r in db.rows.values() if not r['payload'].get('slack_ma_posted_at')]
        with contextlib.ExitStack() as stack:
            for name, value in {'_sb': lambda: db, '_bot_token': lambda: 'fake',
                                'load_pending_from_supabase': lambda **_: (rows, {}),
                                'load_reply_wait_from_supabase': lambda **_: ([], {}),
                                'should_skip_duplicate_digest': lambda *a, **k: (False, ''),
                                'post_bot_message': send, 'mark_posted': mark,
                                'mark_gmail_read_after_slack': read, 'remember_digest_fingerprint': remember,
                                'dio_buttons': lambda _: []}.items():
                stack.enter_context(patch.object(ma, name, value))
            stack.enter_context(patch.dict('os.environ', {'SLACK_SIGNING_SECRET': 'fake'}))
            stack.enter_context(patch.object(ma.time, 'sleep'))
            stack.enter_context(contextlib.redirect_stdout(io.StringIO()))
            return ma._post(argparse.ArgumentParser(), args)

    def test_unconfirmed_is_not_posted_or_read_and_recovery_updates_same_card(self):
        row = self.row('fictional-incomplete', '')
        db = MemoryDB([row])
        sent, events = [], []
        def send(payload, **_):
            sent.append(payload)
            events.append('post')
            return 0, 'C-FAKE', payload.get('_replace_ts') or str(len(sent))
        mark, read = MagicMock(), MagicMock(return_value={})
        remember = MagicMock(side_effect=lambda *a, **k: events.append('remember'))
        self.assertEqual(self.run_post(db, send, mark, read, remember), 0)
        mark.assert_not_called()
        remember.assert_not_called()
        self.assertEqual(read.call_args.args[1], [])
        anchor = row['payload']['slack_ma_pending']['first_ts']
        count = len(sent)
        self.assertEqual(self.run_post(db, send, mark, read, remember), 0)
        self.assertEqual(len(sent), count)  # 未確認の札を毎回増やさない。
        row['original_body'] = 'x' * 9000 + '末尾条件'
        row['payload'].update(body_metadata(row['original_body']))
        self.assertEqual(self.run_post(db, send, mark, read, remember), 0)
        self.assertEqual(sent[count]['_replace_ts'], anchor)
        mark.assert_called_once()
        self.assertEqual(read.call_args.args[1], [row])
        self.assertEqual(events[-1], 'remember')
        self.assertTrue(any(b['type'] == 'actions' for b in sent[-1]['blocks']))

    def test_failed_card_does_not_block_next_or_commit_digest_and_resumes(self):
        first = self.row('fictional-long', 'x' * 15001 + '末尾条件')
        second = self.row('fictional-short', '短い架空原文')
        db = MemoryDB([first, second])
        sent, fail = [], [True]
        def send(payload, **_):
            sent.append(payload)
            if payload.get('text') == '116 メール原文（続き）' and fail[0]:
                # 2つ目の続きで止め、先に出た続きが再試行で増えないことを確かめる。
                previous = sum(p.get('text') == '116 メール原文（続き）' for p in sent)
                if previous == 2:
                    fail[0] = False
                    return 1, None, None
            return 0, 'C-FAKE', str(len(sent))
        def mark(_, tid, **__): db.rows[tid]['payload']['slack_ma_posted_at'] = 'fake'
        read, remember = MagicMock(return_value={}), MagicMock()
        self.assertEqual(self.run_post(db, send, mark, read, remember), 1)
        self.assertIn('slack_ma_posted_at', second['payload'])
        self.assertNotIn('slack_ma_posted_at', first['payload'])
        self.assertEqual(read.call_args.args[1], [second])
        remember.assert_not_called()
        checkpoint = dict(first['payload']['slack_ma_pending'])
        before = len(sent)
        self.assertEqual(self.run_post(db, send, mark, read, remember), 0)
        self.assertEqual(checkpoint['next_part'], 2)
        self.assertEqual(len(sent) - before, 5)  # 残り4原文＋判断。目次・冒頭・成功済み続きは再投稿しない。
        remember.assert_called_once()

    def test_expired_shared_budget_makes_no_more_requests(self):
        payload = {'text': '架空', 'blocks': [], '_deadline': ma.time.monotonic() - 1}
        with patch.object(ma, '_bot_token', return_value='fake'), patch.object(ma, 'post_bot_message') as send:
            self.assertEqual(ma.post_slack(payload, dry_run=False, force_webhook=False)[0], 1)
            send.assert_not_called()

    def test_429_waits_once_and_does_not_retry_success(self):
        response = MagicMock()
        response.__enter__.return_value.read.return_value = b'{"ok":true,"ts":"1","channel":"C-FAKE"}'
        error = urllib.error.HTTPError('https://example.invalid', 429, 'limited', {'Retry-After': '2'}, None)
        with patch.object(ma.urllib.request, 'urlopen', side_effect=[error, response]) as send, patch.object(ma.time, 'sleep') as sleep:
            result = ma._slack_request(MagicMock(), deadline=ma.time.monotonic() + 30)
        self.assertTrue(result['ok'])
        self.assertEqual(send.call_count, 2)
        sleep.assert_called_once_with(2)

    def test_429_and_request_budget_are_bounded(self):
        error = urllib.error.HTTPError('https://example.invalid', 429, 'limited', {'Retry-After': '1'}, None)
        with patch.object(ma.urllib.request, 'urlopen', side_effect=error) as send, patch.object(ma.time, 'sleep') as sleep:
            with self.assertRaises(urllib.error.HTTPError):
                ma._slack_request(MagicMock(), deadline=ma.time.monotonic() + 30)
        self.assertEqual(send.call_count, ma.MAX_429_RETRIES + 1)
        self.assertEqual(sleep.call_count, ma.MAX_429_RETRIES)
        with patch.object(ma.urllib.request, 'urlopen') as send:
            with self.assertRaises(TimeoutError):
                ma._slack_request(MagicMock(), deadline=ma.time.monotonic() - 1)
            send.assert_not_called()
        error.headers['Retry-After'] = '600'
        with patch.object(ma.urllib.request, 'urlopen', side_effect=error), patch.object(ma.time, 'sleep') as sleep:
            with self.assertRaises(urllib.error.HTTPError):
                ma._slack_request(MagicMock(), deadline=ma.time.monotonic() + 30)
            sleep.assert_not_called()


if __name__ == '__main__':
    unittest.main()
