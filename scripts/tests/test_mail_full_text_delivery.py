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

    def run_post(self, db, send, mark, read, remember, *, selected=None, wait=None, duplicate=None):
        args = argparse.Namespace(url_buttons=False, id=None, from_triage=True, limit=5,
                                  dry_run=False, webhook=False, no_digest=False, thread_ts=None, morning=False)
        rows = [r for r in db.rows.values() if not r['payload'].get('slack_ma_posted_at')] if selected is None else selected
        with contextlib.ExitStack() as stack:
            for name, value in {'_sb': lambda: db, '_bot_token': lambda: 'fake',
                                'load_pending_from_supabase': lambda **_: (rows, {}),
                                'load_reply_wait_from_supabase': lambda **_: (wait or [], {}),
                                'should_skip_duplicate_digest': duplicate or (lambda *a, **k: (False, '')),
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

    def test_unconfirmed_due_and_miss_reuse_notice_then_recover(self):
        for reason in ('wait', 'miss'):
            with self.subTest(reason=reason):
                row = self.row('fictional-repost', 'x' * 3500)
                row['payload'] = {'original_body_complete': True}  # 旧版の切れた原文
                row['status'] = 'todoist' if reason == 'wait' else 'pending'
                if reason == 'wait':
                    row['_reply_wait'] = True
                else:
                    row['payload'].update(loopware_miss=True, slack_ma_posted_at='old')
                db, sent = MemoryDB([row]), []
                def send(payload, **kw):
                    sent.append((payload, kw))
                    return 0, 'C-FAKE', payload.get('_replace_ts') or str(len(sent))
                read, remember = MagicMock(return_value={}), MagicMock()
                def run():
                    return self.run_post(db, send, ma.mark_posted, read, remember,
                        selected=[] if reason == 'wait' else [row], wait=[row] if reason == 'wait' else [])
                self.assertEqual(run(), 0)
                anchor = row['payload']['slack_ma_pending']['first_ts']
                count = len(sent)
                self.assertEqual(count, 2)  # 目次と未確認の札
                if reason == 'wait':
                    self.assertEqual(row['payload']['slack_ma_wait_posted_on'], ma.datetime.now(ma.JST).strftime('%Y-%m-%d'))
                    self.assertNotIn('slack_ma_posted_at', row['payload'])
                else:
                    self.assertTrue(ma.is_loopware_miss_due(row['payload']))
                    self.assertEqual(row['payload']['slack_ma_posted_at'], 'old')
                # 実ローダーが後回しを外す前でも、同日の2回目は新しい投稿をしない。
                self.assertEqual(run(), 0)
                self.assertEqual(len(sent), count)
                self.assertEqual(read.call_args.args[1], [])
                remember.assert_not_called()
                row['original_body'] = 'x' * 9000 + '末尾条件'
                row['payload'].update(body_metadata(row['original_body']))
                self.assertEqual(run(), 0)
                self.assertEqual(sent[count][0]['_replace_ts'], anchor)
                self.assertTrue(all(kw['thread_ts'] == '1' for _, kw in sent[count:]))
                self.assertNotIn('slack_ma_pending', row['payload'])
                self.assertEqual(read.call_args.args[1], [row])
                if reason == 'miss':
                    self.assertFalse(ma.is_loopware_miss_due(row['payload']))

    def test_legacy_unconfirmed_progress_is_reused_for_miss(self):
        row = self.row('fictional-legacy', '')
        db, sent = MemoryDB([row]), []
        def send(payload, **kw):
            sent.append(payload)
            return 0, 'C-FAKE', payload.get('_replace_ts') or str(len(sent))
        read, remember = MagicMock(return_value={}), MagicMock()
        self.assertEqual(self.run_post(db, send, ma.mark_posted, read, remember), 0)
        row['payload']['slack_ma_pending'].pop('decision_ready')
        row['payload']['loopware_miss'] = True
        count = len(sent)
        self.assertEqual(self.run_post(db, send, ma.mark_posted, read, remember), 0)
        self.assertEqual(len(sent), count)
        self.assertIs(row['payload']['slack_ma_pending']['decision_ready'], False)

    def test_miss_recovery_failure_keeps_unconfirmed_anchor_until_complete(self):
        row = self.row('fictional-recovery', '')
        row['payload']['loopware_miss'] = True
        db, sent, fail = MemoryDB([row]), [], [True]
        def send(payload, **kw):
            sent.append((payload, kw))
            if payload.get('text') == '116 メール原文（続き）' and fail[0]:
                fail[0] = False
                return 1, None, None
            return 0, 'C-FAKE', payload.get('_replace_ts') or str(len(sent))
        read, remember = MagicMock(return_value={}), MagicMock()
        self.assertEqual(self.run_post(db, send, ma.mark_posted, read, remember), 0)
        anchor = row['payload']['slack_ma_pending']['first_ts']
        row['original_body'] = 'x' * 9000 + '末尾条件'
        row['payload'].update(body_metadata(row['original_body']))
        self.assertEqual(self.run_post(db, send, ma.mark_posted, read, remember), 1)
        self.assertIs(row['payload']['slack_ma_pending']['decision_ready'], False)
        self.assertEqual(row['payload']['slack_ma_pending']['first_ts'], anchor)
        before = len(sent)
        self.assertEqual(self.run_post(db, send, ma.mark_posted, read, remember), 0)
        self.assertTrue(all(kw['thread_ts'] == '1' for _, kw in sent[before:]))
        self.assertNotIn('slack_ma_pending', row['payload'])
        self.assertFalse(ma.is_loopware_miss_due(row['payload']))

    def test_success_then_due_repost_creates_new_digest_and_cards(self):
        for body in ('架空の短文', 'x' * 9000 + '末尾条件'):
            with self.subTest(length=len(body)):
                row = self.row('fictional-wait', body)
                db = MemoryDB([row])
                sent, checkpoints = [], []
                original_mark = ma.mark_posted
                def send(payload, **kw):
                    sent.append((payload, kw))
                    return 0, 'C-FAKE', str(len(sent))
                def mark(sb, tid, **kw):
                    checkpoints.append(dict(db.rows[tid]['payload']['slack_ma_pending']))
                    original_mark(sb, tid, **kw)
                read, remember = MagicMock(return_value={}), MagicMock()
                self.assertEqual(self.run_post(db, send, mark, read, remember), 0)
                self.assertNotIn('slack_ma_pending', row['payload'])
                first_count = len(sent)
                old_ts = row['payload']['slack_ma_ts']
                row.update(status='todoist', _reply_wait=True)
                for _day in range(2):
                    # 旧版の完了済み進捗が残っていても期日の再掲では使わない。
                    row['payload']['slack_ma_pending'] = checkpoints[0]
                    row['payload']['slack_ma_wait_posted_on'] = '2000-01-01'
                    before = len(sent)
                    duplicate = MagicMock(return_value=(True, 'old fingerprint'))
                    self.assertEqual(self.run_post(db, send, mark, read, remember,
                        selected=[], wait=[row], duplicate=duplicate), 0)
                    new = sent[before:]
                    self.assertEqual(len(new), first_count)
                    self.assertIsNone(new[0][1]['thread_ts'])  # 新しい目次
                    self.assertTrue(all(kw['thread_ts'] == str(before + 1) for _, kw in new[1:]))
                    self.assertTrue(all(not payload.get('_replace_ts') for payload, _ in new))
                    self.assertNotEqual(row['payload']['slack_ma_ts'], old_ts)
                    self.assertNotIn('slack_ma_pending', row['payload'])
                    duplicate.assert_not_called()
                    self.assertEqual(row['payload']['slack_ma_wait_posted_on'], ma.datetime.now(ma.JST).strftime('%Y-%m-%d'))

    def test_loopware_miss_repost_does_not_resume_completed_card(self):
        row = self.row('fictional-miss', 'x' * 9000 + '末尾条件')
        db = MemoryDB([row])
        sent, checkpoints = [], []
        original_mark = ma.mark_posted
        def send(payload, **kw):
            sent.append((payload, kw))
            return 0, 'C-FAKE', str(len(sent))
        def mark(sb, tid, **kw):
            checkpoints.append(dict(db.rows[tid]['payload']['slack_ma_pending']))
            original_mark(sb, tid, **kw)
        read, remember = MagicMock(return_value={}), MagicMock()
        self.assertEqual(self.run_post(db, send, mark, read, remember), 0)
        self.assertNotIn('slack_ma_pending', row['payload'])
        row['payload'].update(loopware_miss=True, slack_ma_pending=checkpoints[0])
        before = len(sent)
        duplicate = MagicMock(return_value=(True, 'old fingerprint'))
        self.assertEqual(self.run_post(db, send, mark, read, remember, selected=[row], duplicate=duplicate), 0)
        new = sent[before:]
        self.assertEqual(len(new), before)
        self.assertIsNone(new[0][1]['thread_ts'])
        self.assertTrue(all(kw['thread_ts'] == str(before + 1) for _, kw in new[1:]))
        self.assertTrue(all(not payload.get('_replace_ts') for payload, _ in new))
        self.assertNotIn('slack_ma_pending', row['payload'])
        self.assertFalse(ma.is_loopware_miss_due(row['payload']))
        duplicate.assert_not_called()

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
