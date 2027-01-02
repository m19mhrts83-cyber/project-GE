import os
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import jarvis_notification_policy as p
import jarvis_notification_digest as digest
import jarvis_audit_events as audit
import jarvis_report_log as reports
from datetime import datetime, timezone


class PolicyTest(unittest.TestCase):
    def test_three_kinds_cannot_be_demoted(self):
        for kind in p.IMPORTANT:
            for preference in (None, 'quiet', 'digest', 'immediate'):
                self.assertEqual(p.choose(kind, preference), 'immediate')

    def test_a_default_and_digest_is_only_on_existing_digest_run(self):
        for kind in p.KINDS:
            if kind in p.IMPORTANT:
                continue
            self.assertEqual(p.choose(kind), 'quiet')
            self.assertEqual(p.choose(kind, 'immediate'), 'immediate')
            self.assertEqual(p.choose(kind, 'digest'), 'digest')
            self.assertEqual(p.choose(kind, 'digest', digest_run=True), 'immediate')

    def test_legacy_risks_not_lost_by_explicit_normal(self):
        for text, channel, kind in [('送信の承認をお願いします', 'report', 'approval'),
                                    ('本番が停止', 'hub', 'serious_fault'),
                                    ('今日が期限', 'report', 'deadline'),
                                    ('判断材料', 'consult', 'approval'),
                                    ('バックアップ失敗', 'ops', 'serious_fault')]:
            self.assertEqual(p.classify(text, channel, 'normal'), kind)
        self.assertEqual(p.classify('復旧しました', 'ops'), 'normal')
        self.assertEqual(p.classify('復旧しました。ただし未解決', 'ops'), 'serious_fault')

    def test_urgent_ignores_db_and_local_record_failure(self):
        with patch.object(p, 'preference', side_effect=AssertionError('must not query')), \
             patch('jarvis_quiet_report.record', side_effect=OSError('disk full')):
            result = p.gate('本番が停止', 'report')
        self.assertTrue(result['send'])
        self.assertFalse(result['recorded'])

    def test_old_schema_and_preferences_outage_keeps_original_locally(self):
        with patch.dict(os.environ, {}, clear=True), \
             patch.object(p, 'preference', side_effect=RuntimeError('missing column')), \
             patch('jarvis_quiet_report.record', return_value=True) as record:
            result = p.gate('通常の完了', 'report', '000', 'done')
            self.assertFalse(result['send'])
            self.assertTrue(result['recorded'])
            record.assert_called_once_with('notification:000:done:quiet', '通常の完了')

    def test_dry_run_does_not_read_or_write(self):
        with patch.object(p, 'preference', side_effect=AssertionError), patch.object(p, 'log_event', side_effect=AssertionError):
            self.assertFalse(p.gate('正常', 'report', dry_run=True)['send'])

    def test_supabase_body_contains_no_message_text(self):
        with patch('jarvis_quiet_report.record', return_value=True), \
             patch('jarvis_report_log.bot_headers', return_value={}), \
             patch.dict(os.environ, {'JARVIS_SUPABASE_URL': 'https://example.invalid'}), \
             patch.object(p, 'request', return_value=None) as req:
            self.assertTrue(p.log_event('000', 'done', 'quiet', 'private body', 'report'))
            self.assertNotIn('private body', str(req.call_args))

    def test_digest_only_currently_restored_and_never_retries_unknown(self):
        row = {'at': '2027-01-01T00:00:00+00:00', 'source': 'notification:000:done:digest', 'text': 'done'}
        now = datetime(2027, 1, 1, 1, tzinfo=timezone.utc)
        selected = digest.pending([row], {'000:done': 'digest'}, now)
        self.assertEqual(len(selected), 1)
        self.assertEqual(digest.pending([row], {'000:done': 'quiet'}, now), [])
        import json
        claimed = {'source': 'notification_digest.unknown', 'text': json.dumps([selected[0]['event']])}
        self.assertEqual(digest.pending([row, claimed], {'000:done': 'digest'}, now), [])
        failed = {**claimed, 'source': 'notification_digest.failed'}
        self.assertEqual(len(digest.pending([row, claimed, failed], {'000:done': 'digest'}, now)), 1)

    def test_existing_audit_fixtures_ignore_notification_events(self):
        fixtures = Path(__file__).parent / 'fixtures' / 'audit_events'
        event = {'record': 'event', 'event_key': 'report_log:notification', 'id': 'item-885/notification-test',
                 'source': 'report_log', 'action': 'notification', 'occurred_at': '2027-01-01T00:00:00+09:00',
                 'fetched_at': '2027-01-01T00:01:00+09:00', 'source_hash': '0' * 64}
        self.assertTrue(list(fixtures.glob('*.jsonl')))
        for file in fixtures.glob('*.jsonl'):
            rows = audit.load(file)
            self.assertEqual(audit.judge(rows + [event]), audit.judge(rows), file.name)

    def test_work_accuracy_ignores_notification_pairs(self):
        notification = ({'kind': 'notification'}, {'kind': 'notification'})
        self.assertEqual(reports.works([notification]), [])
        self.assertEqual(reports.summary([notification]), [])


if __name__ == '__main__':
    unittest.main()
