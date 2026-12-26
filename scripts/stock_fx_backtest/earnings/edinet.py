"""Scoped EDINET v2 intake. Authenticated URLs never enter evidence or diagnostics."""
import argparse
import base64
import io
import json
import os
import re
import ssl
import time
import urllib.error
import urllib.parse
import urllib.request
import zipfile
import xml.etree.ElementTree as ET
from datetime import date,datetime,timedelta,timezone
from pathlib import Path,PurePosixPath
from zoneinfo import ZoneInfo

from .model import Universe,decimal,digest,normalize,now,write_private
from .store import Repository

BASE='https://api.edinet-fsa.go.jp/api/v2/'
TYPES={'120':'annual','130':'annual','160':'semiannual','170':'semiannual'}
PARSER_VERSION='edinet-xbrl-v3'
XBRLI='http://www.xbrl.org/2003/instance'
METRICS={
 'sales':('NetSales','NetSalesIFRS','RevenueIFRS','Revenue','NetSalesSummaryOfBusinessResults','RevenueIFRSSummaryOfBusinessResults'),
 'insurance_revenue':('InsuranceRevenueIFRS','InsuranceRevenueIFRSKeyFinancialData'),
 'operating_revenue_financial':('OperatingRevenue1','OperatingRevenue1SummaryOfBusinessResults'),
 'operating_income':('OperatingIncome','OperatingProfitLossIFRS','OperatingProfitLoss'),
 'business_profit':('ProfitLossFromBusinessActivitiesIFRS',),
 'net_income':('ProfitLossAttributableToOwnersOfParent','ProfitLossAttributableToOwnersOfParentIFRS','ProfitLossAttributableToOwnersOfParentSummaryOfBusinessResults'),
 'net_assets':('NetAssets','EquityIFRS','Equity'),
 'equity':('EquityAttributableToOwnersOfParentIFRS','EquityAttributableToOwnersOfParent',),
 'assets':('Assets','AssetsIFRS','TotalAssetsSummaryOfBusinessResults'),
 'cfo':('NetCashProvidedByUsedInOperatingActivities','NetCashProvidedByUsedInOperatingActivitiesIFRS','CashFlowsFromUsedInOperatingActivitiesIFRS','CashFlowsFromUsedInOperatingActivities','NetCashProvidedByUsedInOperatingActivitiesSummaryOfBusinessResults','CashFlowsFromUsedInOperatingActivitiesIFRSSummaryOfBusinessResults'),
 'cfi':('NetCashProvidedByUsedInInvestingActivities','NetCashProvidedByUsedInInvestingActivitiesIFRS','CashFlowsFromUsedInInvestingActivitiesIFRS','CashFlowsFromUsedInInvestingActivities'),
 'cash':('CashAndCashEquivalentsIFRS','CashAndCashEquivalents','CashAndDeposits'),
 'dividend_per_share':('DividendPaidPerShareSummaryOfBusinessResults','DividendPerShare'),
 'shares':('TotalNumberOfIssuedSharesSummaryOfBusinessResults','NumberOfIssuedAndOutstandingSharesAtTheEndOfFiscalYearIncludingTreasuryStock'),
}


class EDINETError(Exception):
    """Constant codes only. Never include an upstream URL/body/exception message."""


def read_key(path):
    value=os.environ.get('EDINET_API_KEY')
    if value is None and Path(path).expanduser().exists():
        for line in Path(path).expanduser().read_text().splitlines():
            match=re.match(r'^\s*(?:export\s+)?EDINET_API_KEY\s*=\s*(.*?)\s*$',line)
            if match:
                value=match[1]
                if value[:1] in ('"',"'") and value[-1:]==value[:1]:value=value[1:-1]
                else:value=value.split(' #',1)[0].strip()
                break
    return value if value and re.fullmatch(r'[A-Za-z0-9_-]{16,256}',value) else None


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self,*args,**kwargs):raise EDINETError('edinet_redirect_rejected')


class Client:
    def __init__(self,root,key,*,opener=None,sleep=time.sleep):
        if opener is None:
            import certifi
            opener=urllib.request.build_opener(NoRedirect(),urllib.request.HTTPSHandler(context=ssl.create_default_context(cafile=certifi.where())))
        self.root=Path(root);self.key=key;self.opener=opener;self.sleep=sleep;self.last=0
    def get(self,route):
        if not self.key:raise EDINETError('edinet_key_unset')
        if not re.fullmatch(r'documents\.json\?date=\d{4}-\d{2}-\d{2}&type=2|documents/[A-Z0-9]{8}\?type=[12]',route):
            raise EDINETError('invalid_edinet_route')
        self.sleep(max(0,1.05-(time.monotonic()-self.last)));self.last=time.monotonic()
        public=BASE+route
        # Only this request object ever contains Subscription-Key. No redirect,
        # arbitrary exception string, header logging or response URL is retained.
        req=urllib.request.Request(public+'&Subscription-Key='+urllib.parse.quote(self.key,safe=''),headers={'User-Agent':'EarningsResearch/0.2 LocalPersonalResearch'})
        try:
            with self.opener.open(req,timeout=40) as response:
                body=response.read(80_000_001);kind=response.headers.get('Content-Type','')
            if len(body)>80_000_000:raise EDINETError('edinet_response_too_large')
            if self.key.encode() in body:raise EDINETError('edinet_secret_response_rejected')
            if 'json' in kind or body[:1] in (b'{',b'['):
                data=json.loads(body)
                status=str(data.get('metadata',{}).get('status',data.get('StatusCode','200')))
                if status!='200':raise EDINETError('edinet_api_'+status if status.isdigit() else 'edinet_api_error')
            return dict(url=public,retrieved_at=now(),content_type=kind,sha256=digest(body),body=body)
        except urllib.error.HTTPError as exc:raise EDINETError('edinet_http_'+str(exc.code)) from None
        except (urllib.error.URLError,TimeoutError,OSError):raise EDINETError('edinet_network_unavailable') from None
    def save(self,response):
        path=self.root/'daily_raw'/(response['sha256']+'.json')
        if not path.exists():write_private(path,{k:v for k,v in response.items() if k!='body'}|dict(body_base64=base64.b64encode(response['body']).decode()))
        return str(path.relative_to(self.root))


def select_company(universe,targets,item):
    code=item.get('secCode') or ''
    if len(code)!=5 or not code.endswith('0'):return None
    for identity in targets:
        c=universe.resolve(identity)
        if c['market']=='JP' and c['symbol'].split('.')[0]==code[:-1]:
            expected=normalize(c['name']).replace('株式会社','')
            actual=normalize(item.get('filerName','')).replace('株式会社','')
            if not expected or expected not in actual:raise EDINETError('edinet_filer_name_mismatch')
            if not re.fullmatch(r'E\d{5}',item.get('edinetCode','')):raise EDINETError('edinet_entity_missing')
            return c
    return None


def documents_from_zip(body):
    try:z=zipfile.ZipFile(io.BytesIO(body))
    except Exception:raise EDINETError('edinet_not_zip') from None
    with z:
        files=z.infolist()
        if len(files)>3000 or sum(i.file_size for i in files)>300_000_000:raise EDINETError('edinet_zip_limit')
        result=[]
        for item in files:
            name=item.filename;p=PurePosixPath(name)
            if p.is_absolute() or '..' in p.parts or '\\' in name or ((item.external_attr>>16)&0o170000)==0o120000:
                raise EDINETError('edinet_zip_path_rejected')
            if '/PublicDoc/' in '/'+name and name.endswith('.xbrl'):
                if item.file_size>30_000_000:raise EDINETError('edinet_xbrl_limit')
                data=z.read(item)
                if b'<!DOCTYPE' in data.upper() or b'<!ENTITY' in data.upper():raise EDINETError('edinet_xml_entities_rejected')
                result.append((name,data))
        if not result:raise EDINETError('edinet_instance_missing')
        return result


def parse_xbrl(body,item):
    """Literal instance facts. Dimensions, entity, units and periods are checked.

    XBRL decimals is precision, NOT scale. Net assets is kept separate from equity
    attributable to owners. Machine extraction never becomes verified automatically.
    """
    facts=[];issues=[]
    for name,raw in documents_from_zip(body):
        try:root=ET.fromstring(raw)
        except ET.ParseError:raise EDINETError('edinet_xml_invalid') from None
        local=lambda tag:tag.rsplit('}',1)[-1]
        dei={local(e.tag):(e.text or '').strip() for e in root if 'dei' in e.tag.lower()}
        consolidated=dei.get('WhetherConsolidatedFinancialStatementsArePreparedDEI')
        accounting=dei.get('AccountingStandardsDEI','')
        declared=dei.get('EDINETCodeDEI')
        if declared and declared!=item['edinetCode']:raise EDINETError('edinet_instance_entity_mismatch')
        contexts={};units={}
        for e in root:
            if e.tag=='{'+XBRLI+'}context':
                entity=e.find('.//{'+XBRLI+'}identifier');period=e.find('{'+XBRLI+'}period')
                if entity is None or period is None or (entity.text or '').split('-')[0]!=item['edinetCode']:continue
                dims=[(local(x.tag),(x.text or '')) for x in e.iter() if local(x.tag) in ('explicitMember','typedMember')]
                if any(k=='typedMember' or not re.search(r'(?:Consolidated|NonConsolidated)Member$',v) for k,v in dims):continue
                scope='standalone' if any(v.endswith('NonConsolidatedMember') for _,v in dims) else 'consolidated' if consolidated in ('true','1') or any(v.endswith(':ConsolidatedMember') for _,v in dims) else 'standalone' if consolidated in ('false','0') else None
                if not scope:continue
                instant=period.find('{'+XBRLI+'}instant');start=period.find('{'+XBRLI+'}startDate');end=period.find('{'+XBRLI+'}endDate')
                if instant is not None:contexts[e.attrib['id']]=dict(period_start='',period_end=instant.text,scope=scope,basis='時点')
                elif start is not None and end is not None:
                    days=(date.fromisoformat(end.text)-date.fromisoformat(start.text)).days+1
                    contexts[e.attrib['id']]=dict(period_start=start.text,period_end=end.text,scope=scope,basis='通期' if days>=300 else '累計')
            elif e.tag=='{'+XBRLI+'}unit':
                measures=[(x.text or '').split(':')[-1] for x in e.iter() if x.tag=='{'+XBRLI+'}measure']
                units[e.attrib['id']]='JPY/shares' if e.find('{'+XBRLI+'}divide') is not None and measures==['JPY','shares'] else measures[0] if len(measures)==1 else None
        for e in root:
            tag=local(e.tag);matches=[m for m,names in METRICS.items() if tag in names]
            if not matches or e.attrib.get('contextRef') not in contexts:continue
            # Extensions with coincidentally identical local names are not trusted.
            namespace=e.tag.split('}')[0].lstrip('{')
            if not namespace.startswith(('http://disclosure.edinet-fsa.go.jp/taxonomy/','https://disclosure.edinet-fsa.go.jp/taxonomy/','http://xbrl.ifrs.org/taxonomy/','https://xbrl.ifrs.org/taxonomy/')):continue
            ctx=contexts[e.attrib['contextRef']];metric=matches[0];measure=units.get(e.attrib.get('unitRef'),[])
            if ctx['period_end']>item['submitDateTime'][:10]:
                issues.append(dict(kind='future_context_ignored',metric=metric));continue
            expected='shares' if metric=='shares' else 'JPY/shares' if metric=='dividend_per_share' else 'JPY'
            if measure!=expected:issues.append(dict(kind='unit_unresolved',metric=metric));continue
            nil=e.attrib.get('{http://www.w3.org/2001/XMLSchema-instance}nil') in ('true','1')
            try:value=None if nil else decimal((e.text or '').strip())
            except ValueError:issues.append(dict(kind='number_unresolved',metric=metric));continue
            fact=dict(metric=metric,tag=e.tag,context=name+'#'+e.attrib['contextRef'],value=value,
                      unit='JPY/shares' if metric=='dividend_per_share' else expected,currency=None if metric=='shares' else 'JPY',
                      kind='実績',accounting=accounting or ('IFRS' if 'ifrs' in namespace.lower() or 'jpigp' in namespace else 'JGAAP'),
                      one_off='',page=name+'#'+tag+'['+e.attrib['contextRef']+']',status='missing' if nil else 'extracted',
                      precision_decimals=e.attrib.get('decimals'),source='EDINET API v2; extracted by EarningsResearch',**ctx)
            facts.append(fact)
    unique={}
    for f in facts:
        key=(f['metric'],f['tag'],f['context'],f['unit'],f['period_start'],f['period_end'],f['scope'])
        if key in unique and unique[key]['value']!=f['value']:raise EDINETError('edinet_conflicting_fact')
        unique[key]=f
    return list(unique.values()),issues


class Intake:
    def __init__(self,repo,client,targets,*,clock=None):
        self.repo=repo;self.client=client;self.targets=[repo.universe.resolve(x)['company_id'] for x in targets]
        self.clock=clock or datetime.now(timezone.utc);self.day=self.clock.astimezone(ZoneInfo('Asia/Tokyo')).date().isoformat()
        self.selection=digest([repo.universe.hash,self.targets]);self.scanned=False;self.scan_failures=[]
        repo.policy('edinet-v2',dict(enabled=True,key_required=True,source_url=BASE,terms_url='https://disclosure2dl.edinet-fsa.go.jp/guide/static/disclosure/WZEK0030.html',checked_at=now(),use='private research; EDINET API v2; machine extraction attributed to EarningsResearch'))
    def listing(self,day,bootstrap=False):
        date.fromisoformat(day)
        if day>self.day:raise EDINETError('edinet_future_date')
        path=self.repo.root/'edinet/lists'/(day+'.json')
        saved=json.loads(path.read_text()) if path.exists() else None
        fresh=bool(saved and saved.get('selection')==self.selection and (bootstrap or (datetime.now(timezone.utc)-datetime.fromisoformat(saved['retrieved_at'])).total_seconds()<60))
        if fresh:data=saved
        else:
            r=self.client.get('documents.json?date='+day+'&type=2');payload=json.loads(r['body'])
            if not isinstance(payload.get('results'),list):raise EDINETError('edinet_list_invalid')
            selected=[]
            for item in payload['results']:
                company=select_company(self.repo.universe,self.targets,item)
                if company and item.get('docTypeCode') in TYPES:selected.append(dict(company_id=company['company_id'],item=item))
            data=dict(day=day,selection=self.selection,retrieved_at=r['retrieved_at'],source_url=r['url'],source_body_sha256=r['sha256'],total_records=len(payload['results']),selected=selected,scope='target-filtered; global response body is not retained')
            write_private(path,data)
        with self.repo.db:
            for entry in data['selected']:
                item=entry['item'];cid=entry['company_id'];self.repo.universe.resolve(cid)
                if not re.fullmatch(r'[A-Z0-9]{8}',item.get('docID','')):raise EDINETError('edinet_doc_id_invalid')
                accepted=datetime.fromisoformat(item['submitDateTime']).replace(tzinfo=ZoneInfo('Asia/Tokyo')).astimezone(timezone.utc).isoformat()
                if accepted>self.clock.isoformat():continue
                ident='EDINET:'+item['docID'];old=self.repo.db.execute('SELECT payload,version FROM daily_announcements WHERE company_id=? AND document_id=?',(cid,ident)).fetchone()
                version=digest(item);meta=json.loads(old[0]) if old else dict(source='EDINET',observed_day=self.day,is_new=not bootstrap,baseline=bootstrap,raw_status='pending',wanted=not bootstrap)
                if old and old['version']!=version:meta.update(raw_status='pending',wanted=True)
                meta.update(listing=item,listing_version=version,listing_date=day,listing_source_url=data['source_url'],listing_body_sha256=data['source_body_sha256'],listing_acquired_at=data['retrieved_at'])
                if item.get('withdrawalStatus','0')!='0' or item.get('disclosureStatus','0')!='0':meta.update(raw_status='restricted',wanted=False)
                self.repo.db.execute('INSERT INTO daily_announcements VALUES (?,?,?,?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET version=excluded.version,payload=excluded.payload',
                    (digest([cid,ident]),cid,ident,accepted,data['retrieved_at'],BASE+'documents/'+item['docID'],version,json.dumps(meta,ensure_ascii=False)))
        return len(data['selected'])
    def scan(self,start=None,end=None,bootstrap=False):
        if self.scanned:return
        start=date.fromisoformat(start or (date.fromisoformat(self.day)-timedelta(days=7)).isoformat());end=date.fromisoformat(end or self.day)
        if start>end or (end-start).days>730:raise EDINETError('edinet_scan_range_rejected')
        for i in range((end-start).days+1):
            day=(start+timedelta(days=i)).isoformat()
            try:self.listing(day,bootstrap)
            except Exception as exc:self.scan_failures.append(dict(day=day,error=str(exc) if isinstance(exc,EDINETError) else type(exc).__name__))
            if bootstrap and (i+1)%30==0:print(json.dumps(dict(scanned_days=i+1,list_failures=len(self.scan_failures))),flush=True)
        self.scanned=True
    def records(self,c):
        return [dict(r)|dict(meta=json.loads(r['payload'])) for r in self.repo.db.execute("SELECT * FROM daily_announcements WHERE company_id=? AND document_id LIKE 'EDINET:%'",(c['company_id'],))]
    def choose(self,c):
        records=self.records(c);selected=[]
        for family in ('annual','semiannual'):
            matches=[r for r in records if TYPES.get(r['meta']['listing'].get('docTypeCode'))==family and r['meta']['raw_status']!='restricted']
            if matches:selected.append(max(matches,key=lambda r:(r['meta']['listing'].get('periodEnd') or '',r['accepted_at'])))
        for r in selected:
            r['meta']['wanted']=True
            with self.repo.db:self.repo.db.execute('UPDATE daily_announcements SET payload=? WHERE id=?',(json.dumps(r['meta'],ensure_ascii=False),r['id']))
        return [r for r in self.records(c) if r['meta'].get('wanted') and r['meta']['raw_status']!='restricted']
    def resource(self,item,kind):
        path=self.repo.root/'edinet/documents'/(item['docID']+'-'+digest(item)[:16]+'-'+str(kind)+'.json')
        if path.exists():
            receipt=json.loads(path.read_text())
            value=json.loads((self.repo.root/receipt['raw_path']).read_text()) if 'raw_path' in receipt else receipt
            value['body']=base64.b64decode(value.pop('body_base64'))
            if digest(value['body'])!=value['sha256']:raise EDINETError('edinet_cached_original_corrupt')
            if 'raw_path' not in receipt:write_private(path,dict(raw_path=self.client.save(value)))
            return value
        r=self.client.get('documents/'+item['docID']+'?type='+str(kind))
        if kind==1 and not r['body'].startswith(b'PK'):raise EDINETError('edinet_xbrl_download_not_zip')
        if kind==2 and not r['body'].startswith(b'%PDF'):raise EDINETError('edinet_pdf_invalid')
        write_private(path,dict(raw_path=self.client.save(r)))
        return r
    def document(self,c,row):
        item=row['meta']['listing'];resources=[];facts=[];issues=[]
        if item.get('xbrlFlag')=='1':
            zip_response=self.resource(item,1);path=self.client.save(zip_response);resources.append(dict(kind='xbrl_zip',raw_path=path,source_url=zip_response['url'],version=zip_response['sha256'],retrieved_at=zip_response['retrieved_at']))
            facts,issues=parse_xbrl(zip_response['body'],item)
            for f in facts:f['raw_archive_path']=path
        if item.get('pdfFlag')=='1':
            r=self.resource(item,2);resources.append(dict(kind='pdf',raw_path=self.client.save(r),source_url=r['url'],version=r['sha256'],retrieved_at=r['retrieved_at']))
        if not resources:raise EDINETError('edinet_no_original_available')
        version=digest([PARSER_VERSION,row['version'],[r['version'] for r in resources]])
        retrieved=max([row['meta']['listing_acquired_at']]+[r['retrieved_at'] for r in resources]);available=now()
        # The list's periodEnd can be the FISCAL YEAR end even on a half-year
        # report. Index the actual reported duration, never a future fiscal end.
        ends=[f['period_end'] for f in facts if f['metric'] in ('sales','operating_income','net_income','cfo','cfi') and f['period_start']]
        period=max(ends) if ends else item.get('periodEnd');fid=None
        if period and period>item['submitDateTime'][:10]:period=None
        if period:
            filing=dict(source='edinet-v2',document_id=c['company_id']+':'+row['document_id'],version=version,source_url=BASE+'documents/'+item['docID']+'?type=1',announced_at=row['accepted_at'],retrieved_at=retrieved,available_at=available,period_end=period,historical_reconstruction=bool(row['meta'].get('baseline')),parent_document_id=item.get('parentDocID'),document_type=item.get('docTypeCode'),raw_resources=resources,parser_version=PARSER_VERSION)
            fid=digest(['edinet-v2',filing['document_id'],version])
            if not self.repo.db.execute('SELECT 1 FROM filings WHERE id=?',(fid,)).fetchone():
                self.repo.ingest(c['company_id'],filing,facts,dict(listing=item,original_resources=resources,extraction_version='edinet-v1'))
        result=dict(status='succeeded' if facts and fid else 'pending',source_url=BASE+'documents/'+item['docID'],version=version,acquired_at=now(),filing_id=fid,fact_count=len(facts),metrics=sorted({f['metric'] for f in facts}),resources=resources,issues=issues,doc_type=TYPES[item['docTypeCode']],parser_version=PARSER_VERSION,reason=None if facts and fid else 'edinet_original_saved_numbers_pending')
        meta=row['meta'];meta.update(raw_status='succeeded',document=result)
        with self.repo.db:self.repo.db.execute('UPDATE daily_announcements SET payload=? WHERE id=?',(json.dumps(meta,ensure_ascii=False),row['id']))
        return result
    def company(self,c):
        if not self.client.key:return dict(status='pending',reason='edinet_key_unset',source_url=BASE)
        self.scan();rows=sorted(self.choose(c),key=lambda r:r['accepted_at'],reverse=True);documents=[];failures=[]
        for row in rows[:4]:
            if row['meta'].get('raw_status')=='succeeded' and row['meta'].get('document',{}).get('status')=='succeeded' and row['meta']['document'].get('parser_version')==PARSER_VERSION:documents.append(row['meta']['document']);continue
            try:documents.append(self.document(c,row))
            except Exception as exc:failures.append(dict(document_id=row['document_id'],error=str(exc) if isinstance(exc,EDINETError) else type(exc).__name__))
        missing_families=sorted({'annual','semiannual'}-{d['doc_type'] for d in documents})
        missing_metrics=sorted({'sales','operating_income','net_income','net_assets','assets','cfo','dividend_per_share','shares'}-{m for d in documents for m in d['metrics']})
        state='failed' if failures or self.scan_failures else 'succeeded' if documents and not missing_families and all(d['status']=='succeeded' for d in documents) and len(rows)<=4 else 'pending'
        return dict(status=state,reason=None if state=='succeeded' else 'edinet_documents_or_numbers_pending',acquired_at=now(),source_url=BASE+'documents.json',version=digest([r['version'] for r in rows]),documents=documents,missing_document_types=missing_families,missing_metrics=missing_metrics,failures=failures,list_failures=self.scan_failures,selected_documents=len(rows),catalog_documents=len(self.records(c)),new_filings=sum(r['meta'].get('observed_day')==self.day and r['meta'].get('is_new',False) for r in rows),note='EDINET annual/semiannual statutory reports; not an IR earnings-summary or guidance replacement')


def main():
    import fcntl
    from .daily import init_daily,record
    from .mirror import synchronize
    ap=argparse.ArgumentParser(description=__doc__);ap.add_argument('--root',default=str(Path.home()/'.jarvis_state/earnings_db'));ap.add_argument('--universe',required=True);ap.add_argument('--config',required=True);ap.add_argument('--secrets-file',default=str(Path.home()/'git-repos/.env.jarvis_private'));ap.add_argument('--from-day',required=True);ap.add_argument('--to-day',required=True);ap.add_argument('--out',required=True)
    args=ap.parse_args();root=Path(args.root).expanduser();summary=dict(at=now(),results=[],status='failed')
    with (root/'daily.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        repo=Repository(root,Universe.load(args.universe));init_daily(repo)
        try:
            config=json.loads(Path(args.config).expanduser().read_text());targets=[x for x in config['companies'] if repo.universe.resolve(x)['market']=='JP'];intake=Intake(repo,Client(root,read_key(args.secrets_file)),targets)
            with repo.db:
                repo.db.execute('INSERT OR IGNORE INTO daily_runs VALUES (?,?,NULL,?)',(intake.day,now(),json.dumps(dict(snapshot_phase='provisional',manual_component='edinet_bootstrap',universe_hash=repo.universe.hash))))
            intake.scan(args.from_day,args.to_day,True)
            for identity in targets:
                c=repo.universe.resolve(identity);result=intake.company(c);result.setdefault('version',digest(result));record(repo,intake.day,identity,'edinet',result);summary['results'].append(dict(company_id=identity,**result))
                if result['status']=='succeeded' and config.get('edinet',{}).get('ir_fallback'):
                    # Only restricted/missing IR is resolved. Statutory report scope
                    # is explicit; no claim that an earnings-summary was fetched.
                    existing=repo.db.execute("SELECT status FROM daily_observations WHERE day=? AND company_id=? AND kind='ir'",(intake.day,identity)).fetchone()
                    if existing and existing[0]!='succeeded':record(repo,intake.day,identity,'ir',result|dict(reason='EDINET statutory report alternative; official IR web page not acquired'))
            summary['mirror']=synchronize(repo.db,root,config.get('supabase_mirror',{}),args.secrets_file)
            summary['status']='succeeded' if all(r['status']=='succeeded' for r in summary['results']) else 'partial'
        except Exception as exc:summary['safe_error']=str(exc) if isinstance(exc,EDINETError) else type(exc).__name__
        finally:repo.close()
    write_private(args.out,summary);print(json.dumps(dict(status=summary['status'],companies=len(summary['results']),succeeded=sum(r['status']=='succeeded' for r in summary['results']))))


if __name__=='__main__':main()
