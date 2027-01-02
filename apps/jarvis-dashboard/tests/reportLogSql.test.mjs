// 報告ログの表（本番に適用済みの migration）と、連番の権限を締める migration（本番に適用済み）を PGlite で確かめる。架空の値だけ。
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
const write = (...a) => as('authenticated', BOT, insert(...a));
const denied = /permission denied/;

before(async () => {
  db = new PGlite();
  await db.exec(`create role anon nologin; create role authenticated nologin; create role service_role nologin bypassrls;
    grant usage on schema public to anon, authenticated, service_role;
    alter default privileges in schema public grant all on tables to anon, authenticated, service_role;
    alter default privileges in schema public grant all on sequences to anon, authenticated, service_role;
    create schema auth; grant usage on schema auth to anon, authenticated, service_role;
    create table auth.users (id uuid primary key);
    create function auth.uid() returns uuid language sql stable as $$ select nullif(current_setting('test.uid', true), '')::uuid $$;
    insert into auth.users values ('${OWNER}'), ('${BOT}'), ('${STRANGER}');`);
  await db.exec(file('migrations/20261129_app_members_a_table.sql'));
  await db.exec(`insert into private.app_members (user_id, role) values ('${OWNER}', 'owner'), ('${BOT}', 'bot')`);
  await db.exec(file('migrations/20270101125808_report_log_table.sql'));
});

test('ボット用ログインは挿入だけ。読み返せず、直せず、消せない', async () => {
  await write();
  assert.equal((await as('authenticated', BOT, 'select * from public.report_log')).length, 0);
  await assert.rejects(as('authenticated', BOT, `${insert('result')} returning *`), /row-level security/);
  for (const sql of ['update public.report_log set model = \'x\'', 'delete from public.report_log', 'truncate public.report_log']) {
    await assert.rejects(as('authenticated', BOT, sql), denied, sql);
  }
});

test('定時の管理鍵（service_role・RLS を越える）は読めず書けない', async () => {
  const [r] = (await db.query("select rolbypassrls from pg_roles where rolname = 'service_role'")).rows;
  assert.equal(r.rolbypassrls, true);
  for (const sql of ['select * from public.report_log', 'select count(*) from public.report_log', insert('result'), 'update public.report_log set model = \'x\'', 'delete from public.report_log']) {
    await assert.rejects(as('service_role', '', sql), denied, sql);
  }
});

test('読めるのは本人の役だけで、書けるのはボット用ログインだけ。名簿に無い人と匿名は読めず書けない', async () => {
  const [r] = await as('authenticated', OWNER, 'select recorded_by from public.report_log');
  assert.equal(r.recorded_by, BOT);
  await assert.rejects(as('authenticated', OWNER, insert('result')), /row-level security/);
  assert.equal((await as('authenticated', STRANGER, 'select * from public.report_log')).length, 0);
  await assert.rejects(as('authenticated', STRANGER, insert('result')), /row-level security/);
  await assert.rejects(as('anon', '', 'select * from public.report_log'), denied);
  await assert.rejects(as('anon', '', insert('result')), denied);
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
  await as('authenticated', BOT, `insert into public.report_log (kind, item, run_kind, run_id, request_ts, work_type, agent, cause)
    values ('result', 3, 'self', 'self-v4', '${REQ}', '資料の直し', '大佐', 'no_estimate')`);
  const rows = await as('authenticated', OWNER, 'select run_kind, cause from public.report_log where item = 3');
  assert.deepEqual(rows, [{ run_kind: 'self', cause: 'no_estimate' }]);
});

test('実績・止め・失敗の行がある依頼には当初を書けない。見込みの更新は書ける', async () => {
  for (const [i, kind] of ['result', 'stopped', 'failed'].entries()) {
    const req = `1798700100.00000${i}`;
    await write(kind, 'ctx_late', 'null', req);
    await assert.rejects(write('estimate', 'ctx_late', '15', req), /report_log_estimate_after_outcome/, kind);
    await write('estimate_update', 'ctx_late', '15', req);
    await write('estimate', 'ctx_other', '15', `1798700200.00000${i}`);
  }
});

test('連番の権限を締める migration: 3役の権限が消え、ボット用ログインの挿入は通る', async () => {
  const privs = async () => (await db.query(`select bool_or(has_sequence_privilege(r, 'public.report_log_id_seq', p)) as any
    from unnest(array['anon','authenticated','service_role']) r, unnest(array['usage','select','update']) p`)).rows[0].any;
  assert.equal(await privs(), true); // 締める前の本番と同じ、既定の権限が付いた状態
  await db.exec(file('migrations/20270101131036_report_log_sequence.sql'));
  assert.equal(await privs(), false);
  const maxId = async () => Number((await as('authenticated', OWNER, 'select max(id) as m from public.report_log'))[0].m);
  const before = await maxId();
  await write('result', 'ctx_seq', 'null', '1798700300.000001');
  assert.ok((await maxId()) > before);
  for (const role of ['anon', 'authenticated', 'service_role']) {
    await assert.rejects(as(role, BOT, "select setval('public.report_log_id_seq', 1)"), denied, role);
    await assert.rejects(as(role, BOT, "select nextval('public.report_log_id_seq')"), denied, role);
  }
});

test('通知のreview SQL: 既存履歴と権限を保ち、通知列が不正な行や二重挿入を拒否', async () => {
  const before = await as('authenticated', OWNER, "select id,kind,processing_secs from public.report_log order by id");
  await db.exec(file('review/20270102_notification_policy.sql'));
  const notification = JSON.stringify({ source: '000', category: 'done', mode: 'quiet', event_ref: 'test-event-1' });
  const insert = `insert into public.report_log (kind,item,run_kind,run_id,request_ts,work_type,agent,notification)
    values ('notification',885,'self','notification-test','1798700400.000001','定型','000','${notification}'::jsonb)`;
  await as('authenticated', BOT, insert);
  await assert.rejects(as('authenticated', BOT, insert), /report_log_notification_event/);
  await assert.rejects(as('authenticated', OWNER, insert), /permission denied|row-level security/);
  assert.deepEqual(await as('authenticated', BOT, 'select notification from public.report_log'), []);
  const after = await as('authenticated', OWNER, "select id,kind,processing_secs from public.report_log where kind <> 'notification' order by id");
  assert.deepEqual(after, before);
  for (const bad of [{}, { source: '000', category: 'done', mode: null, event_ref: 'bad' }]) {
    await assert.rejects(as('authenticated', BOT, insert.replace(notification, JSON.stringify(bad))), /notification_shape/);
  }
});
