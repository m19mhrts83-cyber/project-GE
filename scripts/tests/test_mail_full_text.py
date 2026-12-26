"""架空メールのみ。Slack・Gmail・本番 DB へ接続しない。"""
import sys
import unittest
from pathlib import Path
from unittest.mock import patch, MagicMock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import jarvis_mail_action_slack_post as ma
import jarvis_gha_gmail_triage as gt
from jarvis_mail_full_text import original_body_confirmed, body_metadata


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

    def test_webhook_long_body_fails_before_sending(self):
        with patch.object(ma, 'dio_buttons', return_value=[]):
            card = ma.build_compact_payload(self.row('x' * 8001), url_mode=True, rank=1, total=1)
        with patch.object(ma, 'post_webhook') as post:
            self.assertEqual(ma.post_slack(card, dry_run=True, force_webhook=True)[0], 1)
            post.assert_not_called()


if __name__ == '__main__':
    unittest.main()
