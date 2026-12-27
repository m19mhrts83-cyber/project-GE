"""Late prices and PER/PBR. Codes, prices and companies here are invented."""
import io,json,tempfile,unittest,urllib.error
from datetime import date,datetime,timezone
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch

from stock_fx_backtest.earnings import screen as sc,screen_prices as sp
from stock_fx_backtest.earnings.screen_schedule import LABEL,PRICE_LABEL,make_price_plist
from stock_fx_backtest.tests.test_screen import NOON,UNIVERSE,FakeClient,master

TODAY=date(2026,12,26);KEY='fiction-key-0123456789'
LIMITS=dict(sp.LIMITS,lookback_days=10)


def bar(code,day,close='800.0',factor='1.0',event=None):
    return dict(Date=day,Code=code,C=close,Vo='100.0',Va='1.0',AdjFactor=factor,ExRT=event)


class Opener:
    """Answers like the service: refuses newer days, empty on holidays, two pages."""
    def __init__(self,newest='2026-10-02',holidays=(),status=None):self.newest=newest;self.holidays=holidays;self.status=status;self.requests=[]
    def open(self,request,timeout):
        self.requests.append(request);day=request.full_url.split('date=')[1][:10]
        code=self.status or (400 if day>self.newest else None)
        if code:raise urllib.error.HTTPError(request.full_url,code,'x'+KEY,{},io.BytesIO(b'x'))
        if day in self.holidays:body=dict(data=[])
        elif 'pagination_key' in request.full_url:body=dict(data=[bar('30010',day)])
        else:body=dict(data=[bar('30000',day)],pagination_key='next+1')
        return io.BytesIO(json.dumps(body).encode())


class PriceIntakeTest(unittest.TestCase):
    def setUp(self):
        t=tempfile.TemporaryDirectory();self.addCleanup(t.cleanup);self.root=Path(t.name).resolve();self.prices=sp.Prices(self.root);self.addCleanup(self.prices.close)
    def client(self,opener,waits=None):return sp.Client(KEY,opener=opener,sleep=(waits.append if waits is not None else lambda s:None))
    def test_whole_days_newest_first_with_all_pages(self):
        o=Opener(holidays=('2026-09-30',));r=self.prices.fetch(self.client(o),TODAY,LIMITS);self.assertIsNone(r['stopped'])
        days=self.prices.sessions();self.assertEqual(max(days),'2026-10-02');self.assertEqual(days['2026-10-02'],2);self.assertEqual(days['2026-09-30'],0);self.assertFalse([d for d in days if date.fromisoformat(d).weekday()>4])
        self.assertIn('date=2026-10-02',o.requests[0].full_url);before=len(o.requests);self.prices.fetch(self.client(o),TODAY,LIMITS);self.assertEqual(len(o.requests),before)
    def test_an_empty_newest_day_is_asked_again(self):
        self.prices.fetch(self.client(Opener(holidays=('2026-10-02',))),TODAY,LIMITS);self.assertIn('2026-10-02',self.prices.wanted(TODAY,10))
        self.prices.fetch(self.client(Opener()),TODAY,LIMITS);self.assertEqual(self.prices.newest(),'2026-10-02')
    def test_day_not_offered_yet_is_skipped_but_refusals_stop(self):
        r=self.prices.fetch(self.client(Opener(newest='2026-10-01')),TODAY,LIMITS);self.assertEqual(self.prices.newest(),'2026-10-01');self.assertIsNone(r['stopped'])
        for status in (401,403,429):
            o=Opener(status=status);r=self.prices.fetch(self.client(o),TODAY,dict(LIMITS,lookback_days=60));self.assertEqual((r['stopped'],len(o.requests)),(f'jquants_http_{status}',1))
    def test_daily_limit_holds_across_restarts_and_requests_are_spaced(self):
        waits=[];limits=dict(LIMITS,lookback_days=100,max_requests=6);o=Opener()
        self.assertEqual(self.prices.fetch(self.client(o,waits),TODAY,limits)['stopped'],'daily_limit');self.assertEqual(len(o.requests),6)
        self.prices.fetch(self.client(o),TODAY,limits);self.assertEqual(len(o.requests),6);self.assertEqual(len(waits),5);self.assertTrue(all(w>14 for w in waits));self.assertGreaterEqual(sp.LIMITS['spacing'],60/5)
        self.prices.fetch(self.client(o),date(2026,12,27),limits);self.assertEqual(len(o.requests),12)
    def test_key_is_only_in_the_header(self):
        o=Opener(status=500);r=self.prices.fetch(self.client(o),TODAY,LIMITS);self.assertEqual(o.requests[0].get_header('X-api-key'),KEY);self.assertNotIn(KEY,o.requests[0].full_url);self.assertNotIn(KEY,json.dumps(r))
        try:self.client(o).page('2026-10-02')
        except sp.PriceError as exc:self.assertIsNone(exc.__cause__);self.assertNotIn(KEY,str(exc))
    def test_source_is_named_only_while_prices_really_arrive(self):
        self.assertIsNone(sp.source(self.root,TODAY));self.prices.fetch(self.client(Opener()),TODAY,LIMITS)
        self.assertEqual(sp.source(self.root,TODAY),sp.SOURCE);self.assertIsNone(sp.source(self.root,date(2027,3,1)))


def signal(submitted='2026-06-25 10:00',known=None,**numbers):
    return dict(sources=[dict(submitted_at=submitted)],known_at=known or submitted,period_end='2026-03-31',numbers={k:dict(v=v) for k,v in (dict(eps='100',bps='800')|numbers).items() if v is not None})


class ValuationTest(unittest.TestCase):
    def value(self,s=None,events=(),complete=True,day='2026-10-02'):return sp.valuate(s or signal(),'1600',day,list(events),complete)
    def test_ratios_and_a_later_split(self):
        self.assertEqual((self.value()['per'],self.value()['pbr']),('16','2'))
        r=self.value(events=[('2026-09-29','0.5','1')]);self.assertEqual((r['per'],r['pbr'],r['split_factor']),('32','4','0.5'))
    def test_a_report_not_yet_public_is_refused(self):
        for s in (signal('2026-10-02 09:00'),signal(known='2026-11-01 09:00')):
            with self.assertRaisesRegex(sp.PriceError,'lookahead'):self.value(s)
    def test_uncertain_cases_are_held(self):
        for kw,reason in ((dict(events=[('2026-04-10','0.5','1')]),'split_near_report'),(dict(events=[('2026-08-10','0.9','3')]),'rights_issue'),(dict(complete=False),'price_history_incomplete'),(dict(day='2027-09-01'),'report_too_old')):
            r=self.value(**kw);self.assertEqual((r['held'],r['per'],r['pbr']),(reason,None,None))
        r=self.value(signal(eps='-5'));self.assertEqual((r['per'],r['pbr'],r['held']),(None,'2','eps_not_positive'))


class MonthTest(unittest.TestCase):
    def setUp(self):
        t=tempfile.TemporaryDirectory();self.addCleanup(t.cleanup);self.root=Path(t.name).resolve();self.screen=sc.Screen(self.root,UNIVERSE);self.addCleanup(self.screen.close);self.prices=sp.Prices(self.root);self.addCleanup(self.prices.close)
        p=patch.object(sc,'quiet',return_value=False);p.start();self.addCleanup(p.stop)
        # One company corrected its report after the price date.
        fix=dict(docID='S30003FX',edinetCode='E30003',docTypeCode='130',parentDocID='S30003AA',periodEnd='2026-03-31',submitDateTime='2026-11-01 10:00',xbrlFlag='1')
        self.config=dict(sc.DEFAULTS,lookback_days=200);self.screen.load_master(master());self.screen.intake(FakeClient(extra=(fix,)),self.config,NOON);self.screen.measure(NOON)
        with self.prices.db:
            for i in range(200):
                day=date.fromordinal(date(2026,3,20).toordinal()+i)
                if day.weekday()<5 and day<=date(2026,10,2):self.prices.db.execute('INSERT INTO days VALUES (?,1,?,?)',(day.isoformat(),'x','x'))
            for code in ('3000','3001','3003','2001','9000'):self.prices.db.execute("INSERT INTO closes VALUES (?,'2026-10-02','1600','1','1','1',NULL)",(code+'0',))
    def rows(self):return {r['edinet_code']:dict(r) for r in self.screen.db.execute('SELECT * FROM screen_valuations')}
    def test_uses_only_what_was_public_on_the_price_date(self):
        r=sp.value_all(self.screen,self.prices,'2026-12');rows=self.rows();self.assertEqual(rows['E30003']['report_known_at'],'2026-06-25 10:00');self.assertEqual((rows['E30000']['per'],rows['E30000']['pbr'],rows['E30000']['price_date']),('16','2','2026-10-02'))
        self.assertEqual(rows['E30004']['held'],'no_price');self.assertFalse({'E20001','E90000'}&set(rows));self.assertEqual(r['status'],'partial');self.assertTrue(self.screen.exclusion_ok())
    def test_month_is_frozen_with_the_lists(self):
        self.screen.lists(self.config,self.screen.signals(NOON),NOON);self.assertEqual(sp.value_all(self.screen,self.prices,'2026-12')['status'],'final');self.assertFalse(sp.value_all(self.screen,self.prices,'2026-12')['rebuilt'])
    def test_gap_in_the_price_history_holds_the_ratio_and_the_month(self):
        self.screen.lists(self.config,self.screen.signals(NOON),NOON);self.prices.db.execute("DELETE FROM days WHERE day='2026-07-01'");self.assertEqual(sp.value_all(self.screen,self.prices,'2026-12')['status'],'partial');self.assertEqual(self.rows()['E30000']['held'],'price_history_incomplete')
    def test_report_known_on_the_price_date_is_queued_too(self):
        self.screen.db.execute("DELETE FROM documents WHERE edinet_code='E30000'")
        for doc,end,at in (('S30000AA','2025-09-30','2025-12-20 10:00'),('S30000NW','2026-09-30','2026-12-20 10:00')):self.screen.db.execute("INSERT INTO documents(doc_id,edinet_code,family,doc_type,period_end,submitted_at,status) VALUES (?,'E30000','annual','120',?,?,'listed')",(doc,end,at))
        self.assertEqual([r['doc_id'] for r in self.screen.queue(NOON)],['S30000NW','S30000AA'])
    def test_job_has_its_own_slot_and_no_key(self):
        plist=make_price_plist('p',Path('r'),Path('/x'),'u','s');self.assertNotIn(PRICE_LABEL,(LABEL,'com.jarvis.earnings-db-daily'));self.assertEqual(plist['StartCalendarInterval'],dict(Hour=15,Minute=30));self.assertNotIn('JQUANTS',json.dumps(plist))


if __name__=='__main__':unittest.main()
