"""EDINET fixtures are invented; authentication is never written to evidence."""
import io,json,tempfile,unittest,zipfile,urllib.error
from pathlib import Path
from datetime import datetime,timezone
from unittest.mock import Mock,patch
from stock_fx_backtest.tests.test_earnings import universe
from stock_fx_backtest.earnings.store import Repository
from stock_fx_backtest.earnings.daily import init_daily
from stock_fx_backtest.earnings.edinet import Client,Intake,EDINETError,parse_xbrl,select_company,read_key


def listing():
    return dict(docID='SYNTH001',edinetCode='E99999',secCode='00000',filerName='Synthetic 0',docTypeCode='160',periodStart='2026-04-01',periodEnd='2027-03-31',submitDateTime='2026-11-12 12:00',xbrlFlag='1',pdfFlag='1',withdrawalStatus='0',disclosureStatus='0')


def archive(extra='',entity='E99999'):
    xml=f'''<xbrli:xbrl xmlns:xbrli="http://www.xbrl.org/2003/instance" xmlns:iso4217="http://www.xbrl.org/2003/iso4217" xmlns:dei="http://disclosure.edinet-fsa.go.jp/taxonomy/jpdei/fiction" xmlns:p="http://disclosure.edinet-fsa.go.jp/taxonomy/jppfs/fiction" xmlns:bad="https://example.org/extension">
    <dei:EDINETCodeDEI>{entity}</dei:EDINETCodeDEI><dei:WhetherConsolidatedFinancialStatementsArePreparedDEI>true</dei:WhetherConsolidatedFinancialStatementsArePreparedDEI><dei:AccountingStandardsDEI>JGAAP</dei:AccountingStandardsDEI>
    <xbrli:context id="Current"><xbrli:entity><xbrli:identifier scheme="fiction">{entity}</xbrli:identifier></xbrli:entity><xbrli:period><xbrli:startDate>2026-04-01</xbrli:startDate><xbrli:endDate>2026-09-30</xbrli:endDate></xbrli:period></xbrli:context>
    <xbrli:unit id="JPY"><xbrli:measure>iso4217:JPY</xbrli:measure></xbrli:unit>
    <p:NetSales contextRef="Current" unitRef="JPY" decimals="-6">123456789012345</p:NetSales>
    <p:OperatingIncome contextRef="Current" unitRef="JPY" decimals="-6">-123</p:OperatingIncome>
    <bad:NetSales contextRef="Current" unitRef="JPY">999</bad:NetSales>{extra}</xbrli:xbrl>'''.encode()
    buf=io.BytesIO()
    with zipfile.ZipFile(buf,'w',zipfile.ZIP_DEFLATED) as z:z.writestr('XBRL/PublicDoc/fiction.xbrl',xml)
    return buf.getvalue()


class EDINETTest(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.root=Path(self.tmp.name)/'state';self.repo=Repository(self.root,universe());init_daily(self.repo)
    def tearDown(self):self.repo.close();self.tmp.cleanup()
    def test_literal_key_only(self):
        p=Path(self.tmp.name)/'secret';p.write_text('OTHER=do-not-read\nEDINET_API_KEY="synthetic-edinet-key"\n')
        with patch.dict('os.environ',{},clear=True):self.assertEqual(read_key(p),'synthetic-edinet-key')
        p.write_text('EDINET_API_KEY=$(fiction)\n')
        with patch.dict('os.environ',{},clear=True):self.assertIsNone(read_key(p))
    def test_listed_master_exclusions_aliases_and_benchmark(self):
        import csv
        from stock_fx_backtest.earnings.edinet_master import listed_master
        text=io.StringIO();writer=csv.writer(text)
        writer.writerow(['fictional master'])
        writer.writerow(['ＥＤＩＮＥＴコード','上場区分','証券コード','提出者名','提出者名（英字）'])
        writer.writerow(['E99999','上場','00000','Synthetic 0',''])
        writer.writerow(['E99998','上場','00020','Synthetic 3',''])
        for i in range(7):
            for j,alias in enumerate((f'Old Synthetic {i}',f'Successor Synthetic {i}')):
                writer.writerow([f'E{90000+i:05d}','上場',f'{1000+i*2+j}0',alias,''])
        b=io.BytesIO()
        with zipfile.ZipFile(b,'w') as z:z.writestr('fiction.csv',text.getvalue().encode('cp932'))
        result=listed_master(b.getvalue(),self.repo.universe)
        self.assertEqual(result['excluded_count'],14)
        self.assertEqual(result['eligible_candidate_count'],1)
        self.assertEqual(len(result['companies']),2)
        benchmark=next(c for c in result['companies'] if c['role']=='benchmark')
        self.assertFalse(benchmark['candidate_allowed'])
    def test_daily_missing_key_continues_and_ir_success_has_priority(self):
        from stock_fx_backtest.earnings.daily import Daily
        config=dict(companies=['c0'],price_companies=[],edinet=dict(enabled=True,ir_fallback=True))
        job=Daily(self.repo,config,Mock(),'2026-12-26',clock=datetime(2026,12,26,tzinfo=timezone.utc))
        job.ir=Mock(return_value=dict(status='succeeded',version='official-ir',source_url='https://example.org/ir'))
        job.fx=Mock(return_value=dict(status='succeeded'))
        job.guidance_summary=Mock(return_value=dict(status='pending'))
        job.score=Mock(return_value=dict(status='pending'))
        summary=job.run(Path(self.tmp.name)/'reports')
        row=self.repo.db.execute("SELECT payload FROM daily_observations WHERE kind='edinet'").fetchone()
        self.assertEqual(json.loads(row[0])['reason'],'edinet_key_unset')
        self.assertEqual(summary['totals']['failed'],0)
        self.assertEqual(summary['new_edinet_filings'],0)
        # A subsequent attempt after setup must continue checking an available IR
        # page, even when EDINET statutory reports can be used as a fallback.
        self.repo.db.execute('DELETE FROM daily_observations')
        with patch('stock_fx_backtest.earnings.edinet.Intake') as intake:
            intake.return_value.company.return_value=dict(status='succeeded',version='statutory')
            job.run(Path(self.tmp.name)/'reports')
        row=self.repo.db.execute("SELECT payload FROM daily_observations WHERE kind='ir'").fetchone()
        self.assertEqual(json.loads(row[0])['version'],'official-ir')
    def test_keyed_url_is_never_returned_or_redirected_or_logged(self):
        opener=Mock();r=Mock();r.__enter__=Mock(return_value=r);r.__exit__=Mock(return_value=False);r.read.return_value=b'{"metadata":{"status":"200"},"results":[]}';r.headers={'Content-Type':'application/json'};opener.open.return_value=r
        c=Client(self.root,'synthetic-edinet-key',opener=opener,sleep=Mock());result=c.get('documents.json?date=2026-11-12&type=2')
        self.assertNotIn('synthetic-edinet-key',json.dumps({k:v for k,v in result.items() if k!='body'}))
        req=opener.open.call_args.args[0];self.assertIn('Subscription-Key=',req.full_url);self.assertNotIn('Authorization',req.headers)
        opener.open.side_effect=urllib.error.HTTPError(req.full_url,403,'synthetic-edinet-key',{},None)
        with self.assertRaisesRegex(EDINETError,'^edinet_http_403$'):c.get('documents.json?date=2026-11-12&type=2')
        self.assertEqual(opener.open.call_count,2) # one request per call; no retries
        opener.open.side_effect=None;r.read.return_value=b'synthetic-edinet-key'
        with self.assertRaisesRegex(EDINETError,'secret_response_rejected'):c.get('documents/SYNTH001?type=1')
    def test_company_code_name_and_all_excluded_aliases(self):
        item=listing();self.assertEqual(select_company(self.repo.universe,['c0'],item)['company_id'],'c0')
        with self.assertRaisesRegex(EDINETError,'name_mismatch'):select_company(self.repo.universe,['c0'],item|dict(filerName='Other Issuer'))
        for i in range(7):
            for alias in (f'Old Synthetic {i}',f'Successor Synthetic {i}'):
                with self.assertRaises(ValueError):select_company(self.repo.universe,[alias],item)
    def test_xbrl_entity_scope_unit_precision_and_half_year(self):
        facts,issues=parse_xbrl(archive(),listing())
        self.assertEqual(len(facts),2);self.assertEqual(facts[0]['value'],'123456789012345')
        self.assertEqual(facts[0]['precision_decimals'],'-6');self.assertEqual(facts[0]['period_end'],'2026-09-30')
        self.assertEqual(facts[0]['basis'],'累計');self.assertEqual(facts[1]['value'],'-123')
        self.assertTrue(all(f['status']=='extracted' for f in facts))
        with self.assertRaisesRegex(EDINETError,'entity_mismatch'):parse_xbrl(archive(entity='E11111'),listing())
        facts,issues=parse_xbrl(archive('<p:Assets contextRef="Current" unitRef="UNKNOWN">9</p:Assets>'),listing())
        self.assertEqual(len(facts),2);self.assertEqual(issues[0]['kind'],'unit_unresolved')
        extra='<xbrli:unit id="DPS"><xbrli:divide><xbrli:unitNumerator><xbrli:measure>iso4217:JPY</xbrli:measure></xbrli:unitNumerator><xbrli:unitDenominator><xbrli:measure>xbrli:shares</xbrli:measure></xbrli:unitDenominator></xbrli:divide></xbrli:unit><p:DividendPaidPerShareSummaryOfBusinessResults contextRef="Current" unitRef="DPS" decimals="2">12.50</p:DividendPaidPerShareSummaryOfBusinessResults>'
        facts,_=parse_xbrl(archive(extra),listing());dividend=next(f for f in facts if f['metric']=='dividend_per_share')
        self.assertEqual(dividend['unit'],'JPY/shares');self.assertEqual(dividend['value'],'12.50')
    def test_nil_is_missing_not_zero_and_future_values_are_not_actual(self):
        extra='<p:Assets xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance" contextRef="Current" unitRef="JPY" xsi:nil="true"/>'
        facts,_=parse_xbrl(archive(extra),listing());missing=next(f for f in facts if f['metric']=='assets')
        self.assertIsNone(missing['value']);self.assertEqual(missing['status'],'missing')
        body=archive();z=zipfile.ZipFile(io.BytesIO(body));xml=z.read(z.namelist()[0]).replace(b'2026-09-30',b'2027-03-31');b=io.BytesIO()
        with zipfile.ZipFile(b,'w') as target:target.writestr('XBRL/PublicDoc/future.xbrl',xml)
        facts,issues=parse_xbrl(b.getvalue(),listing());self.assertEqual(facts,[]);self.assertTrue(any(i['kind']=='future_context_ignored' for i in issues))
    def test_zip_traversal_and_xml_entities_rejected(self):
        b=io.BytesIO()
        with zipfile.ZipFile(b,'w') as z:z.writestr('../evil.xbrl','bad')
        with self.assertRaisesRegex(EDINETError,'zip_path'):parse_xbrl(b.getvalue(),listing())
        b=io.BytesIO()
        with zipfile.ZipFile(b,'w') as z:z.writestr('XBRL/PublicDoc/a.xbrl','<!DOCTYPE x [<!ENTITY x SYSTEM "file:///etc/passwd">]><x/>')
        with self.assertRaisesRegex(EDINETError,'xml_entities'):parse_xbrl(b.getvalue(),listing())
    def test_list_filter_originals_cache_idempotency_and_no_future_fiscal_end(self):
        from stock_fx_backtest.earnings.model import digest
        network=[]
        def fetch(route):
            network.append(route)
            body=json.dumps(dict(results=[listing(),listing()|dict(secCode='99990',filerName='Other',docID='SYNTH002')])).encode() if route.startswith('documents.json') else archive() if route.endswith('type=1') else b'%PDF-fictional'
            return dict(body=body,content_type='application/json' if route.startswith('documents.json') else 'application/octet-stream',sha256=digest(body),url='https://api.edinet-fsa.go.jp/api/v2/'+route,retrieved_at='2026-12-26T00:00:00+00:00')
        client=Client(self.root,'synthetic-edinet-key',opener=Mock(),sleep=Mock());client.get=fetch
        job=Intake(self.repo,client,['c0'],clock=datetime(2026,12,26,tzinfo=timezone.utc));job.scan('2026-11-12','2026-11-12',True)
        result=job.company(self.repo.universe.resolve('c0'));self.assertEqual(result['status'],'pending');self.assertEqual(result['missing_document_types'],['annual']);self.assertEqual(len(network),3)
        self.assertEqual(self.repo.db.execute('select period_end from filings').fetchone()[0],'2026-09-30')
        self.assertEqual(self.repo.db.execute('select count(*) from financials').fetchone()[0],2)
        self.assertEqual(self.repo.db.execute('select count(*) from daily_announcements').fetchone()[0],1)
        self.assertEqual(job.company(self.repo.universe.resolve('c0'))['status'],'pending');self.assertEqual(len(network),3)
        self.assertNotIn('Other',(self.root/'edinet/lists/2026-11-12.json').read_text())
