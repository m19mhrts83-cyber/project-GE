// 報告ログの表の案（supabase/review/report_log.sql・未適用）を PGlite で確かめる。架空の値だけ。
import { test, before } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { PGlite } from '@electric-sql/pglite';

const OWNER = '00000000-0000-0000-0000-000000000001';
const BOT = '00000000-0000-0000-0000-000000000002';
const STRANGER = '00000000-0000-0000-0000-000000000003';
const file = (p) => readFileSync(new URL(`../supabase/${p}`, import.meta.url), 'utf8');
let db;
const as = async (role, uid, sql) => {
  await db.query(`select set_config('test.uid', $1, false)`, [uid]);
  await db.exec(`set role ${role}`);
  try { return (await db.query(sql)).rows; } finally { await db.exec('reset role'); }
};
const REQ = '1798700000.000001';
const insert = (kind = 'estimate', run = 'ctx_a', extra = '15', req = REQ, item = 1) =>
  `insert into public.report_log (kind, item, run_kind, run_id, request_ts, work_type, agent, est_minutes_low) values ('${kind}', ${item}, 'dispatch', '${run}', ${req === null ? 'null' : `'${req}'`}, '調査', '工兵', ${extra})`;
const write = (...a) => as('report_log_writer', BOT, insert(...a));
const denied = /permission denied/;

before(async () => {
  db = new PGlite();
  await db.exec(`create role anon nologin; create role authenticated nologin; create role service_role nologin bypassrls;
    grant usage on schema public to anon, authenticated, service_role;
    alter default privileges in schema public grant all on tables to anon, authenticated, service_role;
    create schema auth; grant usage on schema auth to anon, authenticated, service_role;
    create table auth.users (id uuid primary key);
    create function auth.uid() returns uuid language sql stable as $$ select nullif(current_setting('test.uid', true), '')::uuid $$;
    insert into auth.users values ('${OWNER}'), ('${BOT}'), ('${STRANGER}');`);
  await db.exec(file('migrations/20261129_app_members_a_table.sql'));
  await db.exec(`insert into private.app_members (user_id, role) values ('${OWNER}', 'owner'), ('${BOT}', 'bot')`);
  await db.exec(file('review/report_log.sql'));
});

test('書き手のロールは挿入だけ。読めず、直せず、消せない', async () => {
  await write();
  for (const sql of ['select * from public.report_log', 'update public.report_log set model = \'x\'', 'delete from public.report_log', 'truncate public.report_log']) {
    await assert.rejects(as('report_log_writer', BOT, sql), denied, sql);
  }
  await assert.rejects(as('report_log_writer', BOT, `${insert('result')} returning *`), denied);
});

test('定時の管理鍵（service_role・RLS を越える）は読めず書けない', async () => {
  const [r] = (await db.query("select rolbypassrls from pg_roles where rolname = 'service_role'")).rows;
  assert.equal(r.rolbypassrls, true);
  for (const sql of ['select * from public.report_log', 'select count(*) from public.report_log', insert('result'), 'update public.report_log set model = \'x\'', 'delete from public.report_log']) {
    await assert.rejects(as('service_role', '', sql), denied, sql);
  }
});

test('読めるのは本人の役だけ。ボット用ログイン・名簿に無い人は0件で書けず、匿名は読めない', async () => {
  const [r] = await as('authenticated', OWNER, 'select recorded_by from public.report_log');
  assert.equal(r.recorded_by, BOT);
  for (const uid of [BOT, STRANGER]) {
    assert.equal((await as('authenticated', uid, 'select * from public.report_log')).length, 0);
    await assert.rejects(as('authenticated', uid, insert('result')), denied);
  }
  await assert.rejects(as('anon', '', 'select * from public.report_log'), denied);
});

test('同じ依頼を別の実行IDでやり直しても当初は変わらない。更新は行を足す', async () => {
  await assert.rejects(write('estimate', 'ctx_a', '30'), /report_log_initial_estimate/);
  await assert.rejects(write('estimate', 'ctx_rerun', '30'), /report_log_initial_estimate/);
  await write('estimate_update', 'ctx_rerun', '30');
  const rows = await as('authenticated', OWNER, `select kind, est_minutes_low::int as m from public.report_log where item = 1 and request_ts = '${REQ}' order by id`);
  assert.deepEqual(rows, [{ kind: 'estimate', m: 15 }, { kind: 'estimate_update', m: 30 }]);
});

test('別の依頼・別のアイテムは分かれる', async () => {
  await write('estimate', 'ctx_a', '20', '1798700000.000002');
  await write('estimate', 'ctx_a', '25', REQ, 2);
});

test('依頼の値が無い・形が違う行と、見込みの値が無い行は入らない', async () => {
  await assert.rejects(write('result', 'ctx_a', 'null', null), /request_ts/);
  for (const req of ['2027-01-01T15:00:00+09:00', '1798700000', '1798700000.1']) {
    await assert.rejects(write('result', 'ctx_a', 'null', req), /request_ts_check/, req);
  }
  await assert.rejects(write('estimate', 'ctx_b', 'null', '1798700000.000003'), /estimate_has_value/);
  await write('result', 'ctx_a', 'null');
});

test('手元の記録にある実行の種類 self と原因 no_estimate の行が入る', async () => {
  await as('report_log_writer', BOT, `insert into public.report_log (kind, item, run_kind, run_id, request_ts, work_type, agent, cause)
    values ('result', 3, 'self', 'self-v4', '${REQ}', '資料の直し', '大佐', 'no_estimate')`);
  const rows = await as('authenticated', OWNER, 'select run_kind, cause from public.report_log where item = 3');
  assert.deepEqual(rows, [{ run_kind: 'self', cause: 'no_estimate' }]);
});
