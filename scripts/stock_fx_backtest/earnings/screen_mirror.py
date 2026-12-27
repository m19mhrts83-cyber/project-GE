"""Send the screen's extracted rows to the approved earnings schema. No originals."""
import json

from .mirror import MirrorError,NAMES,atomic_private,credentials,key_of,sdk,target
from .model import digest,now,write_private
from .screen_schema import specification


def batches(db,size=250):
    """A month is sent only once it is final, so nothing sent needs replacing."""
    for name,spec in specification().items():
        where=" WHERE status='final'" if name in ('screen_candidates','screen_lists','screen_valuations') else ''
        cursor=db.execute(f'SELECT * FROM {name}{where} ORDER BY '+','.join(spec['pk']))
        while rows:=[dict(r) for r in cursor.fetchmany(size)]:yield name,spec,rows


def volume(db):
    """Rows and payload per table, to be reported before anything is copied."""
    result={}
    for name,_,rows in batches(db):
        t=result.setdefault(name,dict(rows=0,value_bytes=0));t['rows']+=len(rows)
        t['value_bytes']+=sum(len(str(v).encode()) for r in rows for v in r.values() if v is not None)
    return result


def synchronize(db,root,config,secrets_file,*,client_factory=sdk):
    if not config.get('enabled'):return dict(status='disabled',reason='tables_not_applied_yet',rows_sent=0)
    result=dict(at=now(),status='failed',rows_sent=0,error=None)
    try:
        values=credentials(secrets_file);identity=target(values,config);path=root/'mirror'/('checkpoint-'+identity+'.json')
        state=json.loads(path.read_text()) if path.exists() else {}
        client=client_factory(values[NAMES[0]],values[NAMES[1]]).schema('earnings')
        for name,spec,rows in batches(db):
            known=state.setdefault(name,{});expected={key_of(r,spec['pk']):digest(r) for r in rows}
            changed=[r for r in rows if known.get(key_of(r,spec['pk']))!=digest(r)]
            if not changed:continue
            try:response=client.table(name).upsert(changed,on_conflict=','.join(spec['pk']),returning='representation').execute()
            except Exception:raise MirrorError('mirror_rest_write_failed') from None
            sent={key_of(r,spec['pk']) for r in changed}
            if {key_of(r,spec['pk']):digest({k:r.get(k) for k in spec['columns']}) for r in response.data}!={k:v for k,v in expected.items() if k in sent}:raise MirrorError('mirror_evidence_conflict')
            known.update({k:v for k,v in expected.items() if k in sent});atomic_private(path,state);result['rows_sent']+=len(changed)
        result['status']='succeeded'
    except Exception as exc:result['error']=str(exc) if isinstance(exc,MirrorError) else 'mirror_local_or_client_failed'
    write_private(root/'mirror/last-result.json',result);return result
