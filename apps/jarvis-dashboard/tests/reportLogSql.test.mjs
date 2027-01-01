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
const insert = (kind = 'estimate', run = 'ctx_a', extra = '15') =>
  `insert into public.report_log (kind, item, run_kind, run_id, work_type, agent, est_minutes_low) values ('${kind}', 1, 'dispatch', '${run}', '調査', '工兵', ${extra})`;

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

test('ボットは挿入だけ。読むと0件で、直せず消せない', async () => {
  await as('authenticated', BOT, insert());
  assert.equal((await as('authenticated', BOT, 'select * from public.report_log')).length, 0);
  await assert.rejects(as('authenticated', BOT, 'update public.report_log set model = \'x\''), /permission denied/);
  await assert.rejects(as('authenticated', BOT, 'delete from public.report_log'), /permission denied/);
});

test('本人の役と service_role は読める。名簿に無い人と匿名は読めず書けない', async () => {
  const [r] = await as('authenticated', OWNER, 'select recorded_by from public.report_log');
  assert.equal(r.recorded_by, BOT);
  assert.equal((await as('service_role', '', 'select * from public.report_log')).length, 1);
  assert.equal((await as('authenticated', STRANGER, 'select * from public.report_log')).length, 0);
  await assert.rejects(as('authenticated', STRANGER, insert('result', 'ctx_s')), /row-level security/);
  await assert.rejects(as('anon', '', 'select * from public.report_log'), /permission denied/);
});

test('当初の見込みは1行だけ。更新は行を足す。見込みの値が無い行は入らない', async () => {
  await assert.rejects(as('authenticated', BOT, insert('estimate', 'ctx_a', '30')), /report_log_initial_estimate/);
  await as('authenticated', BOT, insert('estimate_update', 'ctx_a', '30'));
  await assert.rejects(as('authenticated', BOT, insert('estimate', 'ctx_b', 'null')), /estimate_has_value/);
  await as('authenticated', BOT, insert('result', 'ctx_a', 'null'));
});
