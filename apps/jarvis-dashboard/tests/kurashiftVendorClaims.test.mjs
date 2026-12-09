// S9 会社単位の担当確保（kurashift_vendor_claims）のマイグレーションを PGlite に当てて確かめる。
// 架空の会社 ID（mgmt-zztest-*）だけを使う。
import { test, before } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { createHash } from 'node:crypto';
import { PGlite } from '@electric-sql/pglite';

const mig = (f) => readFileSync(new URL(`../supabase/migrations/${f}`, import.meta.url), 'utf8');
const SQL = mig('20261207_kurashift_vendor_claims.sql');
const sha = (s) => createHash('sha256').update(s).digest('hex');
const TOK = { hawk: 'test-hawk-token-xxxxxxxx', banto: 'test-banto-token-yyyyyyy' };
let db;

before(async () => {
  db = new PGlite();
  await db.exec(`create role anon nologin; create role authenticated nologin; create role service_role nologin;
                 grant usage on schema public to anon, authenticated, service_role;
                 create schema private; create function private.app_is_member() returns boolean language sql as 'select false';`);
  // 既存の表（業者表は最小の列だけ）
  await db.exec(`create table public.kurashift_re_mgmt_vendors (
      id text primary key, name text not null, area text, url text, contact_url text,
      channel text not null default 'web_form', contact_email text,
      status text not null default 'pending', contacted_at date, alive_status text not null default 'unknown',
      property_lane text, precheck_sent_at date);`);
  await db.exec(mig('20261202_kurashift_vendor_marks.sql'));
  await db.exec(SQL);
  await db.exec(SQL); // べき等
  await db.query(`insert into kurashift_private.vendor_claim_tokens (agent,label,token_sha256,is_test) values
    ('hawk','test',$1,true),('banto','test',$2,true)`, [sha(TOK.hawk), sha(TOK.banto)]);
  for (const i of [1, 2, 3, 4, 5, 6]) {
    await db.query(`insert into kurashift_re_mgmt_vendors (id,name,channel) values ($1,'架空',$2)`,
      [`mgmt-zztest-${i}`, 'web_form']);
  }
  await db.exec(`insert into kurashift_re_mgmt_vendors (id,name,channel) values ('mgmt-zztest-phone','架空','phone');
                 insert into kurashift_re_mgmt_vendors (id,name,precheck_sent_at) values ('mgmt-zztest-sent','架空','2026-12-01');`);
});

// anon＋鍵（PostgREST と同じく request.headers と role を立てる）
const asAgent = async (agent, sql, params = []) => {
  await db.query(`select set_config('request.headers', $1, false)`, [JSON.stringify({ 'x-claim-token': TOK[agent] ?? agent })]);
  await db.exec('set role anon');
  try { return (await db.query(sql, params)).rows[0]?.r; }
  finally { await db.exec(`reset role; select set_config('request.headers', '', false)`); }
};
const take = (agent, vid, extra = '') => asAgent(agent, `select public.vendor_claim_take($1, 'run-${agent}'${extra}) r`, [vid]);
const inv = async () => (await db.query(`select vendor_id from kurashift_vendor_send_inventory order by 1`)).rows.map((x) => x.vendor_id);
const expire = (id) => db.query(`update kurashift_vendor_claims set expires_at = now() - interval '1 minute', claimed_at = now() - interval '2 hours' where id=$1`, [id]);

test('在庫: pending・送れる経路・印なし・担当なしだけ', async () => {
  const items = await inv();
  assert.ok(items.includes('mgmt-zztest-1'));
  assert.ok(!items.includes('mgmt-zztest-phone'));
  assert.ok(!items.includes('mgmt-zztest-sent'));
  const viaRpc = await asAgent('hawk', `select public.vendor_send_inventory() r`);
  assert.equal(viaRpc.ok, true);
  assert.ok(viaRpc.items.some((i) => i.vendor_id === 'mgmt-zztest-1'));
});

test('鍵なし・違う鍵の anon は何もできない（p_agent を名乗っても無視）', async () => {
  assert.equal((await asAgent('nope', `select public.vendor_send_inventory() r`)).kind, 'not_authorized');
  assert.equal((await asAgent('nope', `select public.vendor_claim_take('mgmt-zztest-1', 'x', 180, 'orca') r`)).kind, 'not_authorized');
});

test('試験1: 同じ会社を2者が取る → 片方だけ成功', async () => {
  const a = await take('hawk', 'mgmt-zztest-1');
  const b = await take('banto', 'mgmt-zztest-1');
  assert.equal(a.ok, true);
  assert.equal(a.holder, 'hawk');
  assert.equal(b.ok, false);
  assert.equal(b.kind, 'held');
  assert.ok(!(await inv()).includes('mgmt-zztest-1'));
  await assert.rejects(() => db.query(
    `insert into kurashift_vendor_claims (vendor_id, holder, expires_at) values ('mgmt-zztest-1','banto', now()+interval '1 hour')`));
});

test('担当→contacted の印 → 印の表へ source 付きで1行・担当は done・在庫に戻らない', async () => {
  const c = await take('banto', 'mgmt-zztest-2');
  const wrong = await asAgent('hawk', `select public.vendor_mark_add('mgmt-zztest-2','contacted',$1) r`, [c.claim_id]);
  assert.equal(wrong.kind, 'claim_mismatch');
  const m = await asAgent('banto', `select public.vendor_mark_add('mgmt-zztest-2','contacted',$1,'Webフォーム送信 2026-12-07') r`, [c.claim_id]);
  assert.equal(m.ok, true);
  const row = (await db.query(`select status, source, applied_at from kurashift_vendor_marks where id=$1`, [m.mark_id])).rows[0];
  assert.deepEqual([row.status, row.source, row.applied_at], ['contacted', 'banto', null]);
  const cl = (await db.query(`select status, outcome from kurashift_vendor_claims where id=$1`, [c.claim_id])).rows[0];
  assert.deepEqual([cl.status, cl.outcome], ['done', 'contacted']);
  assert.ok(!(await inv()).includes('mgmt-zztest-2'));
  assert.equal((await take('hawk', 'mgmt-zztest-2')).kind, 'has_mark');
  // 二度目の印は閉じた担当には足せない
  assert.equal((await asAgent('banto', `select public.vendor_mark_add('mgmt-zztest-2','contacted',$1) r`, [c.claim_id])).kind, 'claim_closed');
});

test('試験2: 担当→印の記録だけ失敗 → 期限が切れても再送の対象に戻らない（後から本人が印を足せる）', async () => {
  const c = await take('hawk', 'mgmt-zztest-3');
  // 送った後、印の追加が失敗した（ここでは呼ばない）まま期限切れ
  await expire(c.claim_id);
  assert.ok(!(await inv()).includes('mgmt-zztest-3'));
  const again = await take('banto', 'mgmt-zztest-3');
  assert.equal(again.ok, false);
  assert.equal(again.kind, 'result_unknown');
  assert.equal((await take('hawk', 'mgmt-zztest-3')).kind, 'result_unknown');
  assert.equal((await asAgent('hawk', `select public.vendor_claim_release($1) r`, [c.claim_id])).kind, 'not_holder_or_expired');
  // 後から本人が印を足せば片付く
  const late = await asAgent('hawk', `select public.vendor_mark_add('mgmt-zztest-3','contacted',$1,'送信 2026-12-07') r`, [c.claim_id]);
  assert.equal(late.ok, true);
});

test('試験3: result_unknown の会社は期限切れ後も在庫に出ず、取り直せない', async () => {
  const c = await take('banto', 'mgmt-zztest-4');
  const q = await asAgent('banto', `select public.vendor_mark_add('mgmt-zztest-4','result_unknown',$1,'送信画面が応答なし') r`, [c.claim_id]);
  assert.equal(q.kind, 'quarantined');
  const marks = (await db.query(`select count(*)::int n from kurashift_vendor_marks where vendor_id='mgmt-zztest-4'`)).rows[0].n;
  assert.equal(marks, 0); // 印の表には入れない
  await expire(c.claim_id);
  assert.ok(!(await inv()).includes('mgmt-zztest-4'));
  assert.equal((await take('hawk', 'mgmt-zztest-4')).kind, 'result_unknown');
  // 人が証跡を見て「送っていない」と片付けたら在庫に戻る
  await db.exec('set role service_role');
  try {
    const r = (await db.query(`select public.vendor_claim_resolve($1,'not_sent','証跡なし') r`, [c.claim_id])).rows[0].r;
    assert.equal(r.ok, true);
  } finally { await db.exec('reset role'); }
  assert.ok((await inv()).includes('mgmt-zztest-4'));
});

test('期限内に本人が返せば在庫に戻る・他者は返せない', async () => {
  const c = await take('hawk', 'mgmt-zztest-5');
  assert.equal((await asAgent('banto', `select public.vendor_claim_release($1) r`, [c.claim_id])).kind, 'not_holder_or_expired');
  assert.equal((await asAgent('hawk', `select public.vendor_claim_release($1,'送らなかった') r`, [c.claim_id])).ok, true);
  assert.ok((await inv()).includes('mgmt-zztest-5'));
});

test('contacted は担当なしでは足せない・replied/skip は足せる', async () => {
  assert.equal((await asAgent('hawk', `select public.vendor_mark_add('mgmt-zztest-6','contacted') r`)).kind, 'claim_required');
  assert.equal((await asAgent('hawk', `select public.vendor_mark_add('mgmt-zztest-6','pending') r`)).kind, 'invalid_status');
  assert.equal((await asAgent('hawk', `select public.vendor_mark_add('mgmt-zztest-6','skip',null,'対象外') r`)).ok, true);
  assert.ok(!(await inv()).includes('mgmt-zztest-6'));
});

test('業者表に無い ID は取れない（試験の架空 ID だけ is_test で許す）', async () => {
  assert.equal((await take('hawk', 'mgmt-zztest-none')).kind, 'vendor_not_found');
  assert.equal((await take('hawk', 'mgmt-zztest-none', `, 180, null, 'test', true`)).ok, true);
  assert.equal((await take('hawk', 'mgmt-real-none', `, 180, null, 'test', true`)).kind, 'vendor_not_found');
});

test('表は誰も直接書けない・anon は表も在庫ビューも読めない・片付けは service_role だけ', async () => {
  for (const role of ['service_role', 'anon', 'authenticated']) {
    for (const stmt of [`update kurashift_vendor_claims set is_test = true`, `delete from kurashift_vendor_claims`,
      `insert into kurashift_vendor_claims (vendor_id, holder, expires_at) values ('mgmt-zztest-9','hawk', now()+interval '1 hour')`]) {
      await db.exec(`set role ${role}`);
      try { await assert.rejects(() => db.query(stmt), /permission denied/, `${role}: ${stmt}`); }
      finally { await db.exec('reset role'); }
    }
  }
  for (const role of ['anon', 'authenticated']) {
    await db.exec(`set role ${role}`);
    try {
      await assert.rejects(() => db.query('select * from kurashift_vendor_claims'), /permission denied/);
      await assert.rejects(() => db.query('select * from kurashift_vendor_send_inventory'), /permission denied/);
      await assert.rejects(() => db.query(`select public.vendor_claims_purge_test()`), /permission denied/);
      await assert.rejects(() => db.query(`select public.vendor_claim_resolve(1,'sent')`), /permission denied/);
    } finally { await db.exec('reset role'); }
  }
  await db.exec('set role authenticated');
  try { await assert.rejects(() => db.query(`select public.vendor_claim_take('mgmt-zztest-1')`), /permission denied/); }
  finally { await db.exec('reset role'); }
});

test('試験行の片付け: 架空 ID の is_test 行と試験の鍵だけ消える', async () => {
  await db.query(`insert into kurashift_re_mgmt_vendors (id,name) values ('mgmt-keep-1','架空')`);
  await db.query(`select public.vendor_claim_take('mgmt-keep-1', 'r', 180, 'orca')`);
  await db.exec('set role service_role');
  let r;
  try { r = (await db.query(`select public.vendor_claims_purge_test() r`)).rows[0].r; }
  finally { await db.exec('reset role'); }
  assert.equal(r.ok, true);
  assert.equal(r.tokens, 2);
  const left = (await db.query(`select vendor_id from kurashift_vendor_claims`)).rows.map((x) => x.vendor_id);
  assert.ok(left.includes('mgmt-keep-1'));
});

test('RLS が有効', async () => {
  const r = await db.query(`select relrowsecurity from pg_class where relname in ('kurashift_vendor_claims','vendor_claim_tokens')`);
  assert.equal(r.rows.length, 2);
  assert.ok(r.rows.every((x) => x.relrowsecurity));
});
