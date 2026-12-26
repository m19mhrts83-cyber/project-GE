// AI のトークン消費の表（アイテム649）のマイグレーションを PGlite に当てて確かめる。値はテスト用の架空の数だけ。
import { test, before } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { PGlite } from '@electric-sql/pglite';

const SQL = readFileSync(new URL('../supabase/migrations/20261226_ai_token_usage.sql', import.meta.url), 'utf8');
let db;

const row = (day, o = {}) => ({ day, provider: 'claude_code', contract: 'claude_max', model: 'claude-opus-5-5', lane: 'worker', unit_kind: 'item', unit_id: '649',
  unit_label: 'アイテム649', bot: '000', measure: 'measured', requests: 2, sessions: 1, sub_requests: 0, input_new: 10, cache_write: 100, cache_read: 1000, output: 20, reasoning: 5, ...o });
const replace = (day, rows) => db.query('select public.ai_token_replace_day($1::date, $2::jsonb) n', [day, JSON.stringify(rows)]);

before(async () => {
  db = new PGlite();
  await db.exec(`create role anon nologin; create role authenticated nologin; create role service_role nologin bypassrls;
                 grant usage on schema public to anon, authenticated, service_role;`);
  await db.exec(SQL);
  await db.exec(SQL); // 何度当てても同じ
});

test('1日分をまるごと置き換える（2回入れても増えない・消えた行は残らない）', async () => {
  await replace('2026-12-21', [row('2026-12-21'), row('2026-12-21', { unit_id: '570', unit_label: 'アイテム570' })]);
  await replace('2026-12-21', [row('2026-12-21')]);
  const r = await db.query(`select unit_id from ai_token_usage_daily where day = '2026-12-21'`);
  assert.deepEqual(r.rows.map((x) => x.unit_id), ['649']);
  const n = (await replace('2026-12-22', [])).rows[0].n;
  assert.equal(n, 0);
});

test('日の違う行・知らない区分は入れない（全部やめる）', async () => {
  await assert.rejects(replace('2026-12-23', [row('2026-12-24')]), /row day differs/);
  await assert.rejects(replace('2026-12-23', [row('2026-12-23', { lane: 'nope' })]));
  await assert.rejects(replace('2026-12-23', [row('2026-12-23', { measure: 'zero' })]));
  const r = await db.query(`select count(*)::int n from ai_token_usage_daily where day = '2026-12-23'`);
  assert.equal(r.rows[0].n, 0);
});

test('週のビュー: 月曜はじまりで束ね、目安（入力換算）は Claude と Codex で重みが違う', async () => {
  await replace('2026-12-14', [row('2026-12-14', { model: 'claude-sonnet-5-5' })]); // 前の週の月曜
  await replace('2026-12-22', [row('2026-12-22'), row('2026-12-22', { provider: 'codex', contract: 'chatgpt_plus', model: 'gpt-6.1-sol', cache_write: 0 })]);
  const w = (await db.query(`select week_start::text, provider, model, days, requests::int, weight::int from ai_token_weekly order by week_start, provider, model`)).rows;
  // Claude: 10 + 1.25*100 + 0.1*1000 + 5*20 = 335（1日分）。Codex: 10 + 0 + 0.1*1000 + 8*20 = 270
  assert.deepEqual(w, [
    { week_start: '2026-12-14', provider: 'claude_code', model: 'claude-sonnet-5-5', days: 1, requests: 2, weight: 335 },
    { week_start: '2026-12-21', provider: 'claude_code', model: 'claude-opus-5-5', days: 2, requests: 4, weight: 670 },
    { week_start: '2026-12-21', provider: 'codex', model: 'gpt-6.1-sol', days: 1, requests: 2, weight: 270 },
  ]);
});

test('成果物1件のビュー: 契約ごと。いちばん使ったモデルと、モデルの数', async () => {
  const t = (await db.query(`select contract, unit_id, top_model, models, weight::int from ai_token_unit_total order by contract, unit_id`)).rows;
  assert.deepEqual(t, [
    { contract: 'chatgpt_plus', unit_id: '649', top_model: 'gpt-6.1-sol', models: 1, weight: 270 },
    { contract: 'claude_max', unit_id: '649', top_model: 'claude-opus-5-5', models: 2, weight: 1005 },
  ]);
  const wk = (await db.query(`select week_start::text, unit_id, weight::int from ai_token_unit_weekly where contract = 'claude_max' order by week_start`)).rows;
  assert.deepEqual(wk, [{ week_start: '2026-12-14', unit_id: '649', weight: 335 }, { week_start: '2026-12-21', unit_id: '649', weight: 670 }]);
});

test('サーバー専用: anon・authenticated は表もビューも関数も使えない', async () => {
  const priv = async (role, obj, kind) => (await db.query(kind === 'fn'
    ? `select has_function_privilege('${role}', '${obj}', 'execute') ok`
    : `select has_table_privilege('${role}', '${obj}', 'select') ok`)).rows[0].ok;
  for (const role of ['anon', 'authenticated']) {
    for (const t of ['ai_token_usage_daily', 'ai_token_weekly', 'ai_token_unit_weekly', 'ai_token_unit_total']) assert.equal(await priv(role, `public.${t}`), false, `${role} ${t}`);
    assert.equal(await priv(role, 'public.ai_token_replace_day(date, jsonb)', 'fn'), false);
  }
  assert.equal(await priv('service_role', 'public.ai_token_weekly'), true);
  assert.equal(await priv('service_role', 'public.ai_token_replace_day(date, jsonb)', 'fn'), true);
});
