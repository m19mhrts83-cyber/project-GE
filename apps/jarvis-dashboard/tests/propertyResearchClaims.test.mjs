// 物件調査の共通の表（claims／runs）のマイグレーションを、実際の Postgres（PGlite）に当てて確かめる。
import { test, before } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { PGlite } from '@electric-sql/pglite';

const SQL = readFileSync(new URL('../supabase/migrations/20261206_property_research_claims_runs.sql', import.meta.url), 'utf8');
let db;
const D = '2026-12-07';

before(async () => {
  db = new PGlite();
  // Supabase のロールを真似る
  await db.exec(`create role anon nologin; create role authenticated nologin; create role service_role nologin;
                 grant usage on schema public to anon, authenticated, service_role;`);
  await db.exec(SQL);
  await db.exec(SQL); // 何度当てても同じ（べき等）
});

const take = async (agent, extra = {}) => {
  const o = { date: D, slot: 'main', ttl: 360, reason: 'planned', ...extra };
  const r = await db.query(
    `select public.claim_take($1,$2::date,$3,null,$4,$5,$6,'test',true) as r`,
    [agent, o.date, o.slot, o.run ?? `run-${agent}-${Math.random()}`, o.ttl, o.reason]);
  return r.rows[0].r;
};
const asService = async (fn) => {
  await db.exec('set role service_role');
  try { return await fn(); } finally { await db.exec('reset role'); }
};

test('同じ日に2者は取れない（先着だけ held）', async () => {
  const a = await asService(() => take('hawk', { date: '2026-12-10', run: 'r-a' }));
  const b = await asService(() => take('orca', { date: '2026-12-10', run: 'r-b' }));
  assert.equal(a.ok, true);
  assert.equal(b.ok, false);
  assert.equal(b.kind, 'held');
  assert.equal(b.holder, 'hawk');
  const n = await db.query(`select count(*)::int c from property_research_claims where claim_date='2026-12-10' and status='held'`);
  assert.equal(n.rows[0].c, 1);
});

test('部分ユニーク索引が最後の砦（直接 insert でも2件目の held は入らない）', async () => {
  await assert.rejects(() => db.query(
    `insert into property_research_claims (claim_date, holder, expires_at) values ('2026-12-10','banto', now()+interval '1 hour')`));
});

test('期限切れなら取り直せる（自分は planned のまま・他者は takeover の理由が要る）', async () => {
  await take('hawk', { date: '2026-12-11', run: 'r-x', ttl: 1 });
  await db.exec(`update property_research_claims set expires_at = now() - interval '1 minute', claimed_at = now() - interval '2 minutes' where claim_date='2026-12-11'`);
  const no = await take('orca', { date: '2026-12-11', run: 'r-y' });
  assert.equal(no.kind, 'needs_takeover_reason');
  const yes = await take('orca', { date: '2026-12-11', run: 'r-y', reason: 'takeover' });
  assert.equal(yes.ok, true);
  assert.ok(yes.prev_claim_id);
  const old = await db.query(`select status from property_research_claims where id=$1`, [yes.prev_claim_id]);
  assert.equal(old.rows[0].status, 'taken_over');
  const held = await db.query(`select count(*)::int c from property_research_claims where claim_date='2026-12-11' and status='held'`);
  assert.equal(held.rows[0].c, 1);
});

test('自分の期限切れは取り直せる', async () => {
  await take('banto', { date: '2026-12-12', run: 'r-b1', ttl: 1 });
  await db.exec(`update property_research_claims set expires_at = now() - interval '1 minute', claimed_at = now() - interval '2 minutes' where claim_date='2026-12-12'`);
  const again = await take('banto', { date: '2026-12-12', run: 'r-b2' });
  assert.equal(again.ok, true);
});

test('claim_release は自分の run_id の行だけ返せる', async () => {
  await take('hawk', { date: '2026-12-13', run: 'r-h' });
  const wrong = await db.query(`select public.claim_release('orca','r-h') r`);
  assert.equal(wrong.rows[0].r.kind, 'not_holder');
  const ok = await db.query(`select public.claim_release('hawk','r-h') r`);
  assert.equal(ok.rows[0].r.ok, true);
  const again = await take('orca', { date: '2026-12-13', run: 'r-o' });
  assert.equal(again.ok, true);
});

test('run_insert: 追加できる・二重は書かない・他者の担当権にはぶら下げられない', async () => {
  const c = await take('hawk', { date: '2026-12-14', run: 'r-run' });
  const ins = (agent, run, claim) => db.query(
    `select public.run_insert($1,$2,'2026-12-14'::date,'success',$3::bigint, p_is_test => true) r`, [agent, run, claim]);
  assert.equal((await ins('hawk', 'r-run', c.claim_id)).rows[0].r.inserted, true);
  assert.equal((await ins('hawk', 'r-run', c.claim_id)).rows[0].r.kind, 'duplicate');
  assert.equal((await ins('orca', 'r-other', c.claim_id)).rows[0].r.kind, 'claim_mismatch');
  const bad = await db.query(`select public.run_insert('hawk','r-bad','2026-12-14'::date,'nonsense') r`);
  assert.equal(bad.rows[0].r.kind, 'invalid_value');
});

test('update・delete・直接 insert は誰にもできない（service_role・anon・authenticated とも）', async () => {
  for (const role of ['service_role', 'anon', 'authenticated']) {
    for (const t of ['property_research_claims', 'property_research_runs']) {
      for (const stmt of [`update ${t} set is_test = false`, `delete from ${t}`]) {
        await db.exec(`set role ${role}`);
        try { await assert.rejects(() => db.query(stmt), /permission denied/, `${role}: ${stmt}`); }
        finally { await db.exec('reset role'); }
      }
    }
  }
  await db.exec('set role service_role');
  try {
    await assert.rejects(() => db.query(`insert into property_research_runs (run_id, run_date, agent, result) values ('x','2026-12-14','hawk','success')`), /permission denied/);
    await db.query('select count(*) from property_research_claims'); // select は読める
  } finally { await db.exec('reset role'); }
});

test('anon・authenticated は関数も呼べず、表も読めない', async () => {
  for (const role of ['anon', 'authenticated']) {
    await db.exec(`set role ${role}`);
    try {
      await assert.rejects(() => db.query(`select public.claim_take('hawk')`), /permission denied/);
      await assert.rejects(() => db.query('select * from property_research_claims'), /permission denied/);
    } finally { await db.exec('reset role'); }
  }
});

test('RLS が有効', async () => {
  const r = await db.query(`select relname, relrowsecurity from pg_class where relname in ('property_research_claims','property_research_runs')`);
  assert.equal(r.rows.length, 2);
  assert.ok(r.rows.every((x) => x.relrowsecurity));
});
