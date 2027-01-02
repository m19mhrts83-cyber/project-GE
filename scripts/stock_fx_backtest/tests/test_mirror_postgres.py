"""DDL/RLS and as-of outcomes on CI-only PostgreSQL; never connect to a real project."""
import os,json,unittest,urllib.parse
from stock_fx_backtest.earnings.mirror_schema import ddl,specification
from stock_fx_backtest.earnings import screen_schema

DSN=os.environ.get('EARNINGS_TEST_POSTGRES_DSN')

@unittest.skipUnless(DSN,'ephemeral PostgreSQL fixture only')
class PostgreSQLMirrorTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import psycopg
        parsed=urllib.parse.urlsplit(DSN)
        if parsed.hostname not in ('localhost','127.0.0.1') or parsed.path!='/earnings_test':
            raise RuntimeError('Only the localhost earnings_test fixture is permitted')
        cls.db=psycopg.connect(DSN,autocommit=True)
        for role,extra in [('anon',''),('authenticated',''),('service_role','BYPASSRLS')]:
            cls.db.execute(f'CREATE ROLE {role} NOLOGIN {extra}')
        cls.db.execute('CREATE TABLE public.fixture_canary(value text)')
        cls.db.execute('GRANT SELECT ON public.fixture_canary TO authenticated')
        # Supabase may have broad inherited defaults. The new schema must
        # explicitly remove those grants from its newly created objects.
        cls.db.execute('ALTER DEFAULT PRIVILEGES FOR ROLE postgres GRANT ALL ON TABLES TO service_role')
        cls.db.execute('ALTER DEFAULT PRIVILEGES FOR ROLE postgres GRANT SELECT ON TABLES TO authenticated')
        cls.db.execute(ddl())
        cls.db.execute(screen_schema.ddl())
        # A row mirrored before 004 must still pass an identical re-send after it.
        spec=screen_schema.specification(3)['screen_items'];old={c:'x' if c in spec['notnull'] else None for c in spec['columns']}
        send=lambda r,pk:cls.db.execute(f"INSERT INTO earnings.screen_items ({','.join(r)}) VALUES ({','.join(['%s']*len(r))}) ON CONFLICT ({','.join(pk)}) DO UPDATE SET "+','.join(f'{c}=excluded.{c}' for c in r),list(r.values()))
        send(old,spec['pk']);cls.db.execute(screen_schema.ddl_004());cls.db.execute(screen_schema.ddl_005());cls.db.execute(screen_schema.ddl_006());send({c:old.get(c) for c in screen_schema.specification()['screen_items']['columns']},spec['pk'])
    @classmethod
    def tearDownClass(cls):cls.db.close()
    def setUp(self):
        self.db.execute('RESET ROLE')
        self.db.execute('TRUNCATE '+','.join('earnings."'+n+'"' for n in [*specification(),*screen_schema.specification()])+' CASCADE')
    def tearDown(self):self.db.execute('RESET ROLE')
    def test_all_rls_no_client_privileges_public_unchanged(self):
        rows=self.db.execute("SELECT relrowsecurity,relforcerowsecurity FROM pg_class c JOIN pg_namespace n ON c.relnamespace=n.oid WHERE n.nspname='earnings' AND c.relkind='r'").fetchall()
        self.assertEqual(len(rows),24+11);self.assertTrue(all(a and b for a,b in rows))
        self.assertEqual(self.db.execute("SELECT count(*) FROM pg_policies WHERE schemaname='earnings'").fetchone()[0],0)
        self.assertFalse(self.db.execute("SELECT has_table_privilege('service_role','earnings.companies','DELETE')").fetchone()[0])
        for role in ('anon','authenticated'):
            self.db.execute('SET ROLE '+role)
            for object_name in ('companies','snapshot_outcomes','screen_companies','screen_candidates','screen_signals','screen_lists','screen_valuations','screen_ranks','screen_credit','screen_trials'):
                with self.assertRaises(Exception):self.db.execute('SELECT * FROM earnings.'+object_name)
            self.db.execute('RESET ROLE')
        self.db.execute('SET ROLE authenticated');self.db.execute('SELECT * FROM public.fixture_canary')
    def test_service_role_and_immutable_success(self):
        self.db.execute('SET ROLE service_role')
        self.db.execute("INSERT INTO earnings.companies VALUES ('fiction',%s)",(json.dumps(dict(role='observe')),))
        row=('2020-01-02','fiction','price','succeeded','2020-01-02T12:00:00+00:00','https://example.org','v1','{}')
        self.db.execute('INSERT INTO earnings.daily_observations VALUES (%s,%s,%s,%s,%s,%s,%s,%s)',row)
        self.db.execute("UPDATE earnings.daily_observations SET version='changed', status='failed'")
        self.assertEqual(self.db.execute('SELECT status,version FROM earnings.daily_observations').fetchone(),('succeeded','v1'))
        self.db.execute("INSERT INTO earnings.daily_attempts VALUES ('a','2020-01-02','fiction','price','2020-01-02T12:00:00+00:00','succeeded','{}')")
        with self.assertRaises(Exception):self.db.execute("UPDATE earnings.daily_attempts SET payload='changed'")
        with self.assertRaises(Exception):self.db.execute('DELETE FROM earnings.daily_attempts')
    def test_screen_tables_keep_evidence_and_allow_company_updates(self):
        self.db.execute('SET ROLE service_role')
        self.db.execute("INSERT INTO earnings.screen_companies VALUES ('E1','1.T','fiction','x','observe','1','1','v')")
        self.db.execute("UPDATE earnings.screen_companies SET candidate_allowed='0'")
        self.db.execute("INSERT INTO earnings.screen_candidates VALUES ('2020-01','E1','1','1.T','0.5','b','final','p','p','t')")
        # A repeated identical row is accepted; a changed one is not.
        self.db.execute("UPDATE earnings.screen_candidates SET rank='1'")
        with self.assertRaises(Exception):self.db.execute("UPDATE earnings.screen_candidates SET rank='2'")
        # A redo of the same evidence is a new row; editing the old one is refused.
        def row(name,**given):
            spec=screen_schema.specification()[name];r={c:'x' if c in spec['notnull'] else None for c in spec['columns']}|given;pk=','.join(spec['pk'])
            self.db.execute(f"INSERT INTO earnings.{name} ({','.join(r)}) VALUES ({','.join(['%s']*len(r))}) ON CONFLICT ({pk}) DO UPDATE SET "+','.join(f'{c}=excluded.{c}' for c in r),list(r.values()))
        for name,column in (('screen_metrics','roe'),('screen_items','sales'),('screen_signals','missing')):
            row(name,computed_at='1',**{column:'0.1'});row(name,computed_at='1',**{column:'0.1'});row(name,computed_at='2',**{column:'0.2'})
            self.assertEqual(self.db.execute(f"SELECT count(*) FROM earnings.{name} WHERE {column} IN ('0.1','0.2')").fetchone()[0],2)
            with self.assertRaises(Exception):row(name,computed_at='1',**{column:'0.3'})
        for name,column in (('screen_ranks','mark'),('screen_credit','cash'),('screen_trials','net_pct')):
            row(name);row(name)
            with self.assertRaises(Exception):row(name,**{column:'changed'})
        row('screen_runs')
        with self.assertRaises(Exception):row('screen_runs',finished_at='later')
        for name in screen_schema.specification():
            with self.assertRaises(Exception):self.db.execute('DELETE FROM earnings.'+name)
    def test_outcome_never_uses_a_later_backfill_for_baseline(self):
        self.db.execute("INSERT INTO earnings.companies VALUES ('fiction',%s),('excluded',%s)",(json.dumps(dict(role='observe')),json.dumps(dict(role='exclude'))))
        for company in ('fiction','excluded'):
            self.db.execute("INSERT INTO earnings.daily_observations VALUES ('2020-01-02',%s,'score','succeeded','2020-01-02T12:00:00+00:00','https://example.org','v1','{}')",(company,))
        for ident,session,at,close in [('base','2020-01-01','2020-01-02T10:00:00+00:00',100),('late','2020-01-02','2020-01-10T10:00:00+00:00',999),('out','2020-01-09','2020-01-10T10:00:00+00:00',110)]:
            self.db.execute("INSERT INTO earnings.daily_attempts VALUES (%s,'2020-01-02','fiction','price',%s,'succeeded',%s)",(ident,at,json.dumps(dict(trade_date=session,close=str(close)))))
        r=self.db.execute('SELECT baseline_close,outcome_close,raw_price_return FROM earnings.snapshot_outcomes WHERE horizon_calendar_days=7').fetchone()
        self.assertEqual(r[0],100);self.assertEqual(r[1],110);self.assertAlmostEqual(float(r[2]),0.1)
        self.assertEqual(self.db.execute("SELECT count(*) FROM earnings.snapshot_outcomes WHERE company_id='excluded'").fetchone()[0],0)
