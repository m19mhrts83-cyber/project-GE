"""Opt-in REST mirror; SQLite remains canonical. No DDL or management API calls."""
import argparse
import base64
import fcntl
import json
import os
import re
import sqlite3
import urllib.parse
from pathlib import Path

from .model import digest,now,private_path,write_private
from .mirror_schema import specification

NAMES=('JARVIS_SUPABASE_URL','JARVIS_SUPABASE_SERVICE_ROLE_KEY','JARVIS_SUPABASE_PROJECT_REF')
KPI_SOURCE='value-pipeline'  # KPI settings live only in the cloud; never a mirrored row


class MirrorError(Exception):
    """Only constant, non-sensitive codes may be reported."""


def credentials(path):
    found={name:os.environ[name] for name in NAMES if os.environ.get(name)}
    path=Path(path).expanduser()
    if path.exists():
        for line in path.read_text().splitlines():
            match=re.match(r'^\s*(?:export\s+)?([A-Z_]+)\s*=\s*(.*?)\s*$',line)
            if not match or match[1] not in NAMES or match[1] in found:
                continue
            value=match[2]
            if value[:1] in ('"',"'") and value[-1:]==value[:1]: value=value[1:-1]
            else: value=value.split(' #',1)[0].strip()
            if value and not any(c in value for c in ('$','`','\n','\r')):found[match[1]]=value
    if set(found)!=set(NAMES):raise MirrorError('missing_mirror_credentials')
    return found


def target(values,config):
    ref=values[NAMES[2]]
    url=urllib.parse.urlsplit(values[NAMES[0]])
    if not config.get('approval_ref') or not config.get('expected_project_ref'):
        raise MirrorError('mirror_approval_not_recorded')
    if ref!=config['expected_project_ref'] or not re.fullmatch(r'[a-z0-9]+',ref):
        raise MirrorError('mirror_project_mismatch')
    if url.scheme!='https' or url.netloc!=ref+'.supabase.co' or url.path not in ('','/') or url.query or url.fragment:
        raise MirrorError('mirror_project_mismatch')
    key=values[NAMES[1]]
    if not key.startswith('sb_secret_'):
        try:
            payload=key.split('.')[1];claims=json.loads(base64.urlsafe_b64decode(payload+'='*(-len(payload)%4)))
            if claims.get('role')!='service_role' or claims.get('ref') not in (None,ref):raise ValueError()
        except Exception:raise MirrorError('service_role_key_required') from None
    return digest([ref,'earnings',1])


def sdk(url,key):
    from supabase import create_client,ClientOptions
    return create_client(url,key,options=ClientOptions(schema='earnings',persist_session=False,
                          auto_refresh_token=False,postgrest_client_timeout=30))


def atomic_private(path,value):
    temporary=path.with_suffix('.tmp')
    write_private(temporary,value)
    temporary.replace(path)


def snapshot(db):
    copy=sqlite3.connect(':memory:')
    copy.row_factory=sqlite3.Row
    db.backup(copy)
    return copy


def batches(db,batch_size=100):
    from datetime import datetime,timezone
    from zoneinfo import ZoneInfo
    if not 1<=batch_size<=500:raise MirrorError('invalid_batch_size')
    specs=specification()
    names={r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")}
    if names!=set(specs):raise MirrorError('sqlite_schema_mismatch')
    # Initial/pre-scheduled snapshots are already retained in immutable attempts.
    # Do not freeze a provisional successful observation remotely before the
    # final scheduled capture; its observation row is exported after finalizing.
    phases={r['day']:json.loads(r['metadata']).get('snapshot_phase','provisional') for r in db.execute('SELECT day,metadata FROM daily_runs')}
    today=datetime.now(timezone.utc).astimezone(ZoneInfo('Asia/Tokyo')).date().isoformat()
    for name,spec in specs.items():
        info=db.execute(f'PRAGMA table_info("{name}")').fetchall()
        if [r[1] for r in info]!=spec['columns']:raise MirrorError('sqlite_schema_mismatch')
        cursor=db.execute(f'SELECT * FROM "{name}" ORDER BY '+','.join('"'+k+'"' for k in spec['pk']))
        while True:
            rows=[dict(r) for r in cursor.fetchmany(batch_size)]
            if not rows:break
            if name=='daily_observations':rows=[r for r in rows if r['day']!=today or phases.get(r['day'])=='final']
            if rows:yield name,spec['pk'],rows


def key_of(row,pk):
    if any(row[k] is None for k in pk):raise MirrorError('null_mirror_primary_key')
    return digest([row[k] for k in pk])


def dry_run(db):
    copy=snapshot(db)
    result=dict(checked_at=now(),status='dry_run',tables={},rows=0,encoded_bytes=0)
    try:
        for name,pk,rows in batches(copy):
            result['tables'][name]=result['tables'].get(name,0)+len(rows)
            result['rows']+=len(rows)
            result['encoded_bytes']+=len(json.dumps(rows,ensure_ascii=False).encode())
        return result
    finally:copy.close()


def synchronize(db,root,config,secrets_file,*,client_factory=sdk,full=False):
    root=private_path(root)
    if not config.get('enabled'):
        return dict(status='disabled',reason='preapplication_approval_pending',rows_sent=0)
    result=dict(at=now(),status='failed',rows_sent=0,tables={},error=None)
    copy=None
    try:
        values=credentials(secrets_file)
        identity=target(values,config)
        state_path=root/'mirror'/('checkpoint-'+identity+'.json')
        state=json.loads(state_path.read_text()) if state_path.exists() and not full else dict(target=identity,tables={})
        if state.get('target')!=identity:raise MirrorError('mirror_checkpoint_target_mismatch')
        client=client_factory(values[NAMES[0]],values[NAMES[1]]).schema('earnings')
        copy=snapshot(db)
        specs=specification()
        for name,pk,rows in batches(copy):
            known=state['tables'].setdefault(name,{})
            changed=[r for r in rows if known.get(key_of(r,pk))!=digest(r)]
            if not changed:continue
            try:
                response=client.table(name).upsert(changed,on_conflict=','.join(pk),returning='representation').execute()
            except Exception:raise MirrorError('mirror_rest_write_failed') from None
            actual={key_of(r,pk):digest({k:r.get(k) for k in specs[name]['columns']}) for r in response.data}
            expected={key_of(r,pk):digest(r) for r in changed}
            if actual!=expected:raise MirrorError('mirror_evidence_conflict')
            known.update(expected)
            atomic_private(state_path,state) # acknowledged batches only; retry is idempotent
            result['rows_sent']+=len(changed)
            result['tables'][name]=result['tables'].get(name,0)+len(changed)
        result.update(status='succeeded',error=None)
    except Exception as exc:
        result['error']=str(exc) if isinstance(exc,MirrorError) else 'mirror_local_or_client_failed'
    finally:
        if copy:copy.close()
    write_private(root/'mirror/last-result.json',result)
    return result


def compare_counts(db,client):
    """Exact remote counts against the rows this mirror is meant to have sent."""
    local={name:0 for name in specification()}
    copy=snapshot(db)
    try:
        for name,_,rows in batches(copy):local[name]+=len(rows)
    finally:copy.close()
    different={}
    for name,count in local.items():
        query=client.table(name).select('*',count='exact',head=True)
        if name=='source_policies':query=query.neq('source',KPI_SOURCE)
        remote=query.execute().count
        if remote is None:raise MirrorError('mirror_count_unavailable')
        if remote!=count:different[name]=dict(local=count,remote=remote)
    return dict(tables=len(local),rows=sum(local.values()),different=different)


def record_measurement(client,value,observed_at):
    """Set only measurements.mirror_equal; an owner's concurrent edit is never overwritten."""
    for _ in range(3):
        rows=client.table('source_policies').select('metadata').eq('source',KPI_SOURCE).execute().data
        if not rows:raise MirrorError('kpi_settings_missing')
        before=rows[0]['metadata'];metadata=json.loads(before)
        metadata['measurements']={**(metadata.get('measurements') or {}),'mirror_equal':dict(value=value,observed_at=observed_at)}
        if client.table('source_policies').update(dict(metadata=json.dumps(metadata,ensure_ascii=False))).eq('source',KPI_SOURCE).eq('metadata',before).execute().data:return
    raise MirrorError('kpi_settings_busy')


def reconcile(db,config,secrets_file,*,synced=True,record=True,client_factory=sdk):
    """Measure the copy. A failed count records nothing, so the KPI goes stale, not green.

    synced=False (the last send failed) is never equal, even when counts agree:
    an updated row may still be missing remotely.
    """
    if not config.get('enabled'):return dict(status='disabled')
    result=dict(at=now(),status='failed',equal=None,recorded=False,error=None)
    try:
        values=credentials(secrets_file);target(values,config)
        client=client_factory(values[NAMES[0]],values[NAMES[1]]).schema('earnings')
        result.update(compare_counts(db,client))
        result['equal']=bool(synced and not result['different'])
        if record:
            record_measurement(client,int(result['equal']),result['at'])
            result['recorded']=True
        result['status']='succeeded'
    except Exception as exc:
        result['error']=str(exc) if isinstance(exc,MirrorError) else 'mirror_reconcile_failed'
    return result


def after_daily(repo,config,secrets_file,summary,report_root):
    """Local capture is committed before this hook; any mirror error is isolated."""
    try:
        result=synchronize(repo.db,repo.root,config.get('supabase_mirror',{}),secrets_file)
    except Exception:
        result=dict(status='failed',error='mirror_local_or_client_failed',rows_sent=0)
    check=reconcile(repo.db,config.get('supabase_mirror',{}),secrets_file,synced=result['status']=='succeeded')
    result['reconcile']=check
    summary['supabase_mirror']=result
    path=Path(report_root)/(summary['day'].replace('-','')+'.md')
    line='\nSupabase: '+result['status']+' / '+str(result.get('rows_sent',0))+'行'
    if result.get('error'):line+=' / '+result['error']
    if result.get('reason'):line+=' / '+result['reason']
    if check['status']!='disabled':
        line+='\n写しの照合: '+({True:'一致',False:'不一致',None:'測れず'}[check['equal']])
        if check.get('different'):line+=' / '+'、'.join(check['different'])
        if check.get('error'):line+=' / '+check['error']
    write_private(path,path.read_text()+line+'\n')
    write_private(repo.root/'daily'/(summary['day']+'.json'),summary)
    return result


def review(client,start,end):
    from datetime import date
    date.fromisoformat(start);date.fromisoformat(end)
    if start>end:raise MirrorError('invalid_review_range')
    output=[]
    for offset in range(0,100000,500):
        rows=client.schema('earnings').table('snapshot_outcomes').select('*').gte('day',start).lte('day',end).order('day').order('company_id').order('horizon_calendar_days').range(offset,offset+499).execute().data
        output.extend(rows)
        if len(rows)<500:return output
    raise MirrorError('review_limit_exceeded')


def main():
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument('action',choices=('dry-run','sync','reconcile','review'))
    ap.add_argument('--root',default=str(Path.home()/'.jarvis_state/earnings_db'))
    ap.add_argument('--config')
    ap.add_argument('--secrets-file',default=str(Path.home()/'git-repos/.env.jarvis_private'))
    ap.add_argument('--apply',action='store_true')
    ap.add_argument('--full',action='store_true')
    ap.add_argument('--from-day');ap.add_argument('--to-day');ap.add_argument('--out',required=True)
    args=ap.parse_args();root=private_path(args.root)
    with (root/'daily.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        db=sqlite3.connect(f'file:{root / "earnings.db"}?mode=ro',uri=True)
        try:
            if args.action=='dry-run':result=dry_run(db)
            else:
                config=json.loads(Path(args.config).expanduser().read_text())['supabase_mirror']
                if args.action=='sync':
                    if not args.apply:raise MirrorError('explicit_apply_required')
                    result=synchronize(db,root,config,args.secrets_file,full=args.full)
                elif args.action=='reconcile':
                    # Reads only unless --apply; then the KPI measurement is recorded.
                    # Rows not sent yet since the last sync show up as a difference.
                    result=reconcile(db,config,args.secrets_file,record=args.apply)
                else:
                    if not config.get('enabled'):raise MirrorError('mirror_disabled')
                    values=credentials(args.secrets_file);target(values,config)
                    result=review(sdk(values[NAMES[0]],values[NAMES[1]]),args.from_day,args.to_day)
            write_private(args.out,result)
            print('Mirror report saved')
            return 1 if isinstance(result,dict) and result.get('status')=='failed' else 0
        except Exception as exc:
            write_private(args.out,dict(status='failed',error=str(exc) if isinstance(exc,MirrorError) else 'mirror_local_or_client_failed'))
            print('Mirror operation failed; safe private diagnostic saved')
            return 1
        finally:db.close()


if __name__=='__main__':
    raise SystemExit(main())
