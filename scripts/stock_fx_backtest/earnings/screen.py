"""Whole-market EDINET screen (R1): its own database, time slot and daily limit.

This job never opens earnings.db, daily_sources or the 10:30 runtime. Originals
(XBRL ZIP) stay on this Mac; only extracted items and measures can be mirrored.
"""
import argparse
import fcntl
import json
import sqlite3
import ssl
import time
import urllib.request
from datetime import date,datetime,time as clock_time,timedelta,timezone
from decimal import Decimal
from pathlib import Path
from zoneinfo import ZoneInfo

from . import screen_metrics as sm
from .edinet import Client,EDINETError,NoRedirect,read_key
from .edinet_master import listed_master
from .model import Universe,digest,normalize,now,private_path,write_private
from .screen_schema import LOCAL,SHARED,specification

JST=ZoneInfo('Asia/Tokyo')
MASTER_URL='https://disclosure2dl.edinet-fsa.go.jp/searchdocument/codelist/Edinetcode.zip'
FAMILY={'120':'annual','130':'annual','160':'semiannual','170':'semiannual'}
CORRECTION=('130','170')
# The 10:30 daily capture owns EDINET during this window (JST).
QUIET=(clock_time(10,10),clock_time(11,15))
DEFAULTS=dict(max_documents=1000,max_minutes=100,lookback_days=400,publish_coverage_pct=90,
              weights=dict(roe=1,equity_ratio=1,cfo_streak=1,dividend_streak=1),price_source=None,mirror=dict(enabled=False))
FINANCIAL=('銀行業','保険業','証券、商品先物取引業','その他金融業')
STOP=('edinet_http_429','edinet_http_403','edinet_http_401','edinet_http_503','edinet_api_429','edinet_api_403','edinet_api_401')


def today(clock=None):
    return (clock or datetime.now(timezone.utc)).astimezone(JST).date()


def quiet(clock=None):
    return QUIET[0]<=(clock or datetime.now(timezone.utc)).astimezone(JST).time()<QUIET[1]


class Screen:
    def __init__(self,root,universe):
        self.root=private_path(root)/'screen';self.root.mkdir(parents=True,exist_ok=True,mode=0o700)
        self.universe=universe
        self.db=sqlite3.connect(self.root/'screen.db');self.db.row_factory=sqlite3.Row
        self.db.executescript(LOCAL+SHARED)
        for name,spec in specification().items():
            info=self.db.execute(f'PRAGMA table_info("{name}")').fetchall()
            if [c[1] for c in info]!=spec['columns'] or [c[1] for c in sorted(info,key=lambda c:c[5]) if c[5]]!=spec['pk']:
                self.db.close();raise EDINETError('screen_schema_mismatch')
        (self.root/'screen.db').chmod(0o600)

    def close(self):self.db.close()

    # --- company list -----------------------------------------------------
    def load_master(self,master):
        """Excluded companies are never written, so nothing later can revive them."""
        check_exclusions(master,self.universe)
        version=digest([master['version_note'],[(c['edinet_code'],c['symbol']) for c in master['companies']]])[:16]
        with self.db:
            self.db.execute('UPDATE screen_companies SET listed=?',('0',))
            for c in master['companies']:
                self.db.execute('INSERT OR REPLACE INTO screen_companies VALUES (?,?,?,?,?,?,?,?)',(c['edinet_code'],c['symbol'],c['name'],c['industry'] or '',c['role'],'1' if c['candidate_allowed'] else '0','1',version))
            # An exclusion added later must also remove what was already taken in.
            denied=denied_keys(self.universe)
            for r in self.db.execute('SELECT * FROM screen_companies').fetchall():
                if is_denied(r,denied):
                    self.db.execute("UPDATE screen_companies SET role='exclude',candidate_allowed='0',listed='0' WHERE edinet_code=?",(r['edinet_code'],))
                    self.db.execute('DELETE FROM screen_candidates WHERE edinet_code=?',(r['edinet_code'],))
        write_private(self.root/'master.json',dict(version=version,universe_hash=self.universe.hash,retrieved_at=now(),source_url=MASTER_URL,**{k:master[k] for k in ('version_note','source_listed_count','excluded_count','eligible_candidate_count')}))

    def companies(self):
        return {r['edinet_code']:dict(r) for r in self.db.execute("SELECT * FROM screen_companies WHERE listed='1'")}

    # --- document lists ---------------------------------------------------
    def scan(self,client,lookback,clock=None,stop=lambda:False):
        """A day is final once it was read after that day ended."""
        end=today(clock);wanted=self.companies();requests=0
        final={r[0] for r in self.db.execute("SELECT day FROM list_days WHERE final=1")}
        for i in range(lookback,-1,-1):
            day=(end-timedelta(days=i)).isoformat()
            if day in final:continue
            if stop():break
            response=client.get('documents.json?date='+day+'&type=2');requests+=1
            results=json.loads(response['body']).get('results')
            if not isinstance(results,list):raise EDINETError('edinet_list_invalid')
            with self.db:
                for item in results:
                    if item.get('edinetCode') not in wanted or item.get('docTypeCode') not in FAMILY:continue
                    withheld=item.get('withdrawalStatus','0')!='0' or item.get('disclosureStatus','0')!='0' or item.get('xbrlFlag')!='1'
                    self.db.execute('''INSERT INTO documents(doc_id,edinet_code,family,doc_type,period_end,submitted_at,parent,status)
                      VALUES (?,?,?,?,?,?,?,?) ON CONFLICT(doc_id) DO UPDATE SET status=CASE WHEN excluded.status='withheld' THEN 'withheld' ELSE status END''',
                      (item['docID'],item['edinetCode'],FAMILY[item['docTypeCode']],item['docTypeCode'],item.get('periodEnd') or '',item.get('submitDateTime') or '',item.get('parentDocID'),'withheld' if withheld else 'listed'))
                self.db.execute('INSERT OR REPLACE INTO list_days VALUES (?,?,?,?,?)',(day,response['retrieved_at'],response['sha256'],len(results),int(day<end.isoformat())))
        return requests

    def selected(self,code,family):
        """Latest original report of a family and its own corrections, oldest first."""
        rows=[dict(r) for r in self.db.execute("SELECT * FROM documents WHERE edinet_code=? AND family=? AND status<>'withheld'",(code,family))]
        originals=[r for r in rows if r['doc_type'] not in CORRECTION]
        if not originals:return []
        base=max(originals,key=lambda r:(r['period_end'],r['submitted_at']))
        return [base]+sorted((r for r in rows if r['doc_type'] in CORRECTION and r['parent']==base['doc_id']),key=lambda r:r['submitted_at'])

    def queue(self):
        """Annual reports first: they alone carry the five-year measures."""
        companies=self.companies();result=[]
        for family in ('annual','semiannual'):
            for code in sorted(companies,key=lambda c:companies[c]['symbol']):
                result+=[r for r in self.selected(code,family) if r['status'] in ('listed','retry')]
        return result

    # --- originals --------------------------------------------------------
    def download(self,client,row):
        response=client.get('documents/'+row['doc_id']+'?type=1');body=response['body']
        if not body.startswith(b'PK'):raise EDINETError('edinet_xbrl_download_not_zip')
        path=self.root/'raw'/row['doc_id'][-2:]/(row['doc_id']+'.zip')
        path.parent.mkdir(parents=True,exist_ok=True,mode=0o700)
        temporary=path.with_suffix('.tmp');temporary.write_bytes(body);temporary.chmod(0o600);temporary.replace(path)
        with self.db:self.db.execute("UPDATE documents SET status='downloaded',error=NULL,retrieved_at=?,sha256=?,bytes=?,raw_path=? WHERE doc_id=?",
            (response['retrieved_at'],response['sha256'],len(body),str(path.relative_to(self.root)),row['doc_id']))

    def extract(self,doc_id):
        row=self.db.execute('SELECT * FROM documents WHERE doc_id=?',(doc_id,)).fetchone()
        body=(self.root/row['raw_path']).read_bytes()
        if digest(body)!=row['sha256']:raise EDINETError('edinet_cached_original_corrupt')
        rows,issues=sm.parse(body,row['edinet_code']);version=digest([sm.PARSER,row['sha256']])[:16]
        # A context ending after submission is a forecast or a filing error.
        rows=[r for r in rows if r['period_end']<=row['submitted_at'][:10]]
        records=[dict(doc_id=doc_id,version=version,**{k:r[k] for k in ('period_end','scope','period','standard')},**{k:row[k] for k in ('edinet_code','doc_type','submitted_at','retrieved_at')},
            tags=json.dumps(r['tags'],sort_keys=True,separators=(',',':')),nil=','.join(r['nil']),**{k:sm.plain(r['values'].get(k)) for k in sm.FIELDS}) for r in rows]
        with self.db:
            if content(records)!=content(self.latest_items(doc_id)):self.append('screen_items',records,now())
            self.db.execute("UPDATE documents SET status=?,error=NULL,parser=?,issues=? WHERE doc_id=?",('extracted' if rows else 'empty',sm.PARSER,json.dumps(issues),doc_id))

    def append(self,table,records,at):
        """Sent rows are never edited: a redo adds rows with a newer computed_at."""
        columns=specification()[table]['columns']
        for r in records:self.db.execute(f"INSERT INTO {table} VALUES ({','.join('?'*len(columns))})",[dict(r,computed_at=at)[c] for c in columns])

    def latest_items(self,doc_id):
        return [dict(r) for r in self.db.execute('SELECT * FROM screen_items WHERE doc_id=? AND computed_at=(SELECT max(computed_at) FROM screen_items WHERE doc_id=?)',(doc_id,doc_id))]

    def extract_pending(self):
        """Also re-reads stored originals after a parser change; no new download."""
        for (doc_id,) in self.db.execute("SELECT doc_id FROM documents WHERE raw_path IS NOT NULL AND status<>'withheld' AND (parser IS NULL OR parser<>?)",(sm.PARSER,)).fetchall():
            try:self.extract(doc_id)
            except Exception as exc:self.fail(doc_id,exc,'unreadable')

    def fail(self,doc_id,exc,status):
        code=str(exc) if isinstance(exc,EDINETError) else type(exc).__name__
        with self.db:self.db.execute('UPDATE documents SET status=?,error=?,attempts=attempts+1,parser=? WHERE doc_id=?',(status,code,sm.PARSER if status=='unreadable' else None,doc_id))

    def intake(self,client,config,clock=None,sleep=time.sleep):
        """At most max_documents per JST day, counted across restarts."""
        started=time.monotonic();result=dict(list_requests=0,downloaded=0,bytes=0,failed=0,stopped=None)
        def stop():
            if quiet():result['stopped']='daily_window';return True
            if time.monotonic()-started>config['max_minutes']*60:result['stopped']='time_limit';return True
            return False
        # Requests in a UTC timestamp column are compared as a JST calendar day.
        midnight=datetime.combine(today(clock),clock_time(0),JST).astimezone(timezone.utc).isoformat()
        try:
            result['list_requests']=self.scan(client,config['lookback_days'],clock,stop)
            used=self.db.execute('SELECT count(*) FROM documents WHERE retrieved_at>=?',(midnight,)).fetchone()[0]
            allowance=max(0,config['max_documents']-used);network=0
            for row in self.queue():
                if stop():break
                if result['downloaded']+result['failed']>=allowance:result['stopped']='daily_limit';break
                try:
                    self.download(client,row);network=0;result['downloaded']+=1
                    result['bytes']+=self.db.execute('SELECT bytes FROM documents WHERE doc_id=?',(row['doc_id'],)).fetchone()[0]
                except EDINETError as exc:
                    # Refusals are never worked around: stop and leave it to tomorrow.
                    if str(exc) in STOP:result['stopped']=str(exc);break
                    network=network+1 if str(exc)=='edinet_network_unavailable' else 0
                    self.fail(row['doc_id'],exc,'retry' if row['attempts']<2 else 'failed');result['failed']+=1
                    if network>=3:result['stopped']='edinet_network_unavailable';break
                    continue
                try:self.extract(row['doc_id'])
                except Exception as exc:self.fail(row['doc_id'],exc,'unreadable')
        except EDINETError as exc:result['stopped']=str(exc)
        result['seconds']=round(time.monotonic()-started);return result

    # --- measures ---------------------------------------------------------
    def rows(self,doc_id):
        result=[]
        for r in self.latest_items(doc_id):
            result.append(dict(period_end=r['period_end'],scope=r['scope'],period=r['period'],standard=r['standard'],tags=json.loads(r['tags']),
                nil=[x for x in r['nil'].split(',') if x],values={k:Decimal(r[k]) for k in sm.FIELDS if r[k] is not None}))
        return result

    def measure(self,clock=None):
        """Add a row only when a company's result changed, so history stays small."""
        at=(clock or datetime.now(timezone.utc)).isoformat();latest=self.latest_metrics()
        for code in self.companies():
            annual=[r for r in self.selected(code,'annual') if r['status']=='extracted']
            if not any(r['doc_type'] not in CORRECTION for r in annual):continue
            half=[r for r in self.selected(code,'semiannual') if r['status']=='extracted']
            merged=sm.overlay([self.rows(r['doc_id']) for r in annual]);m=sm.measures(merged)
            # A half-year report filed before the annual one says nothing new.
            later=sm.overlay([self.rows(r['doc_id']) for r in half if r['submitted_at']>annual[0]['submitted_at']])
            factor=sm.restatement(merged,later)
            sources=[r['doc_id'] for r in annual]+[r['doc_id'] for r in half];basis=digest([sm.METRICS_VERSION,sm.PARSER,sources])[:16]
            v={k:sm.plain(round(x,6)) for k,x in m['values'].items()}
            record=dict(edinet_code=code,basis=basis,period_end=m['period_end'],scope=m['scope'],submitted_at=annual[0]['submitted_at'],
                **{k:v.get(k) for k in ('roe','equity_ratio','cfo_streak','dividend_streak','eps','bps')},per_share_factor=sm.plain(round(factor,6)) if factor else None,
                complete='0' if m['missing'] else '1',missing=','.join(m['missing']),method=json.dumps(m['basis'],sort_keys=True,ensure_ascii=False),sources=json.dumps(sources))
            if code in latest and content([record])==content([latest[code]]):continue
            with self.db:self.append('screen_metrics',[record],at)

    def latest_metrics(self):
        return {r['edinet_code']:dict(r) for r in self.db.execute('SELECT * FROM screen_metrics ORDER BY computed_at')}

    # --- monthly table ----------------------------------------------------
    def coverage(self):
        companies=self.companies();allowed={c for c,r in companies.items() if r['candidate_allowed']=='1'}
        ingested={r[0] for r in self.db.execute("SELECT DISTINCT i.edinet_code FROM screen_items i WHERE i.doc_type IN ('120','130')")}&allowed
        metrics=self.latest_metrics();valued={c for c in allowed if c in metrics and metrics[c]['complete']=='1'}
        return dict(targets=len(allowed),ingested=len(ingested),valued=len(valued),ingestion_pct=round(100*len(ingested)/len(allowed),2) if allowed else None,valuation_pct=round(100*len(valued)/len(allowed),2) if allowed else None)

    def candidates(self,config,clock=None):
        """Rank without a price. A finished month is frozen and never rebuilt."""
        month=today(clock).isoformat()[:7];coverage=self.coverage()
        if self.db.execute("SELECT 1 FROM screen_candidates WHERE month=? AND status='final'",(month,)).fetchone():
            return dict(month=month,status='final',rebuilt=False)
        companies=self.companies();ranked=rank([dict(companies[c],**m) for c,m in self.latest_metrics().items() if c in companies],config['weights'],self.universe)
        status='final' if (coverage['ingestion_pct'] or 0)>=config['publish_coverage_pct'] else 'partial'
        with self.db:
            self.db.execute('DELETE FROM screen_candidates WHERE month=?',(month,))
            for r in ranked:self.db.execute('INSERT INTO screen_candidates VALUES (?,?,?,?,?,?,?,?,?,?)',(month,r['edinet_code'],str(r['rank']),r['symbol'],r['score'],r['basis'],status,'pending_price_source','pending_price_source',now()))
        return dict(month=month,status=status,rebuilt=True,companies=len(ranked))

    def exclusion_ok(self):
        """Re-read what was stored, instead of trusting the code that stored it."""
        denied=denied_keys(self.universe);companies={r['edinet_code']:dict(r) for r in self.db.execute('SELECT * FROM screen_companies')}
        if any(is_denied(c,denied) and c['candidate_allowed']!='0' for c in companies.values()):return False
        return all(companies.get(r['edinet_code'],{}).get('candidate_allowed')=='1' for r in self.db.execute('SELECT edinet_code FROM screen_candidates'))

    def finish(self,config,intake,started):
        coverage=self.coverage();ok=self.exclusion_ok()
        with self.db:self.db.execute('INSERT INTO screen_runs VALUES (?,?,?,?,?,?,?,?,?)',(digest([started,now()])[:16],started,now(),str(coverage['targets']),str(coverage['ingested']),str(coverage['valued']),'1' if ok else '0',config['price_source'] or 'none',json.dumps(intake)))
        return dict(coverage,exclusion_ok=ok)


def content(records):
    return sorted(json.dumps({k:v for k,v in r.items() if k!='computed_at'},sort_keys=True) for r in records)


def denied_keys(universe):
    keys=set()
    for c in universe.companies.values():
        if c['role']=='exclude':keys|={normalize(x) for x in (c['symbol'],c['name'],*c.get('aliases',[]))}
    return keys


def company_name(value):
    return normalize(str(value).replace('株式会社',''))


def is_denied(company,denied):
    symbol=company['symbol'];return bool({normalize(symbol),normalize(symbol.split('.')[0]),company_name(company['name'])}&denied)


def check_exclusions(master,universe):
    """Every excluded Japanese listing must have been recognised in the master.

    A miss may mean a delisting or a successor under a new code. That is a human
    identity check, so the screen stops instead of quietly letting a successor in.
    """
    denied=denied_keys(universe);expected=sum(c['role']=='exclude' and c['market']=='JP' for c in universe.companies.values())
    if master['excluded_count']!=expected:raise EDINETError('screen_exclusion_not_matched')
    if any(is_denied(c,denied) for c in master['companies']):raise EDINETError('screen_exclusion_leak')
    for c in master['companies']:
        cid=universe.aliases.get(normalize(c['symbol']))
        if cid and universe.companies[cid]['role']!='observe' and c['candidate_allowed']:raise EDINETError('screen_benchmark_leak')


def percentile(values):
    """Share of the other companies at or below this value; ties share a rank."""
    ordered=sorted(values);n=len(ordered)
    from bisect import bisect_left,bisect_right
    return {v:Decimal(bisect_left(ordered,v)+bisect_right(ordered,v))/(2*n) for v in set(ordered)}


def rank(rows,weights,universe):
    """Quality order only. It does not say that any company is cheap today."""
    denied=denied_keys(universe);pool=[]
    for r in rows:
        if r['candidate_allowed']!='1' or r['complete']!='1' or is_denied(r,denied):continue
        if Decimal(r['eps'])<=0 or Decimal(r['bps'])<=0 or Decimal(r['equity_ratio'])<=0:continue
        pool.append(r)
    scores={r['edinet_code']:Decimal(0) for r in pool};total=sum(Decimal(str(w)) for w in weights.values())
    for item,weight in weights.items():
        # A bank's equity ratio is not comparable with a manufacturer's.
        groups=[[r for r in pool if r['industry'] in FINANCIAL],[r for r in pool if r['industry'] not in FINANCIAL]] if item=='equity_ratio' else [pool]
        for group in groups:
            table=percentile([Decimal(r[item]) for r in group]) if group else {}
            for r in group:scores[r['edinet_code']]+=table[Decimal(r[item])]*Decimal(str(weight))/total
    pool.sort(key=lambda r:(-scores[r['edinet_code']],-Decimal(r['roe']),r['symbol']))
    return [dict(r,rank=i,score=sm.plain(round(scores[r['edinet_code']],6))) for i,r in enumerate(pool,1)]


def fetch_master(universe):
    import certifi
    opener=urllib.request.build_opener(NoRedirect(),urllib.request.HTTPSHandler(context=ssl.create_default_context(cafile=certifi.where())))
    with opener.open(urllib.request.Request(MASTER_URL,headers={'User-Agent':'EarningsResearch/0.2 LocalPersonalResearch'}),timeout=40) as response:
        return listed_master(response.read(30_000_000),universe)


def settings(root):
    path=Path(root).expanduser()/'screen.private.json'
    config=json.loads(json.dumps(DEFAULTS))|(json.loads(path.read_text()) if path.exists() else {})
    if not 1<=config['max_documents']<=1500 or not 1<=config['max_minutes']<=240 or not 1<=config['lookback_days']<=730:raise ValueError('Screen limits out of range')
    return config


def report(summary,screen):
    remaining=len(screen.queue());i=summary['intake'];c=summary['coverage'];per_day=summary['max_documents']
    lines=['# 全社のふるい（R1） '+summary['day'],'',
      f"取り込めた会社 {c['ingested']}／{c['targets']}社（{c['ingestion_pct']}%）、物差しを出せた会社 {c['valued']}社（{c['valuation_pct']}%）",
      f"今回の取得 {i['downloaded']}書類・{i['bytes']/1e6:.0f}MB・失敗{i['failed']}・{i['seconds']}秒、止めた理由 {i['stopped'] or 'なし'}",
      f"残り {remaining}書類、1日{per_day}件の上限で約{-(-remaining//per_day)}日",
      f"候補の表 {summary['candidates']['month']} {'確定' if summary['candidates']['status']=='final' else '途中（取り込みが合格線に届くまで仮）'}",
      f"除外の試験 {'合格' if c['exclusion_ok'] else '不合格'}、PER・PBR・今割安は保留（日本株の株価の元が未決）",
      f"写し {summary['mirror']['status']} {summary['mirror'].get('rows_sent',0)}行",'']
    return '\n'.join(lines)


def main():
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument('action',choices=('run','measure','volume'),nargs='?',default='run')
    ap.add_argument('--root',default=str(Path.home()/'.jarvis_state/earnings_db'));ap.add_argument('--universe',required=True)
    ap.add_argument('--secrets-file',default=str(Path.home()/'git-repos/.env.jarvis_private'));ap.add_argument('--reports',default=str(Path.home()/'.jarvis_reports/earnings_db/screen'))
    args=ap.parse_args();root=Path(args.root).expanduser();config=settings(root);started=now();(root/'screen').mkdir(parents=True,exist_ok=True,mode=0o700)
    from .screen_mirror import synchronize,volume
    with (root/'screen/screen.lock').open('a') as lock:
        try:fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError:print('Screen already running');return 1
        screen=Screen(root,Universe.load(args.universe))
        try:
            if args.action=='volume':print(json.dumps(volume(screen.db),ensure_ascii=False,indent=1));return 0
            intake=dict(list_requests=0,downloaded=0,bytes=0,failed=0,seconds=0,stopped='measure_only')
            if args.action=='run':
                # Launched on wake inside the daily window: wait it out, do not compete.
                while quiet():time.sleep(60)
                saved=json.loads((screen.root/'master.json').read_text()) if (screen.root/'master.json').exists() else None
                if not saved or saved.get('universe_hash')!=screen.universe.hash or datetime.now(timezone.utc)-datetime.fromisoformat(saved['retrieved_at'])>timedelta(days=28):
                    try:screen.load_master(fetch_master(screen.universe))
                    except EDINETError:raise
                    except OSError:
                        if not saved or saved.get('universe_hash')!=screen.universe.hash:raise EDINETError('edinet_master_unavailable') from None
                key=read_key(args.secrets_file);intake=screen.intake(Client(root,key),config) if key else dict(intake,stopped='edinet_key_unset')
            screen.extract_pending();screen.measure();candidates=screen.candidates(config);coverage=screen.finish(config,intake,started)
            if not coverage['exclusion_ok']:raise EDINETError('screen_exclusion_leak')
            summary=dict(day=today().isoformat(),started_at=started,finished_at=now(),intake=intake,coverage=coverage,candidates=candidates,max_documents=config['max_documents'],
                         mirror=synchronize(screen.db,screen.root,config['mirror'],args.secrets_file))
            write_private(Path(args.reports)/(summary['day'].replace('-','')+'.md'),report(summary,screen));write_private(screen.root/'last-run.json',summary)
            print(report(summary,screen));return 0
        except EDINETError as exc:
            write_private(screen.root/'last-error.json',dict(at=now(),error=str(exc)));print('Screen stopped: '+str(exc));return 1
        finally:screen.close()


if __name__=='__main__':raise SystemExit(main())
