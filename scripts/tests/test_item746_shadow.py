import importlib.util
import json
import sys
import tempfile
import unittest
from datetime import date, datetime, timedelta
from pathlib import Path
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import jarvis_item746_shadow as s
import jarvis_item746_watch as w


class ShadowTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.day = date(2027, 1, 5)
        self.now = datetime(2027, 1, 5, 23, 0, tzinfo=s.JST)

    def tearDown(self):
        self.tmp.cleanup()

    def test_unread_is_unknown_not_zero(self):
        row = s.judge(self.root, self.day, 2)
        self.assertEqual(row['old_present'], '未確認')
        self.assertEqual(row['new_present'], '未確認')
        self.assertEqual(row['verdict'], '未確認')
        s.write_json(self.root / 'coverage/2027-01-05/2.json', {'complete': True})
        self.assertEqual(s.judge(self.root, self.day, 2)['old_present'], 'なし')

    def test_store_same_id_keeps_first_time(self):
        for at in ('06:00', '06:15'):
            s.store_event(self.root, 'new', 2, 'weather:2027-01-05', f'2027-01-05T{at}:00+09:00', status='ok')
        rows = s.read_events(self.root, 'new', self.day, 2)
        self.assertEqual(len(rows), 1)
        self.assertIn('06:00', rows[0]['at'])
        self.assertEqual(s.event_path(self.root, 'new', self.day, 2, '../../bad').parent.name, '2')

    def test_timing_does_not_claim_content_match(self):
        s.store_event(self.root, 'old', 2, 'old', '2027-01-05T05:47:00+09:00', status='ok', fields={'予定': 'A'})
        s.store_event(self.root, 'new', 2, 'new', '2027-01-05T06:00:00+09:00', status='ok', fields={'予定': 'B'})
        row = s.judge(self.root, self.day, 2)
        self.assertEqual(row['timing'], '30分以内')
        self.assertEqual(row['verdict'], 'ずれ')
        self.assertIn('予定', row['reason'])

    def test_manual_review_requires_pair_and_reason(self):
        s.store_event(self.root, 'old', 1, 'mention:1', '2027-01-05T08:00:00+09:00', status='ok')
        s.store_event(self.root, 'new', 1, 'mention:1', '2027-01-05T08:10:00+09:00', status='ok',
                      comparison={'verdict': 'ずれ', 'reason': '回答項目の不足', 'reviewer': 'coordinator'})
        row = s.judge(self.root, self.day, 1)
        self.assertEqual(row['verdict'], 'ずれ')
        self.assertEqual(row['reason'], '回答項目の不足')
        s.store_event(self.root, 'old', 1, 'mention:2', '2027-01-05T08:20:00+09:00', status='ok')
        self.assertEqual(s.judge(self.root, self.day, 1)['verdict'], '未確認')

    def test_windows_include_weekend_and_exclude_boundary(self):
        start, end = s.notification_window(datetime(2027, 1, 11, tzinfo=s.JST), '09:31')
        self.assertEqual(start.isoformat(), '2027-01-08T17:31:00+09:00')
        self.assertEqual(end.isoformat(), '2027-01-11T09:31:00+09:00')
        self.assertEqual(s.notification_window(self.now, '11:31')[0].hour, 9)

    def test_paginated_slack_fails_closed(self):
        response = {'ok': True, 'messages': [], 'response_metadata': {'next_cursor': 'neverend'}}
        with patch.object(s, 'request_json', return_value=response):
            with self.assertRaises(RuntimeError):
                s.slack_day('test', self.day, 'fake')
        with patch.object(s, 'slack_day', side_effect=RuntimeError), patch.object(s, 'personal_value', return_value='fake'), patch.object(s, 'collect_old_mail', side_effect=RuntimeError):
            errors = s.collect_old(self.root, self.day, {})
        self.assertTrue(errors)
        self.assertEqual(s.judge(self.root, self.day, 2)['old_present'], '未確認')

    def test_watch_detects_stopped_producer_and_ledger(self):
        self.assertEqual(len(s.watch(self.root, self.now)), 4)
        for slot in s.SLOTS[:-1]:
            s.store_event(self.root, 'new', 6, slot, f'2027-01-05T{slot}:00+09:00', status='ok', slot=slot)
        self.assertIn('6:notification slots missing', s.watch(self.root, self.now))
        s.store_event(self.root, 'new', 6, s.SLOTS[-1], '2027-01-05T17:31:00+09:00', status='ok', slot=s.SLOTS[-1])
        s.store_event(self.root, 'new', 2, 'weather', '2027-01-05T06:00:00+09:00', status='ok')
        s.store_event(self.root, 'new', 4, 'daily', '2027-01-05T09:00:00+09:00', status='ok')
        s.write_json(self.root / 'ledger/2027-01-05.json', {'errors': []})
        self.assertEqual(s.watch(self.root, self.now), [])

    def test_gmail_notification_only_and_dedup(self):
        service = Mock()
        messages = service.users.return_value.messages.return_value
        messages.list.return_value.execute.side_effect = [
            {'messages': [{'id': 'a'}, {'id': 'b'}], 'nextPageToken': 'p2'}, {'messages': [{'id': 'a'}]}]
        def get(**kwargs):
            received = datetime(2027, 1, 5, 10, tzinfo=s.JST)
            sender = 'noreply@rakumachi.jp' if kwargs['id'] == 'a' else 'fake@other.test'
            return Mock(execute=lambda: {'id': kwargs['id'], 'internalDate': int(received.timestamp()*1000),
                'payload': {'headers': [{'name': 'From', 'value': sender}, {'name': 'Subject', 'value': 'メッセージが届きました'}]}})
        messages.get.side_effect = get
        with patch.object(s, 'gmail_service', return_value=service), patch.object(s, 'stamp', return_value=self.now.isoformat()):
            s.rakumachi(self.root, self.now, '11:31')
            s.rakumachi(self.root, self.now, '11:31')
        rows = s.read_events(self.root, 'new', self.day, 6)
        self.assertEqual(rows[0]['notification_count'], 1)
        self.assertIsNone(rows[0]['message_count'])
        self.assertEqual(messages.list.call_count, 2)

    def test_weather_api_failure_is_not_success(self):
        import jarvis_weather_morning_brief as b
        import jarvis_weather_transit_hints as transit
        with patch.object(b, 'fetch_open_meteo', side_effect=TimeoutError), \
             patch.object(b, 'fetch_calendar', return_value=([], '予定なし')), \
             patch.object(transit, 'build_transit_section', return_value='対象なし'), \
             patch.object(s, 'stamp', return_value=self.now.isoformat()):
            self.assertEqual(s.weather(self.root, self.now), 1)
        self.assertFalse(any(r.get('status') == 'ok' for r in s.read_events(self.root, 'new', self.day, 2)))
        self.assertEqual(s.judge(self.root, self.day, 2)['new_present'], '失敗')
        self.assertIn('TimeoutError', s.judge(self.root, self.day, 2)['reason'])
        self.assertIn('2:output missing/failed', s.watch(self.root, self.now))

    def test_weather_snow_and_idempotency(self):
        import jarvis_weather_morning_brief as b
        import jarvis_weather_transit_hints as transit
        forecast = {'daily': {'time': ['2027-01-05', '2027-01-06'], 'weathercode': [71, 73],
                             'temperature_2m_max': [2, 3], 'temperature_2m_min': [-1, 0]},
                    'hourly': {'time': [f'2027-01-0{d}T{h:02}:00' for d in (5, 6) for h in range(24)],
                               'precipitation_probability': [60] * 48}}
        with patch.object(b, 'fetch_open_meteo', return_value=forecast) as fetch, \
             patch.object(b, 'fetch_calendar', return_value=([], '予定なし')), \
             patch.object(transit, 'build_transit_section', return_value='対象なし'), \
             patch.object(s, 'stamp', return_value=self.now.isoformat()):
            self.assertEqual(s.weather(self.root, self.now), 0)
            self.assertEqual(s.weather(self.root, self.now), 0)
            self.assertEqual(fetch.call_count, 1)
        rows = s.read_events(self.root, 'new', self.day, 2)
        self.assertIn('弱い雪', rows[0]['fields']['今日の天気'])
        self.assertIn('午前60%', rows[0]['fields']['今日の天気'])

    def test_schedule_uses_actual_calendar(self):
        self.assertEqual(s.expected(date(2027, 1, 10), 3), 1)  # Sunday, not Jan 11
        self.assertEqual(s.expected(date(2027, 1, 11), 7), 1)  # Monday, not Jan 5
        self.assertEqual(s.expected(date(2027, 1, 9), 6), 0)

    def test_heartbeat_requires_success_and_recency(self):
        run = dict(event='workflow_dispatch', conclusion='success', displayTitle='item746 heartbeat ok', createdAt=self.now.isoformat())
        self.assertTrue(w.healthy_run([run], self.now))
        self.assertFalse(w.healthy_run([run], self.now + timedelta(minutes=76)))
        late = {**run, 'createdAt': '2027-01-05T21:45:00+09:00'}
        self.assertFalse(w.healthy_run([late], datetime(2027, 1, 5, 23, 15, tzinfo=s.JST)))
        self.assertFalse(w.healthy_run([{**run, 'conclusion': 'failure'}], self.now))
        self.assertFalse(w.healthy_run([{**run, 'event': 'pull_request'}], self.now))
        self.assertFalse(w.healthy_run([run, {**run, 'conclusion': 'failure',
            'createdAt': (self.now + timedelta(seconds=1)).isoformat()}], self.now + timedelta(seconds=2)))

    def test_all_seven_rows_written_on_read_failure(self):
        with patch.object(s, 'slack_day', side_effect=RuntimeError), patch.object(s, 'personal_value', return_value='fake'), patch.object(s, 'collect_old_mail', side_effect=RuntimeError):
            self.assertEqual(s.ledger(self.root, self.now, {}), 1)
        result = json.loads((self.root / 'ledger/2027-01-05.json').read_text())
        self.assertEqual(len(result['rows']), 7)
        self.assertTrue(result['errors'])


if __name__ == '__main__':
    unittest.main()
