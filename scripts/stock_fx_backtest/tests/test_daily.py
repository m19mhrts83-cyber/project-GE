"""Offline daily evidence, using synthetic issuers only."""
import json
import tempfile
import unittest
import urllib.request
from datetime import datetime,timezone
from pathlib import Path
from unittest.mock import Mock,patch
from stock_fx_backtest.tests.test_earnings import universe
from stock_fx_backtest.earnings.model import digest
from stock_fx_backtest.earnings.store import Repository
from stock_fx_backtest.earnings.daily import HTTP,Daily,FetchError,SafeRedirect,extract_guidance,init_daily,latest_trade_date,latest_available_date,read_massive_key,record,run_part,save_response
from stock_fx_backtest.earnings.credentials import read_sec_contact,SECRedirect
from stock_fx_backtest.earnings.history import ingest_bars,ingest_events
from stock_fx_backtest.earnings.schedule import make_plist

def response(data):
    body=json.dumps(data).encode()
    return dict(body=body,url='https://example.org/data',sha256=digest(body),retrieved_at='2026-12-15T00:00:00+00:00',content_type='application/json')

class DailyTest(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.repo=Repository(Path(self.tmp.name)/'state',universe())
        init_daily(self.repo)
    def tearDown(self):
        self.repo.close()
        self.tmp.cleanup()
    def test_literal_key(self):
        p=Path(self.tmp.name)/'secret'
        p.write_text('OTHER=unrelated\nexport MASSIVE_API_KEY="fiction-key"\n')
        self.assertEqual(read_massive_key(p),'fiction-key')
        p.write_text('MASSIVE_API_KEY=$(echo fictional)\n')
        self.assertIsNone(read_massive_key(p))
        self.assertIsNone(read_massive_key(p.with_name('absent')))
    def test_close_date(self):
        for at,expected in [('2026-12-14T22:30:00+00:00','2026-12-14'),('2026-07-13T22:30:00+00:00','2026-07-13'),('2026-12-14T15:00:00+00:00','2026-12-11')]:
            self.assertEqual(str(latest_trade_date(datetime.fromisoformat(at))),expected)
        self.assertEqual(str(latest_available_date(datetime.fromisoformat('2026-12-14T22:30:00+00:00'))),'2026-12-11')
        self.assertEqual(str(latest_available_date(datetime.fromisoformat('2026-12-15T01:16:00+00:00'))),'2026-12-14')
        for at in ('2026-12-15T01:30:00+00:00','2026-07-14T01:30:00+00:00'):
            clock=datetime.fromisoformat(at)
            self.assertEqual(latest_available_date(clock),latest_trade_date(clock))
    def test_failure_retry_success_frozen(self):
        def fail(): raise FetchError('HTTP_403')
        run_part(self.repo,'2026-12-15','c2','price',fail)
        good=Mock(return_value=dict(status='succeeded',version='v1',source_url='https://example.org'))
        run_part(self.repo,'2026-12-15','c2','price',good)
        run_part(self.repo,'2026-12-15','c2','price',good)
        self.assertEqual(good.call_count,1)
        self.assertEqual(self.repo.db.execute('select count(*) from daily_attempts').fetchone()[0],2)
        self.assertEqual(self.repo.db.execute('select count(*) from daily_observations').fetchone()[0],1)
    def test_final_capture_retains_early_attempt(self):
        record(self.repo,'2026-12-15','c2','price',dict(status='succeeded',version='old'))
        self.repo.daily_refresh=True
        run_part(self.repo,'2026-12-15','c2','price',lambda:dict(status='succeeded',version='new'))
        self.assertEqual(self.repo.db.execute('select version from daily_observations').fetchone()[0],'new')
        self.assertEqual(self.repo.db.execute('select count(*) from daily_attempts').fetchone()[0],2)
    def test_excluded_aliases_rejected(self):
        for i in range(7):
            for alias in (f'Old Synthetic {i}',f'Successor Synthetic {i}'):
                with self.assertRaises(ValueError):
                    Daily(self.repo,dict(companies=[alias],price_companies=[]),Mock(),'2026-12-15')
    def test_guidance_pending_and_ambiguous_untyped(self):
        g=extract_guidance([(1,'FY 2027 guidance: adjusted EPS $4.50 to $5.00')],'https://example.org','v')[0]
        self.assertEqual(g['amount']['low'],'4.50')
        self.assertEqual(g['amount']['high'],'5.00')
        self.assertEqual(g['status'],'extracted')
        for line in ('Revenue outlook $3 billion; net income $1 billion','Revenue actual $3 billion; revenue guidance $4 billion'):
            self.assertIsNone(extract_guidance([(1,line)],'https://example.org','v')[0]['amount'])
    def test_no_credential_redirect(self):
        r=urllib.request.Request('https://api.massive.com/x',headers={'Authorization':'Bearer fictional'})
        with self.assertRaises(FetchError): SafeRedirect().redirect_request(r,None,302,'',{},'https://example.org/x')
    def test_partial_failure_continues(self):
        http=Mock(key=None)
        http.get.side_effect=FetchError('HTTP_403')
        d=Daily(self.repo,dict(companies=['c0'],price_companies=['c2']),http,'2026-12-15')
        r=d.run(Path(self.tmp.name)/'reports')
        self.assertEqual(r['totals'],dict(succeeded=1,pending=4,failed=1))
        self.assertEqual(r['ai_calls'],0)
        self.assertEqual(r['score_pending'],1)
        self.assertEqual(self.repo.db.execute('select count(*) from daily_observations where source_url is null or version is null or acquired_at is null').fetchone()[0],0)
    def test_native_history_never_fills(self):
        c=self.repo.universe.resolve('c2')
        t=int(datetime(2026,12,7,2,tzinfo=timezone.utc).timestamp()*1000)
        r=response(dict(status='OK',ticker='SYNTH',adjusted=False,results=[dict(t=t,o=10,h=12,l=9,c=11)]))
        self.assertEqual(ingest_bars(self.repo,c,r),['2026-12-07'])
        ingest_bars(self.repo,c,r)
        rows=self.repo.db.execute('select payload from market_history').fetchall()
        self.assertEqual(len(rows),1)
        self.assertFalse(json.loads(rows[0][0])['fill_eligible'])
        self.assertEqual(self.repo.db.execute('select count(*) from prices').fetchone()[0],0)
        with self.assertRaises(FetchError): ingest_bars(self.repo,c,response(dict(ticker='SYNTH',adjusted=True,results=[])))
        with self.assertRaises(FetchError): ingest_events(self.repo,c,'dividend',response(dict(status='ERROR',results=[])))
        with self.assertRaises(FetchError): ingest_events(self.repo,c,'dividend',response(dict(results=[dict(ticker='OTHER',ex_dividend_date='2026-12-01',cash_amount=1)])))
    def test_daily_original_backup(self):
        raw=save_response(self.repo,response(dict(fictional=True)))
        backup=self.repo.backup(Path(self.tmp.name)/'backup')
        restored=Repository.restore(backup,Path(self.tmp.name)/'restore',self.repo.universe)
        try: self.assertEqual((restored.root/raw).read_bytes(),(self.repo.root/raw).read_bytes())
        finally: restored.close()
    def test_launchd_schedule(self):
        p=Path('/fictional/private')
        v=make_plist(p/'venv/bin/python',p/'runtime',p,p/'u',p/'c',p/'reports',p/'secret')
        self.assertEqual(v['StartCalendarInterval'],dict(Hour=10,Minute=30))
        self.assertEqual(v['EnvironmentVariables']['TZ'],'Asia/Tokyo')
        self.assertFalse(v['RunAtLoad'])
        self.assertEqual(v['Umask'],0o077)
    def test_sec_filters_future_and_non_earnings_retries_raw_and_exhibit(self):
        c=dict(self.repo.universe.resolve('c2'),cik='123')
        recent=dict(accessionNumber=['0000000123-26-000001','0000000123-26-000002','0000000123-26-000003'],
                    form=['8-K','8-K','10-Q'],items=['2.02','5.02',''],
                    acceptanceDateTime=['2026-12-13T23:00:00Z','2026-12-14T23:00:00Z','2026-12-20T23:00:00Z'],
                    primaryDocument=['earnings.htm','other.htm','future.htm'],reportDate=['2026-09-30']*3)
        older=dict(accessionNumber='0000000123-26-000000',form='8-K',items='2.02',acceptanceDateTime='2026-12-01T23:00:00Z',primaryDocument='older.htm',reportDate='2026-06-30')
        for key,value in older.items(): recent[key].append(value)
        sub=dict(cik=123,tickers=['SYNTH'],filings=dict(recent=recent))
        http=Mock(key=None)
        def get(url):
            if 'data.sec.gov' in url: return response(sub)
            raise FetchError('HTTP_403')
        http.get.side_effect=get
        d=Daily(self.repo,dict(companies=[],price_companies=[]),http,'2026-12-15',clock=datetime(2026,12,15,tzinfo=timezone.utc))
        self.assertEqual(d.submissions(c)['status'],'failed')
        self.assertEqual(self.repo.db.execute('select count(*) from daily_announcements').fetchone()[0],1)
        def recovered(url):
            if 'data.sec.gov' in url: return response(sub)
            body=(b'<a href="ex99-1.htm">Exhibit 99.1</a>' if url.endswith('earnings.htm') else b'<p>FY 2027 guidance EPS $4 to $5</p>')
            return dict(body=body,url=url,sha256=digest(body),retrieved_at='2026-12-15T00:00:00+00:00',content_type='text/html')
        http.get.side_effect=recovered
        r=d.submissions(c)
        self.assertEqual(r['retry_documents'],1)
        self.assertEqual(r['status'],'succeeded')
        self.assertEqual(len(r['documents']),2)
        self.assertEqual(self.repo.db.execute('select count(*) from daily_guidance').fetchone()[0],1)
        self.assertEqual(d.submissions(c)['documents'],[])
        http.sec_contact=None
        pending=d.submissions(c)
        self.assertEqual(pending['status'],'pending')
        self.assertEqual(pending['reason'],'sec_contact_unset')

    def test_contact_read_without_evaluation_and_environment_precedence(self):
        contact='fiction'+'@'+'example.invalid'
        p=Path(self.tmp.name)/'contact'
        p.write_text('SEC_CONTACT_EMAIL="'+contact+'"\n')
        with patch.dict('os.environ',{},clear=True):
            self.assertEqual(read_sec_contact(p),contact)
            p.write_text('SEC_CONTACT_EMAIL=$(fiction)\n')
            self.assertIsNone(read_sec_contact(p))
        with patch.dict('os.environ',{'SEC_CONTACT_EMAIL':contact},clear=True):
            self.assertEqual(read_sec_contact(p),contact)
        with patch.dict('os.environ',{'SEC_CONTACT_EMAIL':contact+'\nInjected: yes'},clear=True):
            self.assertIsNone(read_sec_contact(p))

    def test_contact_headers_only_to_sec_and_never_in_response_storage(self):
        contact='fiction'+'@'+'example.invalid'
        requests=[]
        def opened(req,timeout):
            requests.append(req)
            r=Mock()
            r.geturl.return_value=req.full_url
            r.read.return_value=b'{}'
            r.headers={'Content-Type':'application/json'}
            r.__enter__=Mock(return_value=r)
            r.__exit__=Mock(return_value=False)
            return r
        h=HTTP('fiction-key',contact)
        with patch('urllib.request.OpenerDirector.open',side_effect=opened),patch('time.sleep'):
            for url in ('https://data.sec.gov/x','https://www.sec.gov/Archives/x','https://api.massive.com/x','https://example.org/x'):
                r=h.get(url)
                self.assertNotIn(contact,json.dumps({k:v for k,v in r.items() if k!='body'}))
        self.assertTrue(all(contact in r.headers['User-agent'] for r in requests[:2]))
        self.assertTrue(all(contact not in r.headers['User-agent'] for r in requests[2:]))
        self.assertIn('sec',h.last)
        with patch('urllib.request.OpenerDirector.open') as opened:
            with self.assertRaisesRegex(FetchError,'sec_contact_unset'):
                HTTP().get('https://www.sec.gov/Archives/x')
            opened.assert_not_called()
        req=requests[0]
        with self.assertRaises(FetchError):
            SafeRedirect().redirect_request(req,None,302,'',{},'https://example.org/x')
        with self.assertRaises(ValueError):
            SECRedirect().redirect_request(req,None,302,'',{},'https://example.org/x')
        leaked=Mock()
        leaked.__enter__=Mock(return_value=leaked)
        leaked.__exit__=Mock(return_value=False)
        leaked.geturl.return_value='https://data.sec.gov/x'
        leaked.read.return_value=contact.encode()
        leaked.headers={}
        with patch('urllib.request.OpenerDirector.open',return_value=leaked),patch('time.sleep'):
            with self.assertRaisesRegex(FetchError,'contact_in_response_rejected'):
                h.get('https://data.sec.gov/x')

    def test_public_csv_transport_is_bounded_keyless_and_does_not_follow_redirects(self):
        from stock_fx_backtest.earnings.public_csv import fetch_fred_csv
        url='https://fred.stlouisfed.org/graph/fredgraph.csv?id=DEXJPUS'
        with patch('subprocess.run',return_value=Mock(returncode=0,stdout=b'observation_date,DEXJPUS\n2026-12-18,123\n\n200')) as run:
            result=HTTP('fiction-key','fiction'+'@'+'example.invalid').get(url)
            self.assertEqual(result['content_type'],'text/csv')
            args=run.call_args.args[0]
            self.assertEqual(args[:2],['curl','--disable'])
            self.assertNotIn('--location',args)
            self.assertNotIn('fiction-key',' '.join(args))
            self.assertNotIn('@',' '.join(args))
        with self.assertRaises(ValueError): fetch_fred_csv('https://example.org/data')
        with patch('subprocess.run',return_value=Mock(returncode=0,stdout=b'blocked\n302')):
            with self.assertRaisesRegex(FetchError,'public_csv_transport_unavailable'):
                HTTP().get(url)

    def test_fx_preserves_actual_observation_and_retrieval_lag(self):
        http=Mock()
        r=response({});r['body']=b'observation_date,DEXJPUS\n2026-12-18,123.5\n2026-12-19,.\n2026-12-28,999\n'
        http.get.return_value=r
        d=Daily(self.repo,dict(companies=[],price_companies=[]),http,'2026-12-26',clock=datetime(2026,12,26,tzinfo=timezone.utc))
        result=d.fx()
        self.assertEqual(result['observation_date'],'2026-12-18')
        self.assertEqual(result['available_at'],r['retrieved_at'])
        self.assertEqual(result['value'],'123.5')

    def test_ir_access_denial_is_explicit_pending_not_empty_success(self):
        http=Mock();http.get.side_effect=FetchError('HTTP_403')
        d=Daily(self.repo,dict(companies=['c0'],price_companies=[],ir={'c0':{'url':'https://example.org/ir'}}),http,'2026-12-26')
        result=d.ir(self.repo.universe.resolve('c0'))
        self.assertEqual(result['status'],'pending')
        self.assertIn('access_restricted_403',result['reason'])
        self.assertEqual(result['source_url'],'https://example.org/ir')
        self.assertEqual(self.repo.db.execute('select count(*) from daily_guidance').fetchone()[0],0)
