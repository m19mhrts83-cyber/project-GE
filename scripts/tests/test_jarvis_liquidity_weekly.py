"""流動性・週次家計: 残高の読取・照合・設定・保存（ブラウザ・ネット・DB なし）。口座名と金額はすべて架空。"""
import contextlib
import io
import json
from datetime import date
from pathlib import Path
import sys
import tempfile
import types
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
with patch.dict(sys.modules, {'zaim_budget_apply': types.ModuleType('zaim_budget_apply')}):
    import jarvis_zaim_mhi_balance as accounts
import jarvis_liquidity_weekly as liquidity

REAL_SB_CLIENT = liquidity.sb_client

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

    def test_unmatched_needle_is_reported_as_no_match_and_writes_nothing(self):
        hits, unresolved = self.match([self.row('z', '銀行Z')])
        self.assertEqual(hits, {})
        self.assertEqual(unresolved, [{'account_id': 'z', 'reason': 'no_match', 'candidate_count': 0}])

    def test_no_match_does_not_hide_the_other_rows(self):
        hits, unresolved = self.match([self.row('z', '銀行Z'), self.row('y', '銀行Y 普通')])
        self.assertEqual(hits, {'y': 50})
        self.assertEqual([(u['account_id'], u['reason']) for u in unresolved], [('z', 'no_match')])

    def test_no_match_output_has_no_account_names(self):
        _, unresolved = self.match([self.row('z', '銀行Z')])
        self.assertNotIn('銀行Z', json.dumps(unresolved, ensure_ascii=False))

    def test_row_without_any_needle_is_still_skipped(self):
        hits, unresolved = self.match([{'id': 'n', 'name': '', 'kind': 'bank', 'zaim_match': ''}])
        self.assertEqual((hits, unresolved), ({}, []))

    def test_inactive_row_is_not_reported(self):
        row = self.row('z', '銀行Z')
        row['active'] = False
        self.assertEqual(self.match([row]), ({}, []))


class DuplicateNameTests(unittest.TestCase):
    """切り詰められた名前が同じ画面で重なった時、残高の大きい方を取らず未確定にする。架空の口座名と金額のみ。"""

    TWO_SAME = '\n'.join(['銀行P (支店...', '¥100', '銀行P (支店...', '¥900', '銀行Q', '¥50'])

    @staticmethod
    def row(id_, match):
        return {'id': id_, 'name': id_, 'kind': 'bank', 'zaim_match': match}

    def test_parser_marks_only_names_that_appear_twice_on_a_screen(self):
        got = {r['name']: r for r in accounts.parse_accounts_from_text(self.TWO_SAME, all_balances=True, mark_duplicates=True)}
        self.assertEqual(got['銀行P (支店...']['row_count'], 2)
        self.assertEqual(got['銀行P (支店...']['value_jpy'], 900)  # 従来どおり大きい方を残す
        self.assertNotIn('row_count', got['銀行Q'])
        self.assertEqual(got['銀行Q'], {'name': '銀行Q', 'value_jpy': 50})

    def test_parser_output_is_unchanged_unless_asked(self):
        got = accounts.parse_accounts_from_text(self.TWO_SAME, all_balances=True)
        self.assertTrue(all('row_count' not in r for r in got))

    def test_same_name_on_a_screen_twice_is_unresolved_not_the_larger(self):
        za = liquidity.parse_accounts([self.TWO_SAME])
        unresolved = []
        hits = liquidity.match_balances(za, [self.row('p', '銀行P (支店'), self.row('q', '銀行Q')], unresolved)
        self.assertEqual([(h['account_id'], h['balance_jpy']) for h in hits], [('q', 50)])
        self.assertEqual(unresolved, [{'account_id': 'p', 'reason': 'duplicate_name', 'candidate_count': 2}])
        self.assertNotIn('銀行P', json.dumps(unresolved, ensure_ascii=False))

    def test_same_name_on_two_different_screens_is_not_a_duplicate(self):
        page = '\n'.join(['銀行P (支店...', '¥100'])
        za = liquidity.parse_accounts([page, page])
        unresolved = []
        hits = liquidity.match_balances(za, [self.row('p', '銀行P (支店')], unresolved)
        self.assertEqual([(h['account_id'], h['balance_jpy']) for h in hits], [('p', 100)])
        self.assertEqual(unresolved, [])

    def test_duplicate_mark_survives_merging_screens(self):
        za = liquidity.parse_accounts(['\n'.join(['銀行P (支店...', '¥100']), self.TWO_SAME])
        unresolved = []
        liquidity.match_balances(za, [self.row('p', '銀行P (支店')], unresolved)
        self.assertEqual([u['reason'] for u in unresolved], ['duplicate_name'])

    def test_unique_names_are_unchanged(self):
        za = liquidity.parse_accounts([SCREEN])
        self.assertTrue(all('row_count' not in a for a in za))


DAY = date(2026, 1, 7)  # 水曜。週は 1/5〜1/11
REPO = Path(__file__).resolve().parents[2]
SECRET = 'example-service-role'
CASHFLOW = '収入 ¥10,000\n支出 ¥4,000\nクレジットカード ¥1,500'
PAGES = ['見本銀行(個人)\n¥5,000\n見本の財布\n¥-200', '見本銀行(個人)\n¥5,000']
EXAMPLE_ACCOUNTS = REPO / 'config' / 'jarvis_liquidity_accounts.example.yaml'


class FakeDb:
    """表ごとに行を持つだけの Supabase の代わり。upsert した行は読み戻せる。"""

    def __init__(self, accounts, corrupt=False):
        self.rows = {'liquidity_accounts': accounts}
        self.conflicts, self.corrupt = {}, corrupt

    def table(self, name):
        return FakeQuery(self, name)


class FakeQuery:
    def __init__(self, db, name):
        self.db, self.name, self.filters, self.new = db, name, {}, None

    def select(self, *_):
        return self

    order = limit = select

    def eq(self, key, value):
        self.filters[key] = value
        return self

    def upsert(self, row, on_conflict):
        self.new, self.db.conflicts[self.name] = dict(row), on_conflict
        return self

    def execute(self):
        rows = self.db.rows.setdefault(self.name, [])
        if self.new is not None:
            if self.db.corrupt and 'balance_jpy' in self.new:
                self.new['balance_jpy'] += 1
            rows.append(self.new)
            return types.SimpleNamespace(data=[self.new])
        return types.SimpleNamespace(
            data=[r for r in rows if all(r.get(k) == v for k, v in self.filters.items())])


class MainCase(unittest.TestCase):
    """設定は self.conf だけから読む。DB とブラウザは、差し替えない限り触れば失敗。"""

    def setUp(self):
        self.conf = {}
        for p in (
            patch.object(liquidity, 'personal_value', lambda key: self.conf.get(key, '')),
            patch.object(liquidity, 'today_jst', lambda: DAY),
            patch.object(liquidity, 'sb_client', side_effect=AssertionError('DB に触った')),
            patch.object(liquidity, 'fetch_screens', side_effect=AssertionError('Zaim を開いた')),
            patch.dict(sys.modules, {'jarvis_zaim_mhi_balance': accounts}),
        ):
            p.start()
            self.addCleanup(p.stop)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)

    def write(self, name, text):
        path = self.tmp / name
        path.write_text(text, encoding='utf-8')
        return str(path)

    def run_main(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = liquidity.main(list(argv))
        return code, out.getvalue(), err.getvalue()


class SettingsTests(MainCase):
    def test_defaults(self):
        self.assertEqual(liquidity.load_settings(), liquidity.Settings())

    def test_values_are_read_from_config(self):
        self.conf = {'LIQUIDITY_PAGE_TIMEOUT_MS': '90000', 'LIQUIDITY_LIST_WAIT_MS': '0'}
        s = liquidity.load_settings()
        self.assertEqual((s.page_timeout_ms, s.accounts_wait_ms, s.list_wait_ms), (90000, 2000, 0))

    def test_bad_numbers_stop_with_the_key_name_only(self):
        for key, raw in (('LIQUIDITY_PAGE_TIMEOUT_MS', '0'), ('LIQUIDITY_LIST_WAIT_MS', 'abc'),
                         ('LIQUIDITY_ACCOUNTS_WAIT_MS', '-1')):
            with self.subTest(key=key):
                self.conf = {key: raw}
                code, out, _ = self.run_main('--dry-run', '--json')
                reason = json.loads(out)['reason']
                self.assertEqual(code, 1)
                self.assertIn(key, reason)
                self.assertNotIn('abc', reason)

    def test_check_config_hides_values(self):
        self.conf = {'JARVIS_SUPABASE_SERVICE_ROLE_KEY': SECRET, 'ZAIM_PASSWORD': 'example-pass',
                     'LIQUIDITY_ACCOUNTS_FILE': '/tmp/himitsu.yaml'}
        code, out, _ = self.run_main('--check-config')
        self.assertEqual(code, 0)
        report = json.loads(out)
        self.assertEqual(report['JARVIS_SUPABASE_SERVICE_ROLE_KEY'], '設定あり')
        self.assertEqual(report['ZAIM_LOGIN_EMAIL'], '未設定')
        for hidden in (SECRET, 'example-pass', 'himitsu'):
            self.assertNotIn(hidden, out)

    def test_example_env_lists_every_key(self):
        text = (REPO / 'config' / 'jarvis_liquidity_weekly.example.env').read_text(encoding='utf-8')
        names = [f'LIQUIDITY_{n.upper()}' for n in liquidity.Settings.__dataclass_fields__]
        for key in (*liquidity.SECRET_KEYS, *liquidity.LOGIN_KEYS, *names):
            self.assertIn(f'{key}=', text)
        for key in (*liquidity.SECRET_KEYS, *liquidity.LOGIN_KEYS):
            self.assertIn(f'{key}=\n', text)


class DryRunTests(MainCase):
    def dry(self, screens, *extra):
        path = self.write('s.json', json.dumps(screens, ensure_ascii=False))
        return self.run_main('--dry-run', '--screen-json', path, *extra)

    def test_offline_run_matches_the_example_accounts(self):
        code, out, _ = self.dry({'pages': PAGES, 'cashflow': CASHFLOW},
                                '--accounts-file', str(EXAMPLE_ACCOUNTS), '--json')
        self.assertEqual(code, 0)
        got = json.loads(out)
        self.assertEqual({b['account_id']: b['balance_jpy'] for b in got['balances']},
                         {'example_bank': 5000, 'example_wallet': -200})
        self.assertEqual((got['zaim_accounts'], got['matched'], got['dry_run']), (2, 2, True))
        cf = got['cashflow']
        self.assertEqual((cf['week_start'], cf['income_jpy'], cf['expense_jpy'], cf['credit_spend_jpy'], cf['note']),
                         ('2026-01-05', 10000, 4000, 1500, 'week 2026-01-05〜2026-01-07'))
        self.assertNotIn('numeric_readbacks', got)

    def test_accounts_file_can_come_from_config(self):
        self.conf = {'LIQUIDITY_ACCOUNTS_FILE': str(EXAMPLE_ACCOUNTS)}
        _, out, _ = self.dry({'pages': PAGES}, '--json')
        self.assertEqual(json.loads(out)['matched'], 2)

    def test_without_accounts_file_nothing_is_matched_and_it_says_so(self):
        code, out, err = self.dry({'pages': PAGES}, '--json')
        self.assertEqual((code, json.loads(out)['matched']), (0, 0))
        self.assertIn('--accounts-file', err)

    def test_text_output(self):
        code, out, _ = self.dry({'pages': PAGES}, '--accounts-file', str(EXAMPLE_ACCOUNTS))
        self.assertEqual(code, 0)
        self.assertIn('読めた口座 2件・照合 2件', out)
        self.assertIn('収支ラベル未検出', out)

    def test_broken_inputs_are_reported_not_raised(self):
        good = self.write('ok.json', json.dumps({'pages': PAGES}))
        for argv in (('--screen-json', str(self.tmp / 'none.json')),
                     ('--screen-json', self.write('a.json', '{')),
                     ('--screen-json', self.write('b.json', '{"pages": "x"}')),
                     ('--screen-json', good, '--accounts-file', str(self.tmp / 'none.yaml')),
                     ('--screen-json', good, '--accounts-file', self.write('c.yaml', 'accounts: [1]')),
                     ('--screen-json', good, '--accounts-file', self.write('d.yaml', 'accounts: [{id: a}]'))):
            with self.subTest(argv=argv):
                code, out, _ = self.run_main('--dry-run', '--json', *argv)
                self.assertEqual((code, json.loads(out)['status']), (1, 'error'))

    def test_trial_inputs_are_refused_without_dry_run(self):
        for flag in ('--screen-json', '--accounts-file'):
            with self.subTest(flag=flag), self.assertRaises(SystemExit) as got:
                self.run_main(flag, 'x')
            self.assertEqual(got.exception.code, 2)


class SaveTests(MainCase):
    ACCOUNTS = [
        {'id': 'bank_a', 'name': 'A', 'kind': 'bank', 'zaim_match': '見本銀行', 'active': True},
        {'id': 'wallet', 'name': 'W', 'kind': 'cash', 'zaim_match': '見本の財布', 'active': True},
        {'id': 'bank_z', 'name': 'Z', 'kind': 'bank', 'zaim_match': '無い銀行', 'active': True},
        {'id': 'card_c', 'name': 'C', 'kind': 'card', 'zaim_match': '見本カード', 'active': True},
        {'id': 'closed', 'name': 'X', 'kind': 'bank', 'zaim_match': '見本', 'active': False},
    ]
    SCREENS = {'pages': PAGES + ['見本カード\n¥-900'], 'cashflow': CASHFLOW}

    def save(self, db, *argv, screens=None):
        calls = []

        def fetch(settings, day, *, headless):
            print('session saved')
            calls.append(headless)
            return screens or self.SCREENS

        with patch.object(liquidity, 'sb_client', lambda: db), patch.object(liquidity, 'fetch_screens', fetch):
            return (*self.run_main('--json', *argv), calls)

    def test_saves_balances_and_week_and_reports_readbacks(self):
        db = FakeDb(self.ACCOUNTS)
        code, out, err, calls = self.save(db)
        self.assertEqual(code, 0)
        got = json.loads(out)  # ログインの表示が混ざれば読めない
        self.assertIn('session saved', err)
        self.assertEqual({r['account_id']: (r['as_of'], r['balance_jpy']) for r in db.rows['liquidity_snapshots']},
                         {'bank_a': ('2026-01-07', 5000), 'wallet': ('2026-01-07', -200)})
        self.assertEqual({k: v['status'] for k, v in got['numeric_readbacks'].items()},
                         {'bank_a': 'verified', 'wallet': 'verified', 'bank_z': 'not_collected'})
        week, = db.rows['cashflow_week_summaries']
        self.assertEqual((week['week_start'], week['income_jpy'], week['expense_jpy']), ('2026-01-05', 10000, 4000))
        self.assertEqual(db.conflicts, {'liquidity_snapshots': 'account_id,as_of',
                                        'cashflow_week_summaries': 'week_start'})
        self.assertEqual(calls, [True])  # 既定は画面なし

    def test_headed_only_when_asked(self):
        self.assertEqual(self.save(FakeDb(self.ACCOUNTS), '--headed')[3], [False])

    def test_mismatched_readback_is_an_error(self):
        with self.assertRaises(RuntimeError):
            self.save(FakeDb(self.ACCOUNTS, corrupt=True))

    def test_missing_db_settings_stop_before_zaim(self):
        self.conf = {'JARVIS_SUPABASE_URL': 'https://example.invalid'}
        with patch.object(liquidity, 'sb_client', REAL_SB_CLIENT):
            code, out, _ = self.run_main('--json')
        self.assertEqual(code, 1)
        self.assertIn('JARVIS_SUPABASE_SERVICE_ROLE_KEY', json.loads(out)['reason'])

    def test_zaim_failure_writes_nothing(self):
        db = FakeDb(self.ACCOUNTS)
        with patch.object(liquidity, 'sb_client', lambda: db), \
                patch.object(liquidity, 'fetch_screens', side_effect=RuntimeError('login failed')):
            code, out, _ = self.run_main('--json')
        self.assertEqual((code, json.loads(out)), (1, {'status': 'error', 'reason': 'login failed'}))
        self.assertEqual(list(db.rows), ['liquidity_accounts'])


class CashflowTests(unittest.TestCase):
    def test_zero_expense_total_is_kept(self):
        self.assertEqual(liquidity.parse_cashflow('支払総額 ¥0\n使った総額 ¥9', DAY)['expense_jpy'], 0)

    def test_sunday_covers_the_whole_week(self):
        self.assertIn('2026-01-05〜2026-01-11', liquidity.parse_cashflow('', date(2026, 1, 11))['note'])


class FetchTests(unittest.TestCase):
    """fetch_screens を偽の Zaim と Playwright で動かす。"""

    def fetch(self, bodies, conf=None, headless=True):
        seen = {'urls': [], 'waits': [], 'saved': 0}

        class Page:
            def goto(self, url, wait_until, timeout):
                seen['urls'].append((url, timeout))
                self.url = url
                if bodies.get(url) is RuntimeError:
                    raise RuntimeError('boom')

            def wait_for_timeout(self, ms):
                seen['waits'].append(ms)

            def inner_text(self, _):
                return bodies.get(self.url, '')

        zaim = types.ModuleType('zaim_budget_apply')
        zaim.STORAGE_STATE = Path('/nonexistent')
        zaim.DEFAULT_LOGIN_EMAIL, zaim.DEFAULT_LOGIN_PASSWORD = 'default@example.com', ''
        zaim.open_browser_context = lambda pw, **kw: (seen.update(open=kw), (None, 'ctx', None))[1]
        zaim.get_work_page = lambda ctx: Page()
        zaim.ensure_logged_in = lambda page, **kw: seen.update(login=kw)
        zaim.save_storage_state = lambda ctx: seen.update(saved=1)
        api = types.ModuleType('playwright.sync_api')
        api.sync_playwright = contextlib.nullcontext
        with patch.dict(sys.modules, {'zaim_budget_apply': zaim, 'playwright': types.ModuleType('playwright'),
                                      'playwright.sync_api': api}), \
                patch.object(liquidity, 'personal_value', lambda k: (conf or {}).get(k, '')):
            got = liquidity.fetch_screens(liquidity.Settings(page_timeout_ms=7, accounts_wait_ms=1, list_wait_ms=2),
                                          DAY, headless=headless)
        return got, seen

    LIST = 'https://zaim.net/list?start_date=2026-01-05&end_date=2026-01-07'
    MONEY = 'https://zaim.net/money?start_date=2026-01-05&end_date=2026-01-07'

    def test_reads_accounts_then_the_week_without_a_screen(self):
        got, seen = self.fetch({'https://zaim.net/home': 'H', 'https://zaim.net/accounts': 'A', self.LIST: '収入 ¥1'})
        self.assertEqual(got, {'pages': ['H', 'A'], 'cashflow': '収入 ¥1'})
        self.assertEqual(seen['urls'], [(u, 7) for u in (*liquidity.ACCOUNT_PAGES, self.LIST)])
        self.assertEqual((seen['waits'], seen['saved']), ([1, 1, 2], 1))
        self.assertTrue(seen['open']['headless'])
        self.assertIsNone(seen['open']['connect_cdp'])

    def test_falls_back_to_the_next_list_page(self):
        got, seen = self.fetch({self.LIST: RuntimeError, self.MONEY: '支出 ¥2'})
        self.assertEqual(got['cashflow'], '支出 ¥2')
        self.assertEqual(seen['urls'][-1][0], self.MONEY)

    def test_login_comes_from_config_and_never_waits_for_a_person(self):
        _, seen = self.fetch({}, {'ZAIM_LOGIN_EMAIL': 'a@example.com', 'ZAIM_PASSWORD': 'example-pass'})
        login = seen['login']
        self.assertEqual((login['email'], login['password'], login['manual']), ('a@example.com', 'example-pass', False))
        self.assertEqual(self.fetch({})[1]['login']['email'], 'default@example.com')


if __name__ == '__main__':
    unittest.main()
