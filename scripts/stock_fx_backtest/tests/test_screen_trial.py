"""Two saved orders and the paper trial. Companies, prices and amounts are invented."""
import copy,json,tempfile,unittest
from datetime import date,datetime,timedelta,timezone
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch

from stock_fx_backtest.costs import eshiten_kobetsu
from stock_fx_backtest.earnings import schedule,screen as sc,screen_credit as cr,screen_lists as sl,screen_prices as sp,screen_trial as st
from stock_fx_backtest.tests.test_screen import NOON,UNIVERSE,FakeClient,master,report


def row(code,score='0.5',per='10',pbr='1',rank='1',peers='化学',industry='化学',held='',**kw):
    return dict(edinet_code=code,symbol=code+'.T',score=score,per=per,pbr=pbr,rank=rank,peers=peers,industry=industry,held_ratio=held)|kw


class OrderTest(unittest.TestCase):
    def setUp(self):self.config=st.load_trial()
    def order(self,rows,name='growth',minimum=1):return {r['edinet_code']:r for r in st.order(rows,self.config['mix'][name],self.config['cheap'],minimum)}
    def test_conditions_are_fixed_as_decided_and_each_has_a_reason(self):
        mix=self.config['mix'];self.assertEqual([(mix[k]['points'],mix[k]['cheap']) for k in st.LISTS],[(7,3),(5,5)]);self.assertEqual((self.config['cheap']['per'],self.config['cheap']['pbr']),(1,1));self.assertEqual(self.config['pbr_mark']['share'],0.10)
        changed=copy.deepcopy(self.config);changed['mix']['growth']['cheap']=4;self.assertNotEqual(st.trial_id(changed),st.trial_id(self.config))
    def test_cheapness_moves_only_the_second_order(self):
        got=self.order([row('a','0.6',per='30',pbr='3',rank='1'),row('b','0.5',per='10',pbr='1',rank='2')])
        self.assertEqual([(got[c]['rank_without'],got[c]['rank_with']) for c in 'ab'],[(1,2),(2,1)]);self.assertEqual(got['b']['cheap'],Decimal('0.75'));self.assertEqual(got['b']['mixed'],(Decimal('0.5')*7+Decimal('0.75')*3)/10)
        # Half PER, half PBR: opposite positions cancel out.
        got=self.order([row('a',per='30',pbr='1'),row('b',per='10',pbr='3',rank='2')],'dividend');self.assertEqual(got['a']['cheap'],got['b']['cheap'])
    def test_cheapness_is_judged_among_the_same_peers(self):
        got=self.order([row('a',pbr='1'),row('b',pbr='2',rank='2'),row('c',pbr='8',per='80',rank='3',peers='機械',industry='機械'),row('d',pbr='9',per='90',rank='4',peers='機械',industry='機械')]);self.assertEqual(got['a']['cheap_pbr'],got['c']['cheap_pbr'])
    def test_missing_ratio_leaves_both_orders_and_is_followed_apart(self):
        got=self.order([row('a',per=None,held='eps_not_positive'),row('b',rank='2'),row('c',rank=None,score=None)]);self.assertEqual((got['a']['pool'],got['a']['pool_reason'],got['a']['rank_without'],got['a']['rank_with']),('apart','no_ratio:eps_not_positive',None,None))
        self.assertEqual((got['b']['rank_without'],got['b']['rank_with'],got['c']['pool']),(1,1,'held'));self.assertEqual(self.order([row('a')],minimum=2)['a']['pool_reason'],'too_few_peers')
    def test_mark_covers_the_highest_tenth_and_ties(self):
        rows=[row(str(i),pbr=str(i)) for i in range(20)]+[row('x',pbr=None)];self.assertEqual(st.marked(rows,0.1),{'18','19'});self.assertEqual(st.marked(rows+[row('y',pbr='18')],0.1),{'18','19','y'});self.assertEqual(st.marked(rows[:5],0.1),set())


class TradeTest(unittest.TestCase):
    """Prices: 30000 doubles, 30010 splits and stays flat, 30020 never trades, 30030 stops."""
    def setUp(self):
        t=tempfile.TemporaryDirectory();self.addCleanup(t.cleanup);self.prices=sp.Prices(Path(t.name).resolve());self.addCleanup(self.prices.close);self.trade=st.load_trial()['trade']
        self.days=[d.isoformat() for i in range(120) if (d:=date(2027,1,4)+timedelta(days=i)).weekday()<5]
        for i,day in enumerate(self.days):
            self.prices.db.execute('INSERT INTO days VALUES (?,1,?,?)',(day,'x','x'))
            for code,close,factor in (('30000',1000 if i<5 else 500 if i<10 else 2000,'1'),('30010',1000 if i<20 else 500,'0.5' if i==20 else '1'),('30020',None,'1'),('30030',100 if i<30 else None,'1'),('13060',100+i,'1')):
                self.prices.db.execute("INSERT INTO closes VALUES (?,?,?,'1','1',?,NULL)",(code,day,None if close is None else str(close),factor))
        self.paths=st.Paths(self.prices)
    def run_(self,*codes,end=60):return st.run_group(self.paths,list(codes),self.days[0],self.days[end],self.trade)
    def test_split_is_not_a_loss_and_costs_are_the_brokers(self):
        r=self.run_('30010');self.assertEqual((r['gross'],r['filled'],r['stopped']),(0,1,0));unit=Decimal(300000);sold=unit/(1+Decimal('0.0005'))*(1-Decimal('0.0005'));fee=lambda x:Decimal(str(eshiten_kobetsu(float(x))))
        self.assertAlmostEqual(float(r['net']),float((sold-fee(sold)-fee(unit))/unit-1),12);self.assertAlmostEqual(float(r['cost']),float(r['gross']-r['net']),12)
    def test_largest_fall_is_from_the_peak_on_the_way(self):
        r=self.run_('30000');self.assertEqual(r['gross'],1);self.assertAlmostEqual(float(r['max_drop']),0.5,2)
    def test_no_trade_stays_in_cash_and_a_stopped_share_is_counted(self):
        r=self.run_('30020','30030');self.assertEqual((r['companies'],r['filled'],r['stopped'],r['gross']),(2,1,1,0));self.assertEqual(self.run_()['net'],None)
    def test_unread_weekday_is_not_taken_for_a_holiday(self):
        self.assertTrue(self.paths.complete(self.days[0],self.days[9]));self.prices.db.execute('DELETE FROM days WHERE day=?',(self.days[3],));self.assertFalse(st.Paths(self.prices).complete(self.days[0],self.days[9]))


class MonthTest(unittest.TestCase):
    def setUp(self):
        t=tempfile.TemporaryDirectory();self.addCleanup(t.cleanup);self.root=Path(t.name).resolve();self.screen=sc.Screen(self.root,UNIVERSE);self.addCleanup(self.screen.close);self.prices=sp.Prices(self.root);self.addCleanup(self.prices.close)
        weights=sl.load_weights();weights['lines']['min_peers']['value']=1
        for p in (patch.object(sc,'quiet',return_value=False),patch.object(st,'load_weights',return_value=weights)):p.start();self.addCleanup(p.stop)
        config=dict(sc.DEFAULTS,lookback_days=200,lists=weights);self.screen.load_master(master());self.screen.intake(FakeClient(),config,NOON);self.screen.measure(NOON);self.lists=lambda:self.screen.lists(config,self.screen.signals(NOON),NOON)
        self.add(date(2026,3,20),date(2026,10,2));self.reports=self.root/'reports'
    def add(self,start,end):
        for i in range((end-start).days+1):
            day=(start+timedelta(days=i))
            if day.weekday()>4:continue
            self.prices.db.execute('INSERT INTO days VALUES (?,1,?,?)',(day.isoformat(),'x','x'))
            for n,code in enumerate(('30020','30030','30040','13060')):self.prices.db.execute("INSERT INTO closes VALUES (?,?,?,'1','1','1',NULL)",(code,day.isoformat(),str(1000+n)))
        self.prices.db.commit()
    def step(self,clock=NOON):return st.step(self.screen,self.prices,self.reports,clock)
    def ranks(self):return [dict(r) for r in self.screen.db.execute('SELECT * FROM screen_ranks ORDER BY list,symbol')]
    def final(self):self.lists();self.assertEqual(sp.value_all(self.screen,self.prices,'2026-12')['status'],'final')
    def test_nothing_is_saved_before_both_tables_are_final(self):
        self.assertEqual(self.step()['saved'],[]);self.lists();self.assertEqual(self.step()['saved'],[]);self.assertEqual(self.ranks(),[])
    def test_saved_once_with_both_orders_and_never_rebuilt(self):
        self.final();self.assertEqual(self.step()['saved'],['2026-12']);first=self.ranks();self.assertEqual({r['list'] for r in first},{'growth','dividend'});self.assertTrue(any(r['rank_without'] and r['rank_with'] for r in first));self.assertEqual(self.step()['saved'],[]);self.assertEqual(self.ranks(),first)
        self.assertFalse({'E20001','E90000'}&{r['edinet_code'] for r in first});self.assertTrue(self.screen.exclusion_ok());self.assertIn('発注ではない',(self.reports/'two_versions_202612.md').read_text())
    def test_purchase_follows_the_saving_and_results_wait_for_prices(self):
        self.final();self.assertEqual(self.step()['states']['2026-12']['state'],'waiting_entry_price')
        # Saved on Saturday 2026-12-26: the price of that week is never a purchase price.
        self.add(date(2026,10,5),date(2026,12,28));state=self.step()['states']['2026-12'];self.assertEqual((state['state'],state['entry_day']),('waiting_exit_price','2026-12-28'))
        self.add(date(2026,12,29),date(2027,3,19));self.assertEqual(self.step()['states']['2026-12']['state'],'waiting_exit_price')
        self.add(date(2027,3,22),date(2027,3,22));self.assertEqual(self.step()['states']['2026-12']['state'],'done');rows=[dict(r) for r in self.screen.db.execute('SELECT * FROM screen_trials')]
        self.assertEqual({(r['list'],r['variant']) for r in rows},{(l,v) for l in st.LISTS for v in ('without','with','apart')});pair={r['variant']:r for r in rows if r['list']=='growth'}
        self.assertEqual(*[{k:pair[v][k] for k in ('companies','entry_day','exit_day','trial')} for v in ('without','with')]);self.assertEqual(pair['with']['exit_day'],'2027-03-22');self.assertEqual(self.step()['saved'],[]);self.assertEqual(len(rows),self.screen.db.execute('SELECT count(*) FROM screen_trials').fetchone()[0])
    def test_month_saved_late_is_a_record_and_changed_conditions_are_not_scored(self):
        self.final();self.step(datetime(2027,1,2,4,tzinfo=timezone.utc));self.assertEqual({r['traded'] for r in self.ranks()},{'0'});self.assertEqual(self.step()['states']['2026-12']['state'],'record_only')
        self.screen.db.execute("UPDATE screen_ranks SET traded='1',trial='other'");self.assertEqual(self.step()['states']['2026-12']['state'],'conditions_changed')
    def test_exclusion_added_later_leaves_the_orders_too(self):
        self.final();self.step();self.screen.db.execute("UPDATE screen_companies SET candidate_allowed='0' WHERE edinet_code='E30003'");self.assertFalse(self.screen.exclusion_ok())
    def test_reports_published_after_the_price_are_told_apart(self):
        self.final();self.screen.db.execute("UPDATE screen_lists SET known_at='2026-12-20 10:00' WHERE edinet_code='E30003'");self.step();self.assertEqual({r['edinet_code'] for r in self.ranks() if r['late_report']=='1'},{'E30003'})


def schedule_block(short='700',long='2027年９月～2041年６月',unit='千円'):
    table=f'<table><tr><td>区分</td><td>当期首残高({unit})</td><td>当期末残高({unit})</td><td>平均利率</td><td>返済期限</td></tr><tr><td>短期借入金</td><td>1</td><td>{short}</td><td>1</td><td>―</td></tr><tr><td>１年以内に返済予定の長期借入金</td><td>1</td><td>－</td><td>1</td><td>―</td></tr><tr><td>長期借入金(１年以内に返済予定のものを除く)</td><td>1</td><td>300</td><td>1</td><td>{long}</td></tr><tr><td>リース債務</td><td>1</td><td>9</td><td>1</td><td>2027年</td></tr></table>'
    import html
    return '<c:AnnexedConsolidatedDetailedScheduleOfBorrowingsTextBlock contextRef="CurrentYearDuration">'+html.escape(table)+'</c:AnnexedConsolidatedDetailedScheduleOfBorrowingsTextBlock>'


class CreditTest(unittest.TestCase):
    def read(self,extra='',**kw):return cr.read(report(extra=extra,**kw),'E10001','consolidated')
    def test_due_amount_and_stated_period(self):
        r=self.read(schedule_block(short='0'));self.assertEqual((r['due_1y'],r['long_term_until'],r['unconfirmed']),(700,'2027年９月～2041年６月',[]))
    def test_smaller_than_the_schedule_is_unconfirmed_not_shown(self):
        r=self.read(schedule_block(short='9,000'));self.assertIsNone(r['due_1y']);self.assertIn('due_1y',r['unconfirmed'])
    def test_missing_schedule_and_missing_debt_are_never_zero(self):
        r=self.read(debt=False);self.assertIsNone(r['due_1y']);self.assertEqual(r['unconfirmed'],['due_1y','long_term_until'])
        stated='<c:AnnexedConsolidatedDetailedScheduleOfBorrowingsTextBlock contextRef="CurrentYearDuration">該当事項はありません。</c:AnnexedConsolidatedDetailedScheduleOfBorrowingsTextBlock>';r=self.read(stated,debt=False);self.assertEqual((r['due_1y'],r['long_term_until'],r['unconfirmed']),(0,'借入なしと記載',[]))
    def test_bonds_without_a_readable_date_are_unconfirmed(self):
        r=self.read(schedule_block(short='0')+'<c:BondsPayable contextRef="CurrentYearInstant" unitRef="JPY">5</c:BondsPayable>');self.assertEqual(r['unconfirmed'],['bonds_until'])


class ReleaseTest(unittest.TestCase):
    def test_installed_copy_contains_the_conditions(self):
        with tempfile.TemporaryDirectory() as t:self.assertTrue((schedule.deploy(Path(t))/'stock_fx_backtest/earnings/screen_trial.json').exists())


if __name__=='__main__':unittest.main()
