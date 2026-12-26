"""Generate reviewable PostgreSQL DDL from the application SQLite definitions."""
import sqlite3
from pathlib import Path
from .store import SCHEMA as BASE
from .daily import SCHEMA as DAILY

MUTABLE={'companies','source_policies','daily_runs','daily_observations','daily_announcements','intake_runs'}


def specification():
    db=sqlite3.connect(':memory:')
    db.executescript(BASE+DAILY)
    result={}
    for (name,) in db.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY rowid"):
        columns=db.execute(f'PRAGMA table_info("{name}")').fetchall()
        result[name]=dict(columns=[c[1] for c in columns],notnull=[c[1] for c in columns if c[3] or c[5]],
                          pk=[c[1] for c in sorted(columns,key=lambda c:c[5]) if c[5]],
                          foreign_keys=[(r[3],r[2],r[4] or next(c[1] for c in db.execute(f'PRAGMA table_info("{r[2]}")') if c[5]==1)) for r in db.execute(f'PRAGMA foreign_key_list("{name}")')])
    db.close()
    return result


def ddl():
    spec=specification()
    lines=['-- Review before production application. New schema only; reapplication fails closed.',
           'BEGIN;','CREATE SCHEMA earnings AUTHORIZATION postgres;',
           'REVOKE ALL ON SCHEMA earnings FROM PUBLIC, anon, authenticated;',
           'GRANT USAGE ON SCHEMA earnings TO service_role;',
           'ALTER DEFAULT PRIVILEGES FOR ROLE postgres IN SCHEMA earnings REVOKE ALL ON TABLES FROM PUBLIC, anon, authenticated;',
           'ALTER DEFAULT PRIVILEGES FOR ROLE postgres IN SCHEMA earnings REVOKE EXECUTE ON FUNCTIONS FROM PUBLIC, anon, authenticated;']
    for name,s in spec.items():
        columns=['  "'+c+'" text'+(' NOT NULL' if c in s['notnull'] else '') for c in s['columns']]
        columns+=['  PRIMARY KEY ('+','.join('"'+c+'"' for c in s['pk'])+')']
        for col,parent,target in s['foreign_keys']:
            columns+= [f'  FOREIGN KEY ("{col}") REFERENCES earnings."{parent}"("{target}")']
        if name=='filings':columns+=['  UNIQUE(source,document_id,version)']
        lines+=['CREATE TABLE earnings."'+name+'" (\n'+',\n'.join(columns)+'\n);',
                f'ALTER TABLE earnings."{name}" ENABLE ROW LEVEL SECURITY;',
                f'ALTER TABLE earnings."{name}" FORCE ROW LEVEL SECURITY;']
    lines += ["""
-- No success replacement or deletion through the mirror. Repeated identical rows
-- are accepted. A stale/changed success is returned unchanged; the client verifies
-- the returned representation before checkpointing and reports a conflict.
CREATE FUNCTION earnings.preserve_evidence() RETURNS trigger
LANGUAGE plpgsql SECURITY INVOKER SET search_path = pg_catalog, earnings AS $$
BEGIN
  IF TG_OP = 'DELETE' THEN RAISE EXCEPTION 'mirror_delete_forbidden' USING ERRCODE='23514'; END IF;
  IF NEW IS NOT DISTINCT FROM OLD THEN RETURN NEW; END IF;
  IF TG_TABLE_NAME = 'daily_observations' THEN
    IF OLD.status = 'succeeded' THEN RETURN OLD; END IF;
  END IF;
  IF TG_TABLE_NAME NOT IN ('companies','source_policies','daily_runs','daily_observations','daily_announcements','intake_runs') THEN
    RAISE EXCEPTION 'immutable_mirror_row' USING ERRCODE='23514';
  END IF;
  RETURN NEW;
END $$;
"""]
    for name in spec:
        lines += [f'CREATE TRIGGER preserve_evidence BEFORE UPDATE OR DELETE ON earnings."{name}" FOR EACH ROW EXECUTE FUNCTION earnings.preserve_evidence();']
    lines += ['CREATE INDEX daily_price_history ON earnings.daily_attempts(company_id,kind,day,acquired_at);',
              'CREATE INDEX history_session ON earnings.market_history(company_id,session_date,acquired_at);',
              'CREATE INDEX financial_asof ON earnings.financials(metric,period_end,available_at);',
              (Path(__file__).parent/'sql/review_views.sql').read_text(),
              'REVOKE ALL ON ALL TABLES IN SCHEMA earnings FROM PUBLIC, anon, authenticated;',
              'REVOKE ALL ON ALL FUNCTIONS IN SCHEMA earnings FROM PUBLIC, anon, authenticated;',
              'REVOKE ALL ON ALL TABLES IN SCHEMA earnings FROM service_role;',
              'REVOKE ALL ON ALL FUNCTIONS IN SCHEMA earnings FROM service_role;',
              'GRANT SELECT ON ALL TABLES IN SCHEMA earnings TO service_role;',
              *[f'GRANT INSERT, UPDATE ON earnings."{name}" TO service_role;' for name in spec],
              'GRANT EXECUTE ON ALL FUNCTIONS IN SCHEMA earnings TO service_role;',
              "NOTIFY pgrst, 'reload schema';",'COMMIT;']
    return '\n\n'.join(lines)+'\n'


if __name__=='__main__':
    print(ddl(),end='')
