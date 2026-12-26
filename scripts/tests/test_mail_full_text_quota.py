"""架空の未確認メールは通常の5件と別枠にする。通信なし。"""
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import jarvis_mail_action_slack_post as ma


class FakeDB:
    def __init__(self, rows): self.rows = rows
    def __getattr__(self, _): return lambda *args, **kw: self
    def execute(self): return SimpleNamespace(data=self.rows)


class QuotaTest(unittest.TestCase):
    def load(self, rows):
        book = SimpleNamespace(confirmed=[], exceptions=[], warnings=[], unavailable=False)
        applied = SimpleNamespace(hidden=False, rule_ids=[], delta=0)
        with patch.object(ma, '_sb', return_value=FakeDB(rows)), \
             patch.object(ma, 'load_mute_registry', return_value={'entries': {}}), \
             patch.object(ma, 'load_sender_policies', return_value={}), \
             patch('jarvis_learned_rules.load_rulebook', return_value=book), \
             patch('jarvis_learned_rules.apply_to_row', return_value=applied), \
             patch('jarvis_kurashift_re_inquiry_channel.is_mail_action_excluded', return_value=False), \
             patch.dict('os.environ', {'JARVIS_MAIL_ACTION_STAR_CHECK': '0'}):
            return ma.load_pending_from_supabase(limit=5, dry_run=True)

    def test_six_unconfirmed_do_not_displace_five_ready_cards(self):
        rows = []
        for index in range(13):
            rows.append({'id': f'fictional-{index}', 'kind': 'mail', 'status': 'pending', 'lane': 'partner',
                'subject': f'架空の確認依頼{index}', 'draft_text': '架空案', 'priority': 'high',
                'original_body': '' if index < 6 else f'架空の原文{index}',
                'payload': {}, 'received_at': '2026-12-26T09:00:00+09:00'})
        chosen, stats = self.load(rows)
        ready = [row for row in chosen if ma.decision_ready(row)]
        notices = [row for row in chosen if not ma.decision_ready(row)]
        self.assertEqual(len(ready), 5)
        self.assertEqual(len(notices), 5)
        self.assertEqual(stats['ranked'], 5)
        self.assertEqual(stats['original_unconfirmed'], 6)
        self.assertEqual(stats['unconfirmed_cards'], 5)
        self.assertTrue(all(row['original_body'] for row in chosen[:5]))
        self.assertIn('原文未確認5件（通常枠の外）', str(ma.build_digest_payload(chosen)))
        self.assertIn('original_unconfirmed=6', ma.skip_summary_line(stats, posted=0))
        missing_ids = {row['id'] for row in rows[:6]}
        self.assertTrue(all(row['id'] not in missing_ids for row in stats['near_miss']))

    def test_mac_gha_twins_collapse_before_readiness_split(self):
        for complete_id in ('fictional-twin', 'gha-fictional-twin'):
            with self.subTest(complete_id=complete_id):
                rows = [dict(id=ident, gmail_message_id='fictional-mid', kind='mail', status='pending',
                             lane='partner', subject='架空の確認依頼', draft_text='架空案', payload={},
                             original_body='架空の原文と末尾条件' if ident == complete_id else '',
                             priority='low' if ident == complete_id else 'high')
                        for ident in ('fictional-twin', 'gha-fictional-twin')]
                chosen, stats = self.load(rows)
                self.assertEqual([row['id'] for row in chosen], [complete_id])
                self.assertEqual(stats['ranked'], 1)
                self.assertEqual(stats['original_unconfirmed'], 0)
                self.assertEqual(stats['unconfirmed_cards'], 0)


if __name__ == '__main__':
    unittest.main()
