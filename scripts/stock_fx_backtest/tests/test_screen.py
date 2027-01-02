"""Whole-market screen. Companies, numbers and archives here are invented."""
import io,json,tempfile,unittest,zipfile
from datetime import datetime,timezone
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch

from stock_fx_backtest.earnings import screen as sc,screen_lists as sl,screen_metrics as sm,screen_schema,screen_signals as ss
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


def report(code='E10001',years=5,standard='Japan GAAP',consolidated=True,dps=('10',)*5,cfo=(5,)*5,roe='0.12',ratio='0.5',eps='100',extra='',interim=False,sales=(100,110,121,133,150),gross=(None,None,None,40,60),operating=(None,None,None,4,9),debt=True,amounts=False):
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
        J=ifrs
        def line(tag,when,value,where=main):
            if value is not None:xml.append(f'<c:{tag}{J} contextRef="{name}{when}{where}" unitRef="JPY">{value}</c:{tag}{J}>')
        if sales:put('RevenueIFRS' if ifrs else 'NetSales','Duration','JPY',sales[n]*1000)
        line('GrossProfit','Duration',gross[n] and gross[n]*1000);line('OperatingProfitLoss' if ifrs else 'OperatingIncome','Duration',operating[n] and operating[n]*1000)
        if amounts:put('TotalAssets'+ifrs,'Instant','JPY',200000);put('CashAndCashEquivalents'+ifrs,'Instant','JPY',24000)
        if amounts:put('NetIncomeLoss' if not ifrs else 'ProfitLossAttributableToOwnersOfParentIFRS','Duration','JPY',int(5000*(1 if not eps or Decimal(eps)>0 else -1)))
        if debt and not ifrs:line('ShortTermLoansPayable','Instant',700);line('LongTermLoansPayable','Instant',300);line('LeaseObligationsCL','Instant',9)
        if dps:put('DividendPaidPerShare','Duration','PS',dps[n],'_NonConsolidatedMember')
    body=''.join(xml)+extra+'</x:xbrl>';b=io.BytesIO()
    with zipfile.ZipFile(b,'w',zipfile.ZIP_DEFLATED) as z:z.writestr('XBRL/PublicDoc/jpcrp030000-asr-001.xbrl',body)
    return b.getvalue()


def signalled(**kw):
    rows=sm.parse(report(amounts=True,**kw),'E10001')[0]
    for x in rows:x['known']={k:('2026-06-25 10:00','S1') for k in x['values']}
    return ss.signals(rows,sm.measures(rows))


def number(s,name):return Decimal(s['numbers'][name]['v'])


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


class SignalsTest(unittest.TestCase):
    def test_growth_margins_and_turnover(self):
        s=signalled();self.assertEqual(number(s,'gross_margin_change'),round(Decimal(60)/150-Decimal(40)/133,6));self.assertEqual(number(s,'asset_turnover_change'),Decimal('0.085'))
        self.assertAlmostEqual(float(number(s,'sales_growth')),(150/110)**(1/3)-1,5);self.assertEqual(s['improving'],dict(sales=True,gross_margin=True,operating_margin=True,asset_turnover=True,net_income=False,cfo=False))
        self.assertEqual({v['at'] for v in s['numbers'].values()},{'2026-06-25 10:00'})
    def test_ifrs_names_are_read(self):
        s=signalled(standard='IFRS');self.assertEqual((number(s,'sales'),number(s,'gross_profit'),number(s,'operating_income'),number(s,'cash')),(150000,60000,9000,24000))
    def test_missing_items_have_no_source_and_debt_is_never_assumed_zero(self):
        s=signalled(sales=None,debt=False);self.assertEqual((s['missing']['sales'],s['missing']['sales_growth'],s['missing']['debt'],s['missing']['research']),('no_source',)*4);self.assertNotIn('debt',s['numbers'])
        s=signalled();self.assertEqual((number(s,'debt'),number(s,'lease_debt')),(1000,9))
    def test_part_of_a_builders_profit_is_not_its_gross_profit(self):
        tag=lambda n,v:f'<c:{n} contextRef="CurrentYearDuration" unitRef="JPY">{v}</c:{n}>';main=tag('GrossProfitOnCompletedConstructionContractsCNS',30);none=(None,)*5
        self.assertEqual(number(signalled(gross=none,extra=main),'gross_profit'),30)
        self.assertEqual(signalled(gross=none,extra=main+tag('GrossProfitOnSideLineBusinessCNS',5))['missing']['gross_profit'],'no_source')
    def test_different_definitions_are_not_compared(self):
        rows=sm.parse(report(),'E10001')[0];group=[r for r in rows if r['scope']=='consolidated'];group[-2]['tags']['sales']='Other'
        s=ss.signals(rows,sm.measures(rows));self.assertEqual(s['missing']['sales_growth'],'not_comparable');self.assertIsNone(s['improving']['sales'])
    def test_split_is_not_an_issue_and_equity_is_named_when_it_moved_roe(self):
        def row(year,bps,equity,roe,income):return dict(period_end=f'{year}-03-31',scope='consolidated',period='annual',nil=[],tags={},values={k:Decimal(str(x)) for k,x in dict(bps=bps,equity=equity,roe=roe,net_income=income,assets=1000,shares_issued=9).items()})
        s=ss.signals(*(lambda x:(x,sm.measures(x)))([row(2025,50,500,'0.1',50),row(2026,40,400,'0.12',50)]));self.assertEqual(number(s,'share_growth'),0);self.assertEqual(s['numbers']['roe_change']['note'],'profit_not_up_equity_down')
        s=ss.signals(*(lambda x:(x,sm.measures(x)))([row(2025,50,500,'0.1',50),row(2026,50,600,'0.12',70)]));self.assertEqual(number(s,'share_growth'),Decimal('0.2'));self.assertEqual(s['numbers']['roe_change']['note'],'profit_up')
    def test_runway_is_months_and_only_for_an_outflow(self):
        self.assertEqual(number(signalled(cfo=(5,5,5,5,-12000)),'runway_months'),24);self.assertEqual(signalled()['missing']['runway_months'],'cfo_not_negative')


def company(code,industry='化学',symbol=None,years=5,**numbers):
    base=dict(sales_growth='0.1',operating_margin_change='0.01',gross_margin_change='0.01',asset_turnover_change='0.01',dividend_streak='5',cfo_streak='5',payout='0.3',roe_level='0.1',roe_spread='0.02',equity_ratio='0.5',net_income='1',operating_income='1',share_growth='0')
    return dict(edinet_code=code,symbol=symbol or code+'.T',industry=industry,years=years,numbers={k:dict(v=str(v),at='x') for k,v in (base|numbers).items() if v is not None})


class ListsTest(unittest.TestCase):
    def setUp(self):self.weights=sl.load_weights();self.weights['lines']['min_peers']['value']=2
    def build(self,*rows):return {k:{r['edinet_code']:r for r in v} for k,v in sl.build(list(rows),self.weights).items()}
    def test_every_weight_and_line_is_provisional_and_has_a_reason(self):
        self.assertIn('provisional',self.weights['version']);self.assertNotIn('equity_ratio',json.dumps(self.weights['lists']));self.assertFalse([k for k in self.weights['lists']['growth'] if k.startswith('roe')])
        self.weights['lists']['growth']['sales_growth']['reason']=' '
        with self.assertRaisesRegex(ValueError,'reason'):sl.load_weights(self.weights)
    def test_low_equity_ratio_is_marked_but_neither_dropped_nor_lowered(self):
        got=self.build(company('a',equity_ratio='0.05'),company('b'),company('c',sales_growth='0.01',equity_ratio='-0.1'))['growth']
        self.assertEqual(got['a']['score'],got['b']['score']);self.assertEqual((got['a']['flags'],got['b']['flags'],got['c']['flags']),(['check_low_equity_ratio'],[],['check_negative_equity']));self.assertTrue(got['c']['rank'])
    def test_roe_and_its_steadiness_do_not_move_the_growth_list(self):
        got=self.build(company('a',roe_level='0.9',roe_spread='0'),company('b',roe_level='-0.9',roe_spread='5'))['growth'];self.assertEqual(got['a']['score'],got['b']['score'])
    def test_loss_short_record_and_new_shares_are_kept_apart_without_a_penalty(self):
        got=self.build(company('a'),company('loss',net_income='-1'),company('young',years=2),company('issue',share_growth='0.3'),company('code',symbol='999Z.T'))
        self.assertEqual(set(got['growth']),{'a','issue','code'});self.assertEqual({k:v['flags'] for k,v in got['watch'].items()},dict(loss=['loss'],young=['short_history'],issue=['shares_up'],code=['new_code']))
        self.assertEqual(got['growth']['issue']['score'],got['growth']['a']['score']);self.assertTrue(all(r['rank'] is None and not r['held'] for r in got['watch'].values()))
    def test_financials_have_their_own_list(self):
        got=self.build(company('a'),company('b'),company('bank','銀行業',gross_margin_change=None,equity_ratio='0.04'),company('broker','証券、商品先物取引業',roe_level='0.2',net_income='-1'))
        self.assertEqual(set(got['financial']),{'bank','broker'});self.assertFalse({'bank','broker'}&(set(got['growth'])|set(got['dividend'])|set(got['watch'])));self.assertEqual(got['financial']['broker']['rank'],1);self.assertEqual(got['financial']['bank']['flags'],[])
    def test_missing_number_holds_the_rank_and_is_not_a_zero(self):
        got=self.build(company('a'),company('b'),company('c',gross_margin_change=None))['growth'];self.assertIsNone(got['c']['rank']);self.assertEqual(got['c']['held'],['missing:gross_margin_change'])
    def test_few_peers_use_the_sector_and_are_otherwise_held(self):
        got=self.build(company('a','卸売業'),company('b','小売業'),company('c','鉱業'))['growth'];self.assertEqual((got['a']['peers'],got['c']['held'],got['c']['rank']),('商業',['too_few_peers'],None))
    def test_dividend_list_needs_a_current_payer_and_caps_the_payout_room(self):
        got=self.build(company('a',payout='0.1'),company('b',payout='0.6'),company('c',payout='1.2'),company('none',dividend_streak='0'))['dividend']
        self.assertEqual(set(got),{'a','b','c'});self.assertEqual(got['a']['score'],got['b']['score']);self.assertGreater(got['b']['score'],got['c']['score'])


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
            doc=route.split('/')[1].split('?')[0];code=next(i['edinetCode'] for i in self.items if i['docID']==doc);body=report(code=code,roe='0.'+str(10+int(code[-1])),amounts=True)
        self.calls.append(route);return dict(body=body,sha256=digest(body),retrieved_at=self.at,url='https://example.org/'+route,content_type='x')


class ScreenTest(unittest.TestCase):
    def setUp(self):
        self.t=tempfile.TemporaryDirectory();self.addCleanup(self.t.cleanup);self.screen=sc.Screen(Path(self.t.name).resolve(),UNIVERSE);self.addCleanup(self.screen.close)
        weights=sl.load_weights();weights['lines']['min_peers']['value']=1;self.config=dict(sc.DEFAULTS,lookback_days=200,lists=weights)
        p=patch.object(sc,'quiet',return_value=False);p.start();self.addCleanup(p.stop)
    def full(self,**kw):
        self.screen.load_master(master());client=FakeClient(**kw);result=self.screen.intake(client,self.config,NOON);self.screen.measure(NOON);return client,result
    def test_excluded_seven_and_benchmark_never_become_candidates(self):
        client,result=self.full();self.assertEqual(result['downloaded'],8);self.assertIsNone(result['stopped'])
        self.assertFalse([c for c in client.calls if 'S9000' in c]) # originals are not even requested
        self.assertTrue([c for c in client.calls if 'S20001' in c]) # benchmark is measured
        self.screen.lists(self.config,self.screen.signals(NOON),NOON);codes={r[0] for r in self.screen.db.execute('SELECT edinet_code FROM screen_lists')}
        self.assertEqual(codes,{e for e,*_ in LISTED}-{'E90000','E90001','E90002','E20001'});self.assertTrue(self.screen.exclusion_ok())
        dump='\n'.join(self.screen.db.iterdump());self.assertNotIn('除外',dump);self.assertNotIn('E9000',dump)
    def test_lists_refuse_excluded_and_benchmark_rows_whatever_was_stored(self):
        self.full();found=self.screen.signals(NOON);self.screen.db.execute("UPDATE screen_companies SET candidate_allowed='1',name='株式会社除外1' WHERE edinet_code='E30002'")
        self.screen.lists(self.config,found,NOON);codes={r[0] for r in self.screen.db.execute('SELECT edinet_code FROM screen_lists')}
        self.assertNotIn('E30002',codes);self.assertNotIn('E20001',codes);self.assertIn('E30003',codes)
    def test_unrecognised_exclusion_stops_the_screen(self):
        with self.assertRaisesRegex(EDINETError,'exclusion_not_matched'):self.screen.load_master(master([x for x in LISTED if x[0]!='E90001']))
        self.assertEqual(self.screen.companies(),{})
    def test_exclusion_added_later_removes_the_company(self):
        self.full();self.screen.lists(self.config,self.screen.signals(NOON),NOON);m=manifest();m['companies'].append(dict(m['companies'][2],company_id='late',name='一般3',symbol='3003.T',aliases=[]));later=Universe(m)
        self.screen.universe=later;self.assertFalse(self.screen.exclusion_ok())
        self.screen.load_master(master(universe=later));self.assertTrue(self.screen.exclusion_ok());self.assertNotIn('E30003',self.screen.companies())
        self.assertFalse(self.screen.db.execute("SELECT 1 FROM screen_lists WHERE edinet_code='E30003'").fetchone())
    def test_leak_in_storage_is_detected(self):
        self.full();self.screen.db.execute("INSERT INTO screen_lists VALUES ('2026-12','growth','E20001','2001.T','1','1','','','p','b','x','x','w','x','final','x')");self.assertFalse(self.screen.exclusion_ok())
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
        self.assertEqual(self.screen.lists(self.config,self.screen.signals(NOON),NOON)['status'],'partial');self.assertFalse([n for n,_,_ in batches(self.screen.db) if n=='screen_lists'])
        self.screen.intake(client,self.config,NOON);self.screen.measure(NOON);self.assertEqual(self.screen.lists(self.config,self.screen.signals(NOON),NOON)['status'],'final')
        self.assertFalse(self.screen.lists(self.config,self.screen.signals(NOON),NOON)['rebuilt'])
        self.assertEqual({(r[0],r[1]) for r in self.screen.db.execute('SELECT price_status,as_of FROM screen_lists')},{('pending_price_source','2026-12-26')})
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
    def test_database_from_the_first_step_gains_columns_and_keeps_rows(self):
        import sqlite3
        root=Path(self.t.name).resolve()/'old';(root/'screen').mkdir(parents=True);root.chmod(0o700);old=sqlite3.connect(root/'screen/screen.db');old.executescript(screen_schema.LOCAL+screen_schema.SHARED)
        n=len(screen_schema.specification(3)['screen_items']['columns']);old.execute(f"INSERT INTO screen_items VALUES ({','.join('?'*n)})",['x']*n);old.commit();old.close()
        new=sc.Screen(root,UNIVERSE);self.addCleanup(new.close);row=new.db.execute('SELECT * FROM screen_items').fetchone();self.assertEqual((row['doc_id'],row['sales']),('x',None))
    def test_nothing_published_on_or_after_the_day_is_used(self):
        fix=dict(docID='S10001FX',edinetCode='E10001',docTypeCode='130',parentDocID='S10001AA',periodEnd='2026-03-31',submitDateTime='2026-07-01 10:00',xbrlFlag='1')
        self.full(extra=(fix,));at=lambda day:self.screen.signal('E10001',day)
        self.assertIsNone(at('2026-06-25'))                                   # published that very day
        first=at('2026-07-01');self.assertEqual([x['doc_id'] for x in first['sources']],['S10001AA']);self.assertEqual(first['known_at'],'2026-06-25 10:00')
        later=at('2026-07-02');self.assertEqual(len(later['sources']),2);self.assertEqual(later['numbers']['sales']['at'],'2026-07-01 10:00')
        self.assertTrue(all(x['at']<'2026-07-01' for x in first['numbers'].values()));self.assertTrue(all(x['at'] for x in first['numbers'].values()))
    def test_signals_are_appended_only_when_the_company_changed(self):
        self.full();count=lambda:self.screen.db.execute('SELECT count(*) FROM screen_signals').fetchone()[0];self.screen.signals(NOON);before=count();self.assertEqual(before,8)
        self.screen.signals(datetime(2027,1,5,4,tzinfo=timezone.utc));self.assertEqual(count(),before)
    def test_availability_counts_ingested_companies_and_reasons(self):
        self.full();a=self.screen.availability(self.screen.signals(NOON));self.assertEqual((a['sales']['have'],a['sales']['of'],a['sales']['pct']),(7,7,100.0));self.assertEqual(a['research'],dict(have=0,of=7,pct=0.0,missing=dict(no_source=7)))
    def test_old_local_layout_is_refused(self):
        self.screen.db.execute('DROP TABLE screen_runs');self.screen.db.execute('CREATE TABLE screen_runs(run_id TEXT)')
        with self.assertRaisesRegex(EDINETError,'schema_mismatch'):sc.Screen(Path(self.t.name).resolve(),UNIVERSE)
    def test_coverage_counts_candidates_only(self):
        self.full();self.assertEqual(self.screen.coverage(),dict(targets=7,ingested=7,valued=7,ingestion_pct=100.0,valuation_pct=100.0))
    def test_mirror_is_off_by_default_and_sends_no_original(self):
        self.full();self.assertEqual(synchronize(self.screen.db,self.screen.root,{},'missing',client_factory=None)['status'],'disabled')
        names={n for n,_,_ in batches(self.screen.db)};self.assertNotIn('documents',names);self.assertNotIn('raw_path',json.dumps(screen_schema.specification()))
    def test_mirror_reads_back_resumes_and_flags_conflicts(self):
        self.full();stored={};self.screen.lists(self.config,self.screen.signals(NOON),NOON)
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
        added=(Path(screen_schema.__file__).parent/'sql/004_screen_lists.sql').read_text();self.assertEqual(added,screen_schema.ddl_004());sql+=added
        priced=(Path(screen_schema.__file__).parent/'sql/005_screen_valuations.sql').read_text();self.assertEqual(priced,screen_schema.ddl_005());sql+=priced
        trial=(Path(screen_schema.__file__).parent/'sql/006_screen_trial.sql').read_text();self.assertEqual(trial,screen_schema.ddl_006());sql+=trial;self.assertEqual((trial.count('ENABLE ROW LEVEL SECURITY'),trial.count('FROM PUBLIC, anon, authenticated, service_role')),(3,3))
        for word in ('DROP','public.','GRANT DELETE'):self.assertNotIn(word,sql)
        plist=make_plist('p',Path('r'),Path('/x'),'u','o','s');self.assertNotEqual(LABEL,'com.jarvis.earnings-db-daily');self.assertEqual(plist['StartCalendarInterval'],dict(Hour=13,Minute=0));self.assertNotIn('EDINET_API_KEY',json.dumps(plist))


if __name__=='__main__':unittest.main()
