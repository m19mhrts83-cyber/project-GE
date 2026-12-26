"""架空メールのみ。Slack・Gmail・本番 DB へ接続しない。"""
import sys
import unittest
from pathlib import Path
from unittest.mock import patch, MagicMock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import jarvis_mail_action_slack_post as ma
import jarvis_gha_gmail_triage as gt
from jarvis_mail_full_text import original_body_confirmed, body_metadata, redact_credentials, body_sections


class FullTextTest(unittest.TestCase):
    def row(self, body):
        return {"id": "fictional-643", "kind": "mail", "original_body": body,
                "payload": body_metadata(body), "_extract_summary": "架空の要点"}

    def test_ingest_and_card_preserve_tail_and_whitespace(self):
        body = "  *原文* <記号>\n\n\n\n" + "あ" * 15001 + "\n末尾の判断条件を確認してください。  "
        candidate = {"id": "fictional-643", "body": body, "kind": "mail"}
        row = gt.candidates_to_rows([candidate])[0]
        self.assertEqual(row["original_body"], body)
        self.assertTrue(original_body_confirmed(row))
        with patch.object(ma, 'dio_buttons', return_value=[]):
            card = ma.build_compact_payload(row, url_mode=False, rank=1, total=1)
        messages = [card, *card['_continuations']]
        parts = [b['text']['text'] for msg in messages for b in msg['blocks']
                 if b.get('text', {}).get('type') == 'plain_text' and b in ma.body_sections(body)]
        self.assertEqual(''.join(parts), body)
        self.assertTrue(all(len(p) <= 2800 for p in parts))
        for msg in messages[:-1]:
            self.assertFalse(any(b['type'] == 'actions' for b in msg['blocks']))
        self.assertTrue(any(b['type'] == 'actions' for b in messages[-1]['blocks']))

    def test_partner_ingest_and_mac_push_keep_full_body(self):
        import json
        import jarvis_gha_partner_triage as partner
        import jarvis_dashboard_push as push
        body = 'x' * 9001 + '末尾条件'
        candidate = {'id': 'fictional-643', 'body': body, 'channel': 'Gmail'}
        row = partner.row_from_candidate(candidate, {'needs_reply': True})
        self.assertEqual(row['original_body'], body)
        self.assertTrue(original_body_confirmed(row))
        queue = MagicMock()
        queue.is_file.return_value = True
        item = self.row(body)
        item.update(body_metadata(body))
        queue.read_text.return_value = json.dumps({'items': [item]})
        sb = MagicMock()
        sb.table.return_value.select.return_value.in_.return_value.execute.return_value.data = []
        with patch.object(push, 'QUEUE_PATH', queue):
            self.assertEqual(push.push_triage(sb), 1)
        rows = sb.table.return_value.upsert.call_args_list[0].args[0]
        self.assertEqual(rows[0]['original_body'], body)
        self.assertTrue(original_body_confirmed(rows[0]))

    def test_summary_only_and_truncated_have_no_buttons(self):
        for row in [self.row(''), self.row('x' * 8000) | {'payload': {}},
                    self.row('partial') | {'payload': {'original_body_truncated': True}},
                    self.row('partial') | {'payload': {'original_body_length': 9000}}]:
            row['summary'] = '要約を原文として表示しない'
            card = ma.build_compact_payload(row, url_mode=True, rank=1, total=1)
            self.assertIn('原文未確認', str(card))
            self.assertNotIn(row['summary'], str(card))
            self.assertFalse(any(b['type'] == 'actions' for b in card['blocks']))
            self.assertNotIn('ma=', str(card))
        self.assertTrue(original_body_confirmed(self.row('x' * 8000)))

    def test_post_order_and_failure_blocks_decision(self):
        with patch.object(ma, 'dio_buttons', return_value=[]):
            card = ma.build_compact_payload(self.row('x' * 8001 + '末尾条件'), url_mode=False, rank=1, total=1)
        for fail in (False, True):
            sent = []
            def post(payload, **kw):
                sent.append((payload, kw))
                return (1, None, None) if fail and len(sent) == 2 else (0, 'C-FICTION', str(len(sent)))
            with patch.object(ma, '_bot_token', return_value='fake'), patch.object(ma, 'post_bot_message', side_effect=post):
                rc, _, ts = ma.post_slack(card, dry_run=True, force_webhook=False)
            self.assertEqual(rc, int(fail))
            if fail:
                self.assertFalse(any(b['type'] == 'actions' for p, _ in sent for b in p['blocks']))
            else:
                self.assertEqual(ts, str(len(sent)))
                self.assertTrue(all(k['thread_ts'] == '1' for _, k in sent[1:]))

    def test_upstream_extraction_keeps_9004_chars_in_general_and_partner(self):
        import base64
        import jarvis_night_triage_general as general
        import jarvis_night_triage as night
        body = 'x' * 9000 + '末尾条件'
        payload = {'mimeType': 'text/plain', 'body': {'data': base64.urlsafe_b64encode(body.encode()).decode()}}
        extracted = general._extract_body(payload)
        self.assertEqual(extracted, body)
        row = gt.candidates_to_rows([{'id': 'fictional-long', 'body': extracted, 'kind': 'mail'}])[0]
        self.assertEqual(row['original_body'], body)
        self.assertTrue(original_body_confirmed(row))
        entries = night.parse_yoritoori_text('### 2026/12/26 09:00 ｜ 架空 ｜ Gmail受信 ｜ 架空\n**件名**: 架空\n' + body,
                                             'fictional', '架空')
        self.assertEqual(entries[0]['body'], body)
        queued = night.queue_item_fields({'id': 'fictional-long', **entries[0]}, {})
        self.assertEqual(queued['original_body'], body)
        self.assertTrue(original_body_confirmed(queued))

    def test_old_capped_rows_with_incorrect_complete_flag_are_blocked(self):
        for size in (3500, 8000):
            row = self.row('x' * size)
            row['payload'].pop('original_body_version')
            self.assertFalse(original_body_confirmed(row))
            self.assertFalse(ma.build_compact_payload(row, url_mode=False, rank=1, total=1)['_decision_ready'])

    def test_reminder_without_inbound_has_only_individual_reply_button(self):
        row = {'id': 'fictional-reminder', 'draft_text': '架空の催促文', 'payload': {'inquiry_reminder': {'state': 'ready'}}}
        for url_mode in (False, True):
            card = ma.build_compact_payload(row, url_mode=url_mode, rank=1, total=1)
            self.assertTrue(card['_decision_ready'])
            actions = [el for block in card['blocks'] if block['type'] == 'actions' for el in block['elements']]
            self.assertEqual(len(actions), 1)
            self.assertEqual(actions[0]['action_id'], ma.MA_ACTION_IDS['reply'])
            self.assertNotIn('原文未確認', str(card))
            self.assertIn('架空の催促文', str(card))

    def test_message_limit_stops_buttons_and_points_to_dashboard(self):
        card = ma.build_compact_payload(self.row('x' * 30000), url_mode=False, rank=1, total=1)
        self.assertFalse(card['_decision_ready'])
        self.assertNotIn('_continuations', card)
        self.assertIn('Dashboard', str(card))
        self.assertFalse(any(b['type'] == 'actions' for b in card['blocks']))

    def test_raw_card_redacts_credentials_even_across_chunk_boundary(self):
        body = 'x' * 2799 + '\n認証コード: DUMMY-CODE\nPassword: DUMMY-PASS\nOTP:\nDUMMY-NEXT\n末尾条件'
        with patch.object(ma, 'dio_buttons', return_value=[]):
            card = ma.build_compact_payload(self.row(body), url_mode=False, rank=1, total=1)
        self.assertNotIn('DUMMY', str(card))
        self.assertIn('【伏せ：認証コード】', str(card))
        self.assertIn('末尾条件', str(card))

    def test_ingest_does_not_mark_unconfirmed_mail_read_either(self):
        import jarvis_night_triage_general as general
        cases = [self.row(''), self.row('partial') | {'payload': {'original_body_truncated': True}},
                 self.row('x' * 30000), {'kind': 'mail', 'body': 'partial', 'body_truncated': True}]
        for row in cases:
            row.update(gmail_message_id='fictional-message', account='admin')
            with patch.object(general, 'build_admin_gmail_service') as service:
                result = general.mark_gmail_read_for_items([row], dry_run=False)
                self.assertEqual(result['skip'], 1)
                service.assert_not_called()
        for row in [self.row('x' * 9004), {'kind': 'mail', 'body': 'x' * 9004}]:
            row.update(gmail_message_id='fictional-message', account='admin')
            self.assertEqual(general.mark_gmail_read_for_items([row], dry_run=True)['ok'], 1)

    def test_shared_examples_mask_values_and_keep_surrounding_sentences(self):
        import json
        fixture = Path(__file__).resolve().parents[2] / 'apps/jarvis-dashboard/tests/fixtures/mailCredentialRedaction.json'
        examples = json.loads(fixture.read_text())
        for index, example in enumerate(examples):
            with self.subTest(index=index):
                self.assertEqual(redact_credentials(example['input']), example['expected'])
                self.assertEqual(redact_credentials(example['expected']), example['expected'])
                self.assertEqual(''.join(block['text']['text'] for block in body_sections(example['input'])), example['expected'])

    def test_webhook_long_body_fails_before_sending(self):
        with patch.object(ma, 'dio_buttons', return_value=[]):
            card = ma.build_compact_payload(self.row('x' * 8001), url_mode=True, rank=1, total=1)
        with patch.object(ma, 'post_webhook') as post:
            self.assertEqual(ma.post_slack(card, dry_run=True, force_webhook=True)[0], 1)
            post.assert_not_called()


if __name__ == '__main__':
    unittest.main()
