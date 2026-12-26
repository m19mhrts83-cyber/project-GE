"""Liquidity collection: keep every balance, keep --json stdout parseable. No live services."""
import contextlib
import io
import json
from pathlib import Path
import sys
import types
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
with patch.dict(sys.modules, {'zaim_budget_apply': types.ModuleType('zaim_budget_apply')}):
    import jarvis_zaim_mhi_balance as accounts
import jarvis_liquidity_weekly as liquidity

# 架空の口座名と金額
SCREEN = '\n'.join([
    '口座A', '¥-12,345',
    '口座B', '¥0',
    '口座C', '¥999',
    '口座D', '¥5,000',
    '口座E', '-',
    'お知らせ 10円',
])


class ParseBalanceTests(unittest.TestCase):
    def values(self, **kw):
        return {r['name']: r['value_jpy'] for r in accounts.parse_accounts_from_text(SCREEN, **kw)}

    def test_default_keeps_only_large_values(self):
        self.assertEqual(self.values(), {'口座D': 5000})

    def test_all_balances_keeps_negative_zero_and_small(self):
        self.assertEqual(self.values(all_balances=True),
                         {'口座A': -12345, '口座B': 0, '口座C': 999, '口座D': 5000})

    def test_negative_balance_is_matched(self):
        hits = liquidity.match_balances(
            accounts.parse_accounts_from_text(SCREEN, all_balances=True),
            [{'id': 'a', 'name': '口座A', 'kind': 'bank', 'zaim_match': '口座A'}])
        self.assertEqual([(h['account_id'], h['balance_jpy']) for h in hits], [('a', -12345)])


class AmbiguousMatchTests(unittest.TestCase):
    """同名の口座が複数ある時、残高の大小で選ばない。架空の口座名と金額のみ。"""

    ACCOUNTS = [
        {'name': '★銀行X(個人)', 'value_jpy': 100},
        {'name': '銀行X(法人,支店Z)', 'value_jpy': 900},
        {'name': '★銀行Y 普通', 'value_jpy': 50},
        {'name': '銀行Y 外貨', 'value_jpy': 70},
    ]

    @staticmethod
    def row(id_, match):
        return {'id': id_, 'name': id_, 'kind': 'bank', 'zaim_match': match}

    def match(self, rows):
        unresolved = []
        hits = liquidity.match_balances(self.ACCOUNTS, rows, unresolved)
        return {h['account_id']: h['balance_jpy'] for h in hits}, unresolved

    def test_broad_needle_with_two_candidates_is_unresolved_not_largest(self):
        hits, unresolved = self.match([self.row('x', '銀行X')])
        self.assertEqual(hits, {})
        self.assertEqual([(u['account_id'], u['reason'], u['candidate_count']) for u in unresolved],
                         [('x', 'multiple_candidates', 2)])

    def test_narrow_needles_pick_their_own_account(self):
        hits, unresolved = self.match([self.row('x_p', '銀行X(個人'), self.row('x_c', '銀行X(法人')])
        self.assertEqual(hits, {'x_p': 100, 'x_c': 900})
        self.assertEqual(unresolved, [])

    def test_exact_name_wins_over_partial_matches(self):
        accounts = self.ACCOUNTS + [{'name': '銀行Y', 'value_jpy': 1}]
        hits = liquidity.match_balances(accounts, [self.row('y', '銀行Y')])
        self.assertEqual([(h['account_id'], h['balance_jpy']) for h in hits], [('y', 1)])

    def test_star_prefix_is_ignored_for_exact_match(self):
        hits = liquidity.match_balances(self.ACCOUNTS, [self.row('y', '銀行Y 普通')])
        self.assertEqual([(h['account_id'], h['balance_jpy']) for h in hits], [('y', 50)])

    def test_same_account_is_not_counted_twice(self):
        hits, unresolved = self.match([self.row('a', '銀行X(個人'), self.row('b', '(個人)')])
        self.assertEqual(hits, {'a': 100})
        self.assertEqual([(u['account_id'], u['reason'], u['used_by']) for u in unresolved],
                         [('b', 'already_used', 'a')])

    def test_unresolved_output_has_no_account_names(self):
        _, unresolved = self.match([self.row('x', '銀行X')])
        self.assertNotIn('銀行X', json.dumps(unresolved, ensure_ascii=False))

    def test_unmatched_needle_is_skipped_quietly(self):
        hits, unresolved = self.match([self.row('z', '銀行Z')])
        self.assertEqual((hits, unresolved), ({}, []))


class JsonOutputTests(unittest.TestCase):
    def test_scraper_messages_do_not_pollute_json_stdout(self):
        def noisy_scrape(**_):
            print('session saved')
            return [], {'week_start': '2026-01-05', 'note': ''}, ''

        out, err = io.StringIO(), io.StringIO()
        with patch.object(liquidity, 'scrape_zaim', noisy_scrape), \
                patch.object(sys, 'argv', ['x', '--json', '--dry-run']), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            self.assertEqual(liquidity.main(), 0)
        self.assertEqual(json.loads(out.getvalue())['status'], 'ok')
        self.assertIn('session saved', err.getvalue())


if __name__ == '__main__':
    unittest.main()
