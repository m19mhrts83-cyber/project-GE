// 物件の一次調査ログの台帳（アイテム365 1週目）のマイグレーションを PGlite に当てて確かめる。
// 物件の中身はテスト用の架空の値だけ（実在の住所・金額は使わない）。
import { test, before } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { PGlite } from '@electric-sql/pglite';

const SQL = readFileSync(new URL('../supabase/migrations/20261211_re_property_db.sql', import.meta.url), 'utf8');
let db;
let pid;

before(async () => {
  db = new PGlite();
  await db.exec(`create role anon nologin; create role authenticated nologin; create role service_role nologin bypassrls; -- Supabase の service_role は RLS を素通りする
                 grant usage on schema public to anon, authenticated, service_role;`);
  await db.exec(SQL);
  await db.exec(SQL); // 何度当てても同じ
  const r = await db.query(`insert into re_properties (property_key, address_raw, pref_code, pref_name, muni_code, city_name, ward_name, addr_precision, property_type, scope, is_test)
    values ('test:a', 'テスト県テスト市1番', '23', '愛知県', '23114', '名古屋市', '緑区', 'chome', 'kodate', 'target', true) returning property_id`);
  pid = r.rows[0].property_id;
});

const obs = (key, at, price, verdict = 'hold') => db.query(
  `insert into re_property_observations (property_id, obs_key, observed_at, researcher, kind, asking_price_jpy, verdict, is_test)
   values ($1, $2, $3, 'hawk', 'first', $4, $5, true)
   on conflict (property_id, obs_key) do nothing returning obs_id`, [pid, key, at, price, verdict]);

test('自治体コード表: 東海3県＋名古屋市の親。区は親コードを持つ', async () => {
  const n = await db.query(`select count(*)::int c, count(*) filter (where pref_code='23')::int a from jp_municipalities`);
  assert.equal(n.rows[0].c, 141);
  const ward = await db.query(`select parent_code from jp_municipalities where muni_code='23114'`);
  assert.equal(ward.rows[0].parent_code, '23100');
  const city = await db.query(`select count(*)::int c from jp_municipalities where parent_code='23100'`);
  assert.equal(city.rows[0].c, 16);
});

test('同じ調査を2回取り込んでも行が増えない', async () => {
  const a = await obs('grok:20260101-1000', '2026-01-01T01:00:00Z', 6_800_000, 'ask');
  const b = await obs('grok:20260101-1000', '2026-01-01T01:00:00Z', 6_800_000, 'ask');
  assert.equal(a.rows.length, 1);
  assert.equal(b.rows.length, 0);
  const n = await db.query(`select count(*)::int c from re_property_observations where property_id=$1`, [pid]);
  assert.equal(n.rows[0].c, 1);
});

test('価格の変化が時点の行で追え、最新は view で選ばれる', async () => {
  await obs('grok:20260201-1000', '2026-02-01T01:00:00Z', 5_500_000, 'ask');
  const h = await db.query(`select asking_price_jpy::int p, price_diff_jpy::int d from v_re_prop_history where property_id=$1 order by observed_at`, [pid]);
  assert.deepEqual(h.rows.map((r) => [r.p, r.d]), [[6_800_000, null], [5_500_000, -1_300_000]]);
  const l = await db.query(`select asking_price_jpy::int p, obs_count::int n, city_code from v_re_prop_latest where property_id=$1`, [pid]);
  assert.equal(l.rows[0].p, 5_500_000);
  assert.equal(l.rows[0].n, 2);
  assert.equal(l.rows[0].city_code, '23100');
});

test('0 は入らない（価格・面積）。修繕費の 0 は理由と根拠がある時だけ', async () => {
  await assert.rejects(() => obs('grok:zero', '2026-03-01T00:00:00Z', 0));
  await assert.rejects(() => db.query(`update re_properties set land_m2 = 0 where property_id=$1`, [pid]));
  await assert.rejects(() => db.query(`insert into re_property_observations (property_id, obs_key, observed_at, researcher, kind, verdict, repair_est_jpy)
    values ($1, 'r0', now(), 'hawk', 'first', 'hold', 0)`, [pid]));
  const ok = await db.query(`insert into re_property_observations (property_id, obs_key, observed_at, researcher, kind, verdict, repair_est_jpy, repair_kind, repair_basis, is_test)
    values ($1, 'r0ok', '2025-01-01', 'matsuno', 'deep', 'hold', 0, 'none_confirmed', '内見で確認', true) returning obs_id`, [pid]);
  assert.equal(ok.rows.length, 1);
});

test('追記だけ: update は止まり、delete は is_test の行だけ', async () => {
  await assert.rejects(() => db.query(`update re_property_observations set asking_price_jpy = 1 where property_id=$1`, [pid]), /append-only/);
  const real = await db.query(`insert into re_property_observations (property_id, obs_key, observed_at, researcher, kind, verdict, is_test)
    values ($1, 'real', '2024-01-01', 'hawk', 'first', 'pass', false) returning obs_id`, [pid]);
  await assert.rejects(() => db.query(`delete from re_property_observations where obs_id=$1`, [real.rows[0].obs_id]), /is_test/);
  const del = await db.query(`delete from re_property_observations where obs_key='r0ok' returning obs_id`);
  assert.equal(del.rows.length, 1);
});

test('座標は番地まである物件だけ', async () => {
  await assert.rejects(() => db.query(`update re_properties set lat = 35.1, lon = 136.9 where property_id=$1`, [pid]));
});

test('anon / authenticated は読めない（service_role だけ）', async () => {
  for (const role of ['anon', 'authenticated']) {
    await db.exec(`set role ${role}`);
    try {
      await assert.rejects(() => db.query('select 1 from re_properties limit 1'));
      await assert.rejects(() => db.query('select 1 from v_re_prop_latest limit 1'));
    } finally {
      await db.exec('reset role');
    }
  }
  await db.exec('set role service_role');
  try {
    const r = await db.query('select count(*)::int c from v_re_prop_latest');
    assert.ok(r.rows[0].c >= 1);
    await assert.rejects(() => db.query(`update re_property_observations set verdict='ask'`));
  } finally {
    await db.exec('reset role');
  }
});
