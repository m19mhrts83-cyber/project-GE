// 物件調査の「追加だけの口」（Edge Function）の判定と、実際の関数（PGlite）への通しを確かめる。
import { test, before } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { PGlite } from '@electric-sql/pglite';
import { handle, KEY_HEADER } from '../supabase/functions/property-research-gate/handler.ts';

const HAWK = 'h'.repeat(64);
const BANTO = 'b'.repeat(64);
const ENV = { PROPERTY_GATE_KEY_HAWK: HAWK, PROPERTY_GATE_KEY_BANTO: BANTO };
const NOW = new Date('2026-12-14T00:30:00Z'); // JST 12/14
const DEAL = '00000000-0000-4000-8000-000000000001';

let db;
const calls = [];

before(async () => {
  db = new PGlite();
  await db.exec(`create role anon nologin; create role authenticated nologin; create role service_role nologin;
                 grant usage on schema public to anon, authenticated, service_role;`);
  await db.exec(readFileSync(new URL('../supabase/migrations/20261206_property_research_claims_runs.sql', import.meta.url), 'utf8'));
});

/** PostgREST の rpc と同じく、名前付き引数で関数を呼ぶ（service_role として）。 */
async function rpc(op, params) {
  calls.push({ op, params });
  const names = Object.keys(params);
  const values = names.map((n) => (n === 'p_deals_ref' || n === 'p_payload' ? JSON.stringify(params[n]) : params[n]));
  await db.exec('set role service_role');
  try {
    const r = await db.query(`select public.${op}(${names.map((n, i) => `${n} => $${i + 1}`).join(', ')}) as r`, values);
    return r.rows[0].r;
  } finally {
    await db.exec('reset role');
  }
}

async function post(body, { key = HAWK, env = ENV, method = 'POST', raw, call = rpc } = {}) {
  const headers = key === null ? {} : { [KEY_HEADER]: key };
  const req = new Request('https://example.test/property-research-gate', {
    method, headers, body: method === 'POST' ? (raw ?? JSON.stringify(body)) : undefined,
  });
  const res = await handle(req, { env: (n) => env[n], rpc: call, now: () => NOW });
  return { status: res.status, ...(await res.json()) };
}

const take = { op: 'claim_take', run_id: 'hawk-1214-a', is_test: true };

test('鍵なし・鍵違い・短い鍵・未設定・同じ鍵の使い回しは 401 で何も呼ばない', async () => {
  const n = calls.length;
  for (const opt of [
    { key: null },
    { key: '' },
    { key: 'x'.repeat(64) },
    { key: HAWK.slice(0, 63) },
    { key: 'short', env: { PROPERTY_GATE_KEY_HAWK: 'short' } },
    { env: {} },
    { env: { PROPERTY_GATE_KEY_HAWK: HAWK, PROPERTY_GATE_KEY_BANTO: HAWK } },
  ]) {
    const r = await post(take, opt);
    assert.equal(r.status, 401);
    assert.equal(r.kind, 'unauthorized');
  }
  assert.equal(calls.length, n);
});

test('3操作の外・POST 以外・壊れた本文は通さない', async () => {
  const n = calls.length;
  for (const op of ['select', 'delete', 'claim_update', 'run_update', 'rpc', '__proto__', 'toString', undefined]) {
    assert.equal((await post({ op, run_id: 'hawk-x' })).kind, 'unknown_op');
  }
  assert.equal((await post(take, { method: 'GET' })).status, 405);
  assert.equal((await post(null, { raw: 'x' })).kind, 'invalid_json');
  assert.equal((await post([take])).kind, 'invalid_json');
  assert.equal((await post(null, { raw: ' '.repeat(20_000) })).status, 413);
  assert.equal(calls.length, n);
});

test('本文で名乗る・呼び手に選ばせない項目は 400', async () => {
  const n = calls.length;
  for (const field of ['actor', 'agent', 'p_agent', 'holder', 'source', 'claim_date', 'slot', 'reason', 'table']) {
    const r = await post({ ...take, [field]: 'orca' });
    assert.equal(r.status, 400, field);
    assert.equal(r.field, field);
  }
  // 他者の名前の run_id も使えない
  assert.equal((await post({ ...take, run_id: 'banto-1' })).field, 'run_id');
  assert.equal((await post({ ...take, run_id: '117-1' })).field, 'run_id');
  assert.equal(calls.length, n);
});

test('自由記入・範囲外の値は 400', async () => {
  const base = { op: 'run_insert', run_id: 'hawk-v', result: 'success' };
  for (const [field, value] of [
    ['result', 'ok'], ['final_status', '駅前の物件'], ['reason', 'see https://example.test'],
    ['evidence', 'other'], ['ingest_state', 'ingested'], ['deals_ref', ['物件A']], ['payload', {}],
    ['targets', -1], ['targets', '1'], ['run_date', '2026-12-15'], ['run_date', '2026-12-01'],
    ['started_at', 'today'], ['claim_id', 0], ['is_test', 'yes'], ['mode', 'trial'],
  ]) {
    const r = await post({ ...base, [field]: value });
    assert.equal(r.status, 400, `${field}=${JSON.stringify(value)}`);
    assert.equal(r.field, field);
  }
});

test('正常系: 取る → 回を記録 → 返す（actor は鍵から）', async () => {
  const a = await post(take);
  assert.equal(a.status, 200);
  assert.equal(a.ok, true);
  assert.equal(a.actor, 'hawk');

  // もう一方は同じ日に取れない。他者の担当権は返せず、回もぶら下げられない
  const b = await post({ op: 'claim_take', run_id: 'banto-1214-a' }, { key: BANTO });
  assert.equal(b.ok, false);
  assert.equal(b.kind, 'held');
  assert.equal(b.holder, 'hawk');
  assert.equal((await post({ op: 'claim_release', run_id: 'banto-1214-a' }, { key: BANTO })).kind, 'not_holder');
  const stolen = await post({ op: 'run_insert', run_id: 'banto-1214-a', result: 'success', claim_id: a.claim_id }, { key: BANTO });
  assert.equal(stolen.kind, 'claim_mismatch');

  const run = {
    op: 'run_insert', run_id: 'hawk-1214-a', result: 'partial', claim_id: a.claim_id, planned_owner: 'hawk',
    trigger: 'schedule', targets: 5, passed: 2, final_status: 'reported', evidence: 'grok_mail',
    deals_ref: [DEAL], started_at: '2026-12-14T09:00:00+09:00', finished_at: '2026-12-14T09:30:00+09:00', is_test: true,
  };
  assert.equal((await post(run)).inserted, true);
  assert.equal((await post(run)).kind, 'duplicate');
  assert.equal((await post({ op: 'claim_release', run_id: 'hawk-1214-a' })).ok, true);

  const row = (await db.query(`select * from property_research_runs where run_id='hawk-1214-a'`)).rows[0];
  assert.equal(row.agent, 'hawk');
  assert.equal(row.holder, 'hawk');
  assert.equal(row.source, 'gate_hawk');
  assert.equal(row.mode, 'apply');
  assert.deepEqual(row.deals_ref, [DEAL]);
  const claim = (await db.query(`select * from property_research_claims where id=$1`, [a.claim_id])).rows[0];
  assert.equal(claim.status, 'released');
  assert.equal(claim.source, 'gate_hawk');
  assert.equal(claim.claim_reason, 'planned');
});

test('他者の期限切れの担当権は、この口からは引き継げない', async () => {
  await db.exec(`insert into property_research_claims (claim_date, holder, claimed_at, expires_at, is_test)
                 values ('2026-12-14', 'orca', now() - interval '2 hours', now() - interval '1 hour', true)`);
  const r = await post({ op: 'claim_take', run_id: 'hawk-1214-b' });
  assert.equal(r.ok, false);
  assert.equal(r.kind, 'needs_takeover_reason');
});

test('DB の失敗は 502 で中身を返さない', async () => {
  const r = await post(take, { call: async () => { throw new Error('secret detail'); } });
  assert.deepEqual(r, { status: 502, ok: false, kind: 'db_error' });
});
