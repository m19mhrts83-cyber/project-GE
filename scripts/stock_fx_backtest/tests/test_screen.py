"""Whole-market screen. Companies, numbers and archives here are invented."""
import io,json,tempfile,unittest,zipfile
from datetime import datetime,timezone
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch

from stock_fx_backtest.earnings import screen as sc,screen_metrics as sm,screen_schema
from stock_fx_backtest.earnings.edinet import EDINETError
from stock_fx_backtest.earnings.edinet_master import listed_master
from stock_fx_backtest.earnings.model import Universe,digest
from stock_fx_backtest.earnings.screen_mirror import batches,synchronize
from stock_fx_backtest.earnings.screen_schedule import LABEL,make_plist

NOON=datetime(2026,12,26,4,tzinfo=timezone.utc)  # 13:00 JST


def manifest():
    def c(cid,name,symbol,role,market='JP',aliases=()):
        return dict(company_id=cid,name=name,symbol=symbol,market=market,company_type='一般',role=role,owner_clearance='cleared',aliases=list(aliases))
    # Seven exclusions, three of them listed in Japan, and one benchmark-only firm.
    return dict(version='fiction',companies=[c('watch','観察社','1001.T','observe'),c('yard','比較社','2001.T','benchmark')]
      +[c(f'no{i}',f'除外{i}',f'900{i}.T','exclude',aliases=(f'Excluded {i}',)) for i in range(3)]
      +[c(f'nous{i}',f'Foreign {i}',f'NOU{i}','exclude','US') for i in range(4)])


UNIVERSE=Universe(manifest())
LISTED=[('E10001','1001','観察社','機械'),('E20001','2001','比較社','機械'),('E90000','9000','除外0','機械'),('E90001','9001','除外1','電気機器'),('E90002','9002','除外2','化学')]+[
 (f'E3000{i}',f'300{i}',f'一般{i}','銀行業' if i<2 else '化学') for i in range(6)]


def master(listed=LISTED,universe=UNIVERSE):
    head=['ＥＤＩＮＥＴコード','上場区分','提出者名','提出者名（英字）','提出者業種','証券コード']
    lines=['"見本","1件"',','.join(head)]+[','.join((e,'上場','株式会社'+n,'',ind,code+'0')) for e,code,n,ind in listed]
    b=io.BytesIO()
    with zipfile.ZipFile(b,'w') as z:z.writestr('list.csv','\n'.join(lines).encode('cp932'))
    return listed_master(b.getvalue(),universe)


def report(code='E10001',years=5,standard='Japan GAAP',consolidated=True,dps=('10',)*5,cfo=(5,)*5,roe='0.12',ratio='0.5',eps='100',extra='',interim=False):
    xml=[f'''<x:xbrl xmlns:x="http://www.xbrl.org/2003/instance" xmlns:i="http://www.xbrl.org/2003/iso4217" xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance"
     xmlns:d="http://disclosure.edinet-fsa.go.jp/taxonomy/jpdei/2013" xmlns:c="http://disclosure.edinet-fsa.go.jp/taxonomy/jpcrp/2025" xmlns:own="http://example.org/own">
     <d:EDINETCodeDEI>{code}</d:EDINETCodeDEI><d:AccountingStandardsDEI>{standard}</d:AccountingStandardsDEI>
     <d:WhetherConsolidatedFinancialStatementsArePreparedDEI>{str(consolidated).lower()}</d:WhetherConsolidatedFinancialStatementsArePreparedDEI>
     <x:unit id="JPY"><x:measure>i:JPY</x:measure></x:unit><x:unit id="pure"><x:measure>x:pure</x:measure></x:unit>
     <x:unit id="PS"><x:divide><x:unitNumerator><x:measure>i:JPY</x:measure></x:unitNumerator><x:unitDenominator><x:measure>x:shares</x:measure></x:unitDenominator></x:divide></x:unit>''']
    S='SummaryOfBusinessResults';ifrs='IFRS' if standard=='IFRS' else ''
    for n in range(years):
        year=2026-(years-1-n);name='CurrentYear' if n==years-1 else f'Prior{years-1-n}Year'
        for alone in (False,True):
            suffix='_NonConsolidatedMember' if alone else ''
            seg='<x:scenario><x:explicitMember>c:NonConsolidatedMember</x:explicitMember></x:scenario>' if alone else ''
            ent=f'<x:entity><x:identifier scheme="s">{code}-000</x:identifier></x:entity>'
            xml.append(f'<x:context id="{name}Duration{suffix}">{ent}<x:period><x:startDate>{year-1}-04-01</x:startDate><x:endDate>{year}-03-31</x:endDate></x:period>{seg}</x:context>')
            xml.append(f'<x:context id="{name}Instant{suffix}">{ent}<x:period><x:instant>{year}-03-31</x:instant></x:period>{seg}</x:context>')
        main='' if consolidated else '_NonConsolidatedMember'
        def put(tag,when,unit,value,where=main):
            xml.append(f'<c:{tag}{S} contextRef="{name}{when}{where}" unitRef="{unit}" '+('xsi:nil="true"/>' if value is None else f'>{value}</c:{tag}{S}>'))
        put('RateOfReturnOnEquity'+ifrs,'Duration','pure',roe);put('BasicEarningsLossPerShare'+ifrs,'Duration','PS',eps)
        put('RatioOfOwnersEquityToGrossAssetsIFRS' if ifrs else 'EquityToAssetRatio','Instant','pure',ratio)
        put('EquityToAssetRatioIFRS' if ifrs else 'NetAssetsPerShare','Instant','PS','800')
        put('CashFlowsFromUsedInOperatingActivitiesIFRS' if ifrs else 'NetCashProvidedByUsedInOperatingActivities','Duration','JPY',cfo[n])
        if dps:put('DividendPaidPerShare','Duration','PS',dps[n],'_NonConsolidatedMember')
    body=''.join(xml)+extra+'</x:xbrl>';b=io.BytesIO()
    with zipfile.ZipFile(b,'w',zipfile.ZIP_DEFLATED) as z:z.writestr('XBRL/PublicDoc/jpcrp030000-asr-001.xbrl',body)
    return b.getvalue()


def measured(**kw):return sm.measures(sm.parse(report(**kw),'E10001')[0])


class MetricsTest(unittest.TestCase):
    def test_reported_values_and_streaks(self):
        m=measured(cfo=(5,-1,3,4,5));self.assertEqual(m['missing'],[]);v=m['values']
        self.assertEqual((v['roe'],v['equity_ratio'],v['cfo_streak'],v['dividend_streak'],v['eps'],v['bps']),tuple(map(Decimal,('0.12','0.5','3','5','100','800'))))
    def test_ifrs_equity_per_share_element_is_not_read_as_a_ratio(self):
        m=measured(standard='IFRS');self.assertEqual(m['values']['equity_ratio'],Decimal('0.5'));self.assertEqual(m['values']['bps'],Decimal('800'))
    def test_missing_is_not_zero(self):
        m=measured(dps=None,roe=None);self.assertEqual(m['missing'],['roe','dividend_streak']);self.assertNotIn('roe',m['values'])
    def test_no_dividend_and_split_year(self):
        self.assertEqual(measured(dps=('10','10','10','10',None))['values']['dividend_streak'],0)
        S='SummaryOfBusinessResults';paid=f'<c:InterimDividendPaidPerShare{S} contextRef="Prior2YearDuration_NonConsolidatedMember" unitRef="PS">6</c:InterimDividendPaidPerShare{S}>'
        self.assertEqual(measured(dps=('10','10',None,'2','2'))['values']['dividend_streak'],2)
        self.assertEqual(measured(dps=('10','10',None,'2','2'),extra=paid)['values']['dividend_streak'],5)
    def test_unconsolidated_filer_uses_its_own_figures(self):
        m=measured(consolidated=False);self.assertEqual(m['scope'],'standalone');self.assertEqual(m['missing'],[])
    def test_conflicting_values_and_company_extensions_are_not_chosen(self):
        S='SummaryOfBusinessResults';other=f'<c:RateOfReturnOnEquity{S} contextRef="CurrentYearDuration" unitRef="pure">0.9</c:RateOfReturnOnEquity{S}>'
        rows,issues=sm.parse(report(extra=other),'E10001');self.assertIn('conflict:roe',issues);self.assertIn('roe',sm.measures(rows)['missing'])
        own=f'<own:RateOfReturnOnEquity{S} contextRef="CurrentYearDuration" unitRef="pure">0.9</own:RateOfReturnOnEquity{S}>'
        self.assertEqual(sm.measures(sm.parse(report(extra=own),'E10001')[0])['values']['roe'],Decimal('0.12'))
    def test_percentage_typed_into_ratio_is_replaced_by_calculation(self):
        S='SummaryOfBusinessResults'
        money=''.join(f'<c:{t}{S} contextRef="CurrentYear{w}" unitRef="JPY">{v}</c:{t}{S}>' for t,w,v in (('TotalAssets','Instant',1000),('EquityAttributableToOwnersOfParent','Instant',500),('ProfitLossAttributableToOwnersOfParent','Duration',60)))
        m=measured(roe='12.0',ratio='50.0',extra=money);self.assertEqual((m['values']['roe'],m['values']['equity_ratio']),(Decimal('0.12'),Decimal('0.5')));self.assertEqual(m['basis']['roe'],'calculated')
    def test_numbers_are_stored_without_padding(self):
        self.assertEqual([sm.plain(Decimal(x)) for x in ('3.000000','0.120','100','-0.50','0.000000')],['3','0.12','100','-0.5','0']);self.assertIsNone(sm.plain(None))
    def test_starting_or_stopping_consolidation(self):
        def row(year,scope,**v):return dict(period_end=f'{year}-03-31',scope=scope,period='annual',nil=[],tags={},values={k:Decimal(str(x)) for k,x in v.items()})
        own=lambda y,**v:row(y,'standalone',equity_ratio='0.4',dps=1,**v);group=lambda y,**v:row(y,'consolidated',equity_ratio='0.7',**v)
        stopped=sm.measures([group(2024,cfo=1),own(2024),group(2025,cfo=-1),own(2025),own(2026,cfo=5)])
        self.assertEqual((stopped['scope'],stopped['period_end'],stopped['values']['cfo_streak'],stopped['values']['equity_ratio']),('standalone','2026-03-31',1,Decimal('0.4')))
        started=sm.measures([own(2024,cfo=1),own(2025,cfo=2),group(2026,cfo=5),own(2026)])
        self.assertEqual((started['scope'],started['values']['cfo_streak'],started['values']['dividend_streak'],started['values']['equity_ratio']),('consolidated',3,3,Decimal('0.7')))
    def test_old_consolidated_columns_do_not_collide_with_own_figures(self):
        S='SummaryOfBusinessResults';old=f'<c:EquityToAssetRatio{S} contextRef="Prior1YearInstant" unitRef="pure">0.9</c:EquityToAssetRatio{S}>'
        rows,issues=sm.parse(report(consolidated=False,extra=old),'E10001');self.assertEqual(issues,[])
        self.assertEqual({r['scope']:r['values']['equity_ratio'] for r in rows if r['period_end']=='2025-03-31'},dict(consolidated=Decimal('0.9'),standalone=Decimal('0.5')))
        self.assertEqual(sm.measures(rows)['scope'],'standalone')
    def test_wrong_entity_rejected(self):
        with self.assertRaisesRegex(EDINETError,'entity_mismatch'):sm.parse(report(code='E99999'),'E10001')


class FakeClient:
    """Lists every target's annual report on one day; serves invented archives."""
    def __init__(self,refuse_after=None,error='edinet_http_429',extra=()):
        self.calls=[];self.refuse=refuse_after;self.error=error;self.at=NOON.isoformat()
        # The upstream list contains excluded and unknown filers as well.
        self.items=[dict(docID='S'+e[1:]+'AA',edinetCode=e,docTypeCode='120',periodEnd='2026-03-31',submitDateTime='2026-06-25 10:00',xbrlFlag='1') for e,*_ in LISTED]+[dict(docID='S99999ZZ',edinetCode='E99999',docTypeCode='120',xbrlFlag='1')]+list(extra)
    def get(self,route):
        if route.startswith('documents.json'):
            body=json.dumps(dict(results=self.items if '2026-06-25' in route else [])).encode()
        else:
            docs=[c for c in self.calls if c.startswith('documents/')]
            if self.refuse is not None and len(docs)>=self.refuse:raise EDINETError(self.error)
            doc=route.split('/')[1].split('?')[0];code=next(i['edinetCode'] for i in self.items if i['docID']==doc);body=report(code=code,roe='0.'+str(10+int(code[-1])))
        self.calls.append(route);return dict(body=body,sha256=digest(body),retrieved_at=self.at,url='https://example.org/'+route,content_type='x')


class ScreenTest(unittest.TestCase):
    def setUp(self):
        self.t=tempfile.TemporaryDirectory();self.addCleanup(self.t.cleanup);self.screen=sc.Screen(Path(self.t.name).resolve(),UNIVERSE);self.addCleanup(self.screen.close)
        self.config=dict(sc.DEFAULTS,lookback_days=200)
        p=patch.object(sc,'quiet',return_value=False);p.start();self.addCleanup(p.stop)
    def full(self,**kw):
        self.screen.load_master(master());client=FakeClient(**kw);result=self.screen.intake(client,self.config,NOON);self.screen.measure(NOON);return client,result
    def test_excluded_seven_and_benchmark_never_become_candidates(self):
        client,result=self.full();self.assertEqual(result['downloaded'],8);self.assertIsNone(result['stopped'])
        self.assertFalse([c for c in client.calls if 'S9000' in c]) # originals are not even requested
        self.assertTrue([c for c in client.calls if 'S20001' in c]) # benchmark is measured
        self.screen.candidates(self.config,NOON);codes={r[0] for r in self.screen.db.execute('SELECT edinet_code FROM screen_candidates')}
        self.assertEqual(codes,{e for e,*_ in LISTED}-{'E90000','E90001','E90002','E20001'});self.assertTrue(self.screen.exclusion_ok())
        dump='\n'.join(self.screen.db.iterdump());self.assertNotIn('除外',dump);self.assertNotIn('E9000',dump)
    def test_rank_itself_refuses_excluded_and_benchmark_rows(self):
        base=dict(candidate_allowed='1',complete='1',eps='1',bps='1',equity_ratio='0.5',roe='0.1',cfo_streak='5',dividend_streak='5',industry='機械')
        rows=[dict(base,edinet_code='a',symbol='9000.T',name='改名社'),dict(base,edinet_code='b',symbol='7777.T',name='株式会社除外1'),dict(base,edinet_code='c',symbol='2001.T',name='比較社',candidate_allowed='0'),
              dict(base,edinet_code='d',symbol='3000.T',name='一般'),dict(base,edinet_code='e',symbol='3001.T',name='赤字',eps='-1'),dict(base,edinet_code='f',symbol='3002.T',name='欠損',complete='0',roe=None)]
        self.assertEqual([r['edinet_code'] for r in sc.rank(rows,sc.DEFAULTS['weights'],UNIVERSE)],['d'])
    def test_unrecognised_exclusion_stops_the_screen(self):
        with self.assertRaisesRegex(EDINETError,'exclusion_not_matched'):self.screen.load_master(master([x for x in LISTED if x[0]!='E90001']))
        self.assertEqual(self.screen.companies(),{})
    def test_exclusion_added_later_removes_the_company(self):
        self.full();self.screen.candidates(self.config,NOON);m=manifest();m['companies'].append(dict(m['companies'][2],company_id='late',name='一般3',symbol='3003.T',aliases=[]));later=Universe(m)
        self.screen.universe=later;self.assertFalse(self.screen.exclusion_ok())
        self.screen.load_master(master(universe=later));self.assertTrue(self.screen.exclusion_ok());self.assertNotIn('E30003',self.screen.companies())
        self.assertFalse(self.screen.db.execute("SELECT 1 FROM screen_candidates WHERE edinet_code='E30003'").fetchone())
    def test_leak_in_storage_is_detected(self):
        self.full();self.screen.db.execute("INSERT INTO screen_candidates VALUES ('2026-12','E20001','1','2001.T','1','b','final','x','x','x')");self.assertFalse(self.screen.exclusion_ok())
    def test_daily_limit_counts_across_restarts_and_resumes_next_day(self):
        self.screen.load_master(master());config=dict(self.config,max_documents=3);client=FakeClient()
        first=self.screen.intake(client,config,NOON);self.assertEqual((first['downloaded'],first['stopped']),(3,'daily_limit'))
        self.assertEqual(self.screen.intake(client,config,NOON)['downloaded'],0)
        client.at='2026-12-27T04:00:00+00:00';second=self.screen.intake(client,config,datetime(2026,12,27,4,tzinfo=timezone.utc));self.assertEqual(second['downloaded'],3)
        documents=[c for c in client.calls if c.startswith('documents/')];self.assertEqual(len(documents),len(set(documents)))
    def test_refusal_stops_at_once_and_daily_window_is_left_alone(self):
        client,result=self.full(refuse_after=2);self.assertEqual((result['downloaded'],result['stopped'],result['failed']),(2,'edinet_http_429',0))
        with patch.object(sc,'quiet',return_value=True):
            before=len(client.calls);self.assertEqual(self.screen.intake(client,self.config,NOON)['stopped'],'daily_window');self.assertEqual(len(client.calls),before)
    def test_quiet_window_covers_the_ten_thirty_run(self):
        at=lambda h,m:datetime(2026,12,26,h-9,m,tzinfo=timezone.utc)
        p=patch.stopall();self.addCleanup(lambda:None)
        self.assertEqual([sc.quiet(at(h,m)) for h,m in ((10,9),(10,10),(10,30),(11,14),(11,15),(13,0))],[False,True,True,True,False,False])
    def test_month_is_partial_until_covered_then_frozen(self):
        self.screen.load_master(master());client=FakeClient();self.screen.intake(client,dict(self.config,max_documents=3),NOON);self.screen.measure(NOON)
        self.assertEqual(self.screen.candidates(self.config,NOON)['status'],'partial');self.assertFalse([n for n,_,_ in batches(self.screen.db) if n=='screen_candidates'])
        self.screen.intake(client,self.config,NOON);self.screen.measure(NOON);self.assertEqual(self.screen.candidates(self.config,NOON)['status'],'final')
        self.assertFalse(self.screen.candidates(self.config,NOON)['rebuilt'])
        self.assertEqual({(r[0],r[1]) for r in self.screen.db.execute('SELECT per_pbr,cheap_now FROM screen_candidates')},{('pending_price_source','pending_price_source')})
    def test_correction_overrides_only_what_it_restates(self):
        fix=dict(docID='S10001FX',edinetCode='E10001',docTypeCode='130',parentDocID='S10001AA',periodEnd='2026-03-31',submitDateTime='2026-07-01 10:00',xbrlFlag='1')
        client,_=self.full(extra=(fix,));self.assertTrue([c for c in client.calls if 'S10001FX' in c])
        self.assertEqual(json.loads(self.screen.latest_metrics()['E10001']['sources']),['S10001AA','S10001FX'])
        a=[dict(period_end='x',scope='s',period='annual',values=dict(roe=1,eps=2),tags={},nil=[])];b=[dict(a[0],values=dict(eps=3))]
        self.assertEqual(sm.overlay([a,b])[0]['values'],dict(roe=1,eps=3))
    def test_redo_appends_only_changes_and_the_latest_row_wins(self):
        self.full();count=lambda t:self.screen.db.execute('SELECT count(*) FROM '+t).fetchone()[0];items,metrics=count('screen_items'),count('screen_metrics');sent={(n,json.dumps(r,sort_keys=True)) for n,_,rows in batches(self.screen.db) for r in rows}
        later=datetime(2027,1,5,4,tzinfo=timezone.utc)
        self.screen.extract('S10001AA');self.screen.measure(later);self.assertEqual((count('screen_items'),count('screen_metrics')),(items,metrics))
        # Same document and same basis, but a different reading of it.
        fixed=sm.parse(report(roe='0.77'),'E10001')
        with patch.object(sm,'parse',return_value=fixed):self.screen.extract('S10001AA')
        self.screen.measure(later);self.assertEqual((count('screen_items'),count('screen_metrics')),(items+10,metrics+1))
        self.assertEqual(self.screen.latest_metrics()['E10001']['roe'],'0.77');self.assertEqual(self.screen.coverage()['ingested'],7)
        now_rows={(n,json.dumps(r,sort_keys=True)) for n,_,rows in batches(self.screen.db) for r in rows};self.assertLessEqual(sent,now_rows) # nothing already sent was edited
    def test_old_local_layout_is_refused(self):
        self.screen.db.execute('DROP TABLE screen_runs');self.screen.db.execute('CREATE TABLE screen_runs(run_id TEXT)')
        with self.assertRaisesRegex(EDINETError,'schema_mismatch'):sc.Screen(Path(self.t.name).resolve(),UNIVERSE)
    def test_coverage_counts_candidates_only(self):
        self.full();self.assertEqual(self.screen.coverage(),dict(targets=7,ingested=7,valued=7,ingestion_pct=100.0,valuation_pct=100.0))
    def test_mirror_is_off_by_default_and_sends_no_original(self):
        self.full();self.assertEqual(synchronize(self.screen.db,self.screen.root,{},'missing',client_factory=None)['status'],'disabled')
        names={n for n,_,_ in batches(self.screen.db)};self.assertNotIn('documents',names);self.assertNotIn('raw_path',json.dumps(screen_schema.specification()))
    def test_mirror_reads_back_resumes_and_flags_conflicts(self):
        self.full();stored={};self.screen.candidates(self.config,NOON)
        class Table:
            def __init__(s,name):s.name=name
            def upsert(s,rows,**kw):s.rows=rows;return s
            def execute(s):
                stored.setdefault(s.name,[]).extend(s.rows);return type('R',(),dict(data=[dict(r) for r in s.rows] if not stored.get('bad') else []))
        class Client:
            def schema(s,name):assert name=='earnings';return s
            def table(s,name):return Table(name)
        with patch('stock_fx_backtest.earnings.screen_mirror.credentials',return_value={k:'x' for k in ('JARVIS_SUPABASE_URL','JARVIS_SUPABASE_SERVICE_ROLE_KEY')}),patch('stock_fx_backtest.earnings.screen_mirror.target',return_value='t'):
            run=lambda:synchronize(self.screen.db,self.screen.root,dict(enabled=True),'x',client_factory=lambda u,k:Client())
            first=run();self.assertEqual(first['status'],'succeeded');self.assertGreater(first['rows_sent'],0);self.assertEqual(run()['rows_sent'],0)
            stored['bad']=True;self.screen.db.execute("UPDATE screen_companies SET industry='z'");self.assertEqual(run()['error'],'mirror_evidence_conflict')
    def test_sql_matches_code_and_job_is_separate_from_daily(self):
        sql=(Path(screen_schema.__file__).parent/'sql/003_screen_tables.sql').read_text();self.assertEqual(sql,screen_schema.ddl())
        for word in ('DROP','public.','GRANT DELETE'):self.assertNotIn(word,sql)
        plist=make_plist('p',Path('r'),Path('/x'),'u','o','s');self.assertNotEqual(LABEL,'com.jarvis.earnings-db-daily');self.assertEqual(plist['StartCalendarInterval'],dict(Hour=13,Minute=0));self.assertNotIn('EDINET_API_KEY',json.dumps(plist))


if __name__=='__main__':unittest.main()
