"""Tables of the whole-market screen. LOCAL stays on the Mac, SHARED can be mirrored."""
import sqlite3

from .screen_metrics import ADDED,FIELDS

LOCAL='''
CREATE TABLE IF NOT EXISTS list_days(day TEXT PRIMARY KEY,retrieved_at TEXT,body_sha256 TEXT,records INTEGER,final INTEGER);
CREATE TABLE IF NOT EXISTS documents(doc_id TEXT PRIMARY KEY,edinet_code TEXT NOT NULL,family TEXT NOT NULL,doc_type TEXT NOT NULL,
 period_end TEXT NOT NULL,submitted_at TEXT NOT NULL,parent TEXT,status TEXT NOT NULL,error TEXT,attempts INTEGER NOT NULL DEFAULT 0,
 retrieved_at TEXT,sha256 TEXT,bytes INTEGER,raw_path TEXT,parser TEXT,issues TEXT);
CREATE INDEX IF NOT EXISTS documents_company ON documents(edinet_code,family);
CREATE INDEX IF NOT EXISTS documents_retrieved ON documents(retrieved_at);
'''
# Every column is text, as in the existing mirror, so read-back compares exactly.
SHARED=f'''
CREATE TABLE IF NOT EXISTS screen_companies(edinet_code TEXT PRIMARY KEY,symbol TEXT NOT NULL,name TEXT NOT NULL,industry TEXT NOT NULL,
 role TEXT NOT NULL,candidate_allowed TEXT NOT NULL,listed TEXT NOT NULL,master_version TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS screen_items(doc_id TEXT NOT NULL,version TEXT NOT NULL,period_end TEXT NOT NULL,scope TEXT NOT NULL,period TEXT NOT NULL,
 edinet_code TEXT NOT NULL,doc_type TEXT NOT NULL,submitted_at TEXT NOT NULL,retrieved_at TEXT NOT NULL,computed_at TEXT NOT NULL,standard TEXT NOT NULL,tags TEXT NOT NULL,nil TEXT NOT NULL,
 {",".join(f+" TEXT" for f in FIELDS if f not in ADDED)},PRIMARY KEY(doc_id,version,period_end,scope,period,computed_at));
CREATE TABLE IF NOT EXISTS screen_metrics(edinet_code TEXT NOT NULL,basis TEXT NOT NULL,period_end TEXT,scope TEXT,submitted_at TEXT NOT NULL,
 roe TEXT,equity_ratio TEXT,cfo_streak TEXT,dividend_streak TEXT,eps TEXT,bps TEXT,per_share_factor TEXT,complete TEXT NOT NULL,missing TEXT NOT NULL,
 method TEXT NOT NULL,sources TEXT NOT NULL,computed_at TEXT NOT NULL,PRIMARY KEY(edinet_code,basis,computed_at));
CREATE TABLE IF NOT EXISTS screen_candidates(month TEXT NOT NULL,edinet_code TEXT NOT NULL,rank TEXT NOT NULL,symbol TEXT NOT NULL,score TEXT NOT NULL,
 basis TEXT NOT NULL,status TEXT NOT NULL,per_pbr TEXT NOT NULL,cheap_now TEXT NOT NULL,created_at TEXT NOT NULL,PRIMARY KEY(month,edinet_code));
CREATE TABLE IF NOT EXISTS screen_runs(run_id TEXT PRIMARY KEY,started_at TEXT NOT NULL,finished_at TEXT NOT NULL,targets TEXT NOT NULL,ingested TEXT NOT NULL,
 valued TEXT NOT NULL,exclusion_ok TEXT NOT NULL,price_source TEXT NOT NULL,intake TEXT NOT NULL);
'''
# Second step (004). Columns are only ever appended, so rows sent earlier stay equal.
COLUMNS={'screen_items':ADDED}
# "values" keeps, per number, the publication time of the report it came from.
SHARED_004='''
CREATE TABLE IF NOT EXISTS screen_signals(edinet_code TEXT NOT NULL,basis TEXT NOT NULL,as_of TEXT NOT NULL,period_end TEXT NOT NULL,scope TEXT NOT NULL,standard TEXT NOT NULL,
 known_at TEXT NOT NULL,numbers TEXT NOT NULL,missing TEXT NOT NULL,improving TEXT NOT NULL,sources TEXT NOT NULL,computed_at TEXT NOT NULL,PRIMARY KEY(edinet_code,basis,computed_at));
CREATE TABLE IF NOT EXISTS screen_lists(month TEXT NOT NULL,list TEXT NOT NULL,edinet_code TEXT NOT NULL,symbol TEXT NOT NULL,rank TEXT,score TEXT,held TEXT NOT NULL,flags TEXT NOT NULL,
 peers TEXT NOT NULL,basis TEXT NOT NULL,as_of TEXT NOT NULL,known_at TEXT NOT NULL,weights TEXT NOT NULL,price_status TEXT NOT NULL,status TEXT NOT NULL,created_at TEXT NOT NULL,PRIMARY KEY(month,list,edinet_code));
'''
# Third step (005). Ratios only; the prices themselves stay on this Mac.
SHARED_005='''
CREATE TABLE IF NOT EXISTS screen_valuations(month TEXT NOT NULL,edinet_code TEXT NOT NULL,symbol TEXT NOT NULL,price_date TEXT NOT NULL,price_source TEXT NOT NULL,per TEXT,pbr TEXT,split_factor TEXT,
 held TEXT NOT NULL,report_known_at TEXT NOT NULL,period_end TEXT NOT NULL,basis TEXT NOT NULL,status TEXT NOT NULL,computed_at TEXT NOT NULL,PRIMARY KEY(month,edinet_code));
'''
# Fourth step (006). Two orders of the same companies, reference columns, paper results.
# No share price is in any of them: results are percentages.
SHARED_006='''
CREATE TABLE IF NOT EXISTS screen_ranks(month TEXT NOT NULL,list TEXT NOT NULL,edinet_code TEXT NOT NULL,symbol TEXT NOT NULL,pool TEXT NOT NULL,pool_reason TEXT NOT NULL,list_rank TEXT,score TEXT,per TEXT,pbr TEXT,
 cheap_per TEXT,cheap_pbr TEXT,cheap TEXT,mixed TEXT,rank_without TEXT,rank_with TEXT,mark TEXT NOT NULL,price_date TEXT NOT NULL,late_report TEXT NOT NULL,flags TEXT NOT NULL,weights TEXT NOT NULL,trial TEXT NOT NULL,
 traded TEXT NOT NULL,saved_day TEXT NOT NULL,created_at TEXT NOT NULL,PRIMARY KEY(month,list,edinet_code));
CREATE TABLE IF NOT EXISTS screen_credit(month TEXT NOT NULL,edinet_code TEXT NOT NULL,symbol TEXT NOT NULL,doc_id TEXT NOT NULL,period_end TEXT NOT NULL,cash TEXT,due_1y TEXT,cash_to_due TEXT,
 long_term_until TEXT NOT NULL,bonds_until TEXT NOT NULL,unconfirmed TEXT NOT NULL,created_at TEXT NOT NULL,PRIMARY KEY(month,edinet_code));
CREATE TABLE IF NOT EXISTS screen_trials(month TEXT NOT NULL,list TEXT NOT NULL,variant TEXT NOT NULL,trial TEXT NOT NULL,saved_day TEXT NOT NULL,entry_day TEXT NOT NULL,exit_day TEXT NOT NULL,companies TEXT NOT NULL,
 filled TEXT NOT NULL,stopped TEXT NOT NULL,over_unit TEXT NOT NULL,shared TEXT,gross_pct TEXT,cost_pct TEXT,net_pct TEXT,max_drop_pct TEXT,topix_etf_pct TEXT,nikkei_etf_pct TEXT,computed_at TEXT NOT NULL,
 PRIMARY KEY(month,list,variant));
'''
# Only the company list changes in place; earnings.preserve_evidence() rejects any
# changed row elsewhere (an identical re-send passes), so the rest is append-only:
# - screen_items, screen_metrics: a redo with different content is a NEW row, told
#   apart by computed_at. Readers take the latest one.
# - screen_runs: written once, after the run has finished; finished_at is never
#   filled in later, so no update is needed.
# - screen_signals: like screen_metrics. screen_lists, screen_valuations: like screen_candidates below.
# - screen_ranks, screen_credit, screen_trials: written once per month, never rebuilt.
# - screen_candidates (no longer written, replaced by screen_lists): only a frozen 'final' month is sent and it is never rebuilt,
#   so its status does not change after sending; the block protects that promise.
MUTABLE=('screen_companies',)


def add_columns(db):
    """An existing table only gains columns, at its end."""
    for table,columns in COLUMNS.items():
        have=[c[1] for c in db.execute(f'PRAGMA table_info("{table}")')]
        for column in columns:
            if column not in have:db.execute(f'ALTER TABLE "{table}" ADD COLUMN "{column}" TEXT')


def migrate(db):
    db.executescript(LOCAL+SHARED+SHARED_004+SHARED_005+SHARED_006);add_columns(db)


def specification(step=None):
    """All mirrored tables, or only those a SQL step creates (3: 003, 4: 004, 5: 005, 6: 006)."""
    db=sqlite3.connect(':memory:');result={}
    db.executescript({3:SHARED,4:SHARED_004,5:SHARED_005,6:SHARED_006}.get(step,SHARED+SHARED_004+SHARED_005+SHARED_006))
    if step is None:add_columns(db)
    for (name,) in db.execute("SELECT name FROM sqlite_master WHERE type='table' ORDER BY rowid"):
        info=db.execute(f'PRAGMA table_info("{name}")').fetchall()
        result[name]=dict(columns=[c[1] for c in info],notnull=[c[1] for c in info if c[3] or c[5]],pk=[c[1] for c in sorted(info,key=lambda c:c[5]) if c[5]])
    db.close();return result


def ddl():
    """003: additive tables inside the already approved earnings schema (applied)."""
    lines=['-- Item 653 R1: REVIEW ONLY. Generated by screen_schema.py; apply after 001_mirror.sql.',
           '-- New tables only. No existing table, public object or API setting is changed.','BEGIN;']
    lines+=tables(3)
    lines+=['CREATE INDEX screen_items_company ON earnings.screen_items(edinet_code,doc_type);',"NOTIFY pgrst, 'reload schema';",'COMMIT;']
    return '\n\n'.join(lines)+'\n'


def ddl_004():
    """Appended columns and the list tables. Rows already mirrored are not touched."""
    lines=['-- Item 653 R1: REVIEW ONLY. Generated by screen_schema.py; apply once after 003_screen_tables.sql.',
           '-- Adds nullable columns to one screen table and two new tables. Nothing is rewritten, dropped or exposed.','BEGIN;']
    for name,columns in COLUMNS.items():
        lines+=[f'ALTER TABLE earnings."{name}"\n'+',\n'.join(f'  ADD COLUMN "{c}" text' for c in columns)+';']
    lines+=tables(4)+['CREATE INDEX screen_lists_order ON earnings.screen_lists(month,list);',"NOTIFY pgrst, 'reload schema';",'COMMIT;']
    return '\n\n'.join(lines)+'\n'


def ddl_005():
    """PER and PBR by month. New table only."""
    return '\n\n'.join(['-- Item 653 R1: REVIEW ONLY. Generated by screen_schema.py; apply once after 004_screen_lists.sql.',
        '-- One new table. No existing table, public object or API setting is changed.','BEGIN;',*tables(5),"NOTIFY pgrst, 'reload schema';",'COMMIT;'])+'\n'


def ddl_006():
    """Two orders per month, reference columns and paper results. New tables only."""
    return '\n\n'.join(['-- Item 653 R2: REVIEW ONLY. Generated by screen_schema.py; apply once after 005_screen_valuations.sql.',
        '-- Three new tables. No existing table, public object or API setting is changed.','BEGIN;',*tables(6),"NOTIFY pgrst, 'reload schema';",'COMMIT;'])+'\n'


def tables(step):
    lines=[]
    for name,s in specification(step).items():
        columns=[f'  "{c}" text'+(' NOT NULL' if c in s['notnull'] else '') for c in s['columns']]+['  PRIMARY KEY ('+','.join(f'"{c}"' for c in s['pk'])+')']
        lines+=[f'CREATE TABLE earnings."{name}" (\n'+',\n'.join(columns)+'\n);',f'ALTER TABLE earnings."{name}" ENABLE ROW LEVEL SECURITY;',f'ALTER TABLE earnings."{name}" FORCE ROW LEVEL SECURITY;',
                f'REVOKE ALL ON earnings."{name}" FROM PUBLIC, anon, authenticated, service_role;',f'GRANT SELECT, INSERT, UPDATE ON earnings."{name}" TO service_role;']
        # The existing trigger function rejects any change to a table it does not list.
        event='DELETE' if name in MUTABLE else 'UPDATE OR DELETE'
        lines+=[f'CREATE TRIGGER preserve_evidence BEFORE {event} ON earnings."{name}" FOR EACH ROW EXECUTE FUNCTION earnings.preserve_evidence();']
    return lines


if __name__=='__main__':
    import sys
    print({'003':ddl,'004':ddl_004,'005':ddl_005,'006':ddl_006}[sys.argv[1]](),end='')
