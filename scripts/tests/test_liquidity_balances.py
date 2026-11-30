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
