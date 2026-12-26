"""Mirror acceptance using fictional issuers, credentials and prices."""
import base64,json,tempfile,unittest,importlib.util
from pathlib import Path
from unittest.mock import patch
from stock_fx_backtest.tests.test_earnings import universe,filing,fact
from stock_fx_backtest.earnings.store import Repository
from stock_fx_backtest.earnings.daily import init_daily,record
from stock_fx_backtest.earnings.mirror import synchronize,dry_run,after_daily,target,credentials,NAMES,sdk
from stock_fx_backtest.earnings.mirror_schema import specification,ddl


def values():
    encoded=base64.urlsafe_b64encode(json.dumps(dict(role='service_role',ref='fictionalproject')).encode()).decode().rstrip('=')
    header=base64.urlsafe_b64encode(json.dumps(dict(alg='HS256',typ='JWT')).encode()).decode().rstrip('=')
    return dict(zip(NAMES,['https://fictionalproject.supabase.co',header+'.'+encoded+'.fictionalsignature','fictionalproject']))
CONFIG=dict(enabled=True,approval_ref='fictional-review-only',expected_project_ref='fictionalproject')


class FakeREST:
    def __init__(self):self.rows={};self.calls=[];self.fail=None
    def schema(self,name):assert name=='earnings';return self
    def table(self,name):self.name=name;return self
    def upsert(self,rows,**kwargs):self.batch=rows;self.kwargs=kwargs;return self
    def execute(self):
        name=self.name;self.calls.append(name)
        if self.fail==name:raise RuntimeError('fiction-sensitive-do-not-report')
        result=[];pk=self.kwargs['on_conflict'].split(',');table=self.rows.setdefault(name,{})
        for row in self.batch:
            k=tuple(row[c] for c in pk);old=table.get(k)
            if name=='daily_observations' and old and old['status']=='succeeded':result.append(old)
            else:table[k]=dict(row);result.append(dict(row))
        return type('Response',(),dict(data=result))()


class MirrorTest(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.root=Path(self.tmp.name)/'state';self.repo=Repository(self.root,universe());init_daily(self.repo);self.remote=FakeREST()
    def tearDown(self):self.repo.close();self.tmp.cleanup()
    def sync(self,**kwargs):
        with patch('stock_fx_backtest.earnings.mirror.credentials',return_value=values()):
            return synchronize(self.repo.db,self.root,CONFIG,'/fictional/secret',client_factory=lambda *_:self.remote,**kwargs)
    def test_schema_reproducible_all_rls_private(self):
        self.assertEqual(len(specification()),24)
        self.assertEqual((Path(__file__).parents[1]/'earnings/sql/001_mirror.sql').read_text(),ddl())
        self.assertEqual(ddl().count('ENABLE ROW LEVEL SECURITY'),24)
        self.assertEqual(ddl().count('FORCE ROW LEVEL SECURITY'),24)
        self.assertNotIn('CREATE TABLE public.',ddl())
    def test_disabled_never_reads_credentials(self):
        with patch('stock_fx_backtest.earnings.mirror.credentials',side_effect=AssertionError()):
            self.assertEqual(synchronize(self.repo.db,self.root,{},'/not-read')['status'],'disabled')
        self.assertFalse((self.root/'mirror').exists())
    def test_wrong_project_and_wrong_role(self):
        v=values();v[NAMES[0]]='https://another.supabase.co'
        with self.assertRaisesRegex(Exception,'project_mismatch'):target(v,CONFIG)
        v=values();v[NAMES[1]]='not-service-role'
        with self.assertRaisesRegex(Exception,'service_role_key_required'):target(v,CONFIG)
    def test_designated_names_only(self):
        p=Path(self.tmp.name)/'secret';v=values();p.write_text('\n'.join(k+'='+s for k,s in v.items())+'\nSUPABASE_ACCESS_TOKEN=forbidden\nBANTO_SUPABASE_WRITE_TOKEN=forbidden\n')
        with patch.dict('os.environ',{},clear=True):self.assertEqual(credentials(p),v)
    def test_full_delta_resume_and_decimal_text(self):
        self.repo.policy('fixture',dict(enabled=True));self.repo.ingest('c0',filing(),[fact(value='12345678901234567890.123456789')],{'fictional':True})
        self.assertEqual(self.sync()['status'],'succeeded');self.assertEqual(self.sync()['rows_sent'],0)
        self.assertEqual(next(iter(self.remote.rows['financials'].values()))['value'],'12345678901234567890.123456789')
        record(self.repo,'2020-03-01','c0','price',dict(status='pending',version='v1'))
        self.assertEqual(self.sync()['rows_sent'],2);self.assertEqual(self.sync()['rows_sent'],0)
    def test_failure_checkpoint_and_secret_sanitizing(self):
        self.remote.fail='companies';r=self.sync();self.assertEqual(r['error'],'mirror_rest_write_failed');self.assertNotIn('sensitive',json.dumps(r))
        self.remote.fail=None;self.assertEqual(self.sync()['status'],'succeeded');self.assertEqual(self.sync()['rows_sent'],0)
    def test_partial_failure_resumes_after_acknowledged_batches(self):
        self.repo.policy('fixture',dict(enabled=True));self.remote.fail='source_policies'
        self.assertEqual(self.sync()['status'],'failed')
        before=self.remote.calls.count('companies');self.remote.fail=None
        self.assertEqual(self.sync()['status'],'succeeded')
        self.assertEqual(self.remote.calls.count('companies'),before)
    def test_provisional_today_does_not_freeze_final_observation(self):
        from datetime import datetime,timezone
        from zoneinfo import ZoneInfo
        day=datetime.now(timezone.utc).astimezone(ZoneInfo('Asia/Tokyo')).date().isoformat()
        with self.repo.db:self.repo.db.execute('INSERT INTO daily_runs VALUES (?,?,?,?)',(day,'start','end',json.dumps(dict(snapshot_phase='provisional'))))
        record(self.repo,day,'c0','price',dict(status='succeeded',version='early'))
        self.assertEqual(self.sync()['status'],'succeeded');self.assertNotIn('daily_observations',self.remote.rows)
        with self.repo.db:self.repo.db.execute('UPDATE daily_runs SET metadata=?',(json.dumps(dict(snapshot_phase='final')),))
        record(self.repo,day,'c0','price',dict(status='succeeded',version='final'),replace_success=True)
        self.assertEqual(self.sync()['status'],'succeeded')
        self.assertEqual(next(iter(self.remote.rows['daily_observations'].values()))['version'],'final')
    def test_frozen_success_conflict(self):
        record(self.repo,'2020-03-01','c0','price',dict(status='succeeded',version='v1'))
        self.assertEqual(self.sync()['status'],'succeeded')
        record(self.repo,'2020-03-01','c0','price',dict(status='succeeded',version='v2'),replace_success=True)
        self.assertEqual(self.sync()['error'],'mirror_evidence_conflict')
        self.assertEqual(next(iter(self.remote.rows['daily_observations'].values()))['version'],'v1')
    def test_dry_run_no_credentials(self):
        with patch('stock_fx_backtest.earnings.mirror.credentials',side_effect=AssertionError()):r=dry_run(self.repo.db)
        self.assertGreater(r['rows'],0);self.assertEqual(r['status'],'dry_run')
    def test_local_capture_survives_remote_failure(self):
        path=Path(self.tmp.name)/'reports';path.mkdir();(path/'20200301.md').write_text('local report\n')
        record(self.repo,'2020-03-01','c0','score',dict(status='succeeded',version='fiction'))
        with patch('stock_fx_backtest.earnings.mirror.synchronize',side_effect=RuntimeError('secret')):
            r=after_daily(self.repo,dict(supabase_mirror=CONFIG),'/secret',dict(day='2020-03-01'),path)
        self.assertEqual(r['status'],'failed');self.assertEqual(self.repo.db.execute('select status from daily_observations').fetchone()[0],'succeeded')
        self.assertNotIn('secret',(path/'20200301.md').read_text());self.assertEqual((path/'20200301.md').read_text().count('Supabase:'),1)
    @unittest.skipUnless(importlib.util.find_spec('httpx') and importlib.util.find_spec('supabase') and importlib.util.find_spec('supabase').origin,'optional SDK validated in CI')
    def test_real_sdk_sends_rest_only_to_earnings_schema(self):
        import httpx
        requests=[];rows=[dict(company_id='fiction',metadata='{}')]
        def send(client,request,**kwargs):
            requests.append(request)
            return httpx.Response(201,json=rows,request=request)
        v=values()
        with patch('httpx.Client.send',send):
            client=sdk(v[NAMES[0]],v[NAMES[1]])
            result=client.schema('earnings').table('companies').upsert(rows,on_conflict='company_id',returning='representation').execute()
        self.assertEqual(result.data,rows);self.assertEqual(len(requests),1)
        self.assertEqual(requests[0].headers['content-profile'],'earnings')
        self.assertEqual(requests[0].url.path,'/rest/v1/companies')
