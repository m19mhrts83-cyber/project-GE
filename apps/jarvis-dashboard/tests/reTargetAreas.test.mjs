// 買付の対象エリアの一覧（アイテム365 の続き）のマイグレーションを PGlite に当てて確かめる。
// 物件はテスト用の架空の値だけ（実在の住所・金額は使わない）。
import { test, before } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { PGlite } from '@electric-sql/pglite';

const BASE = readFileSync(new URL('../supabase/migrations/20261211_re_property_db.sql', import.meta.url), 'utf8');
const SQL = readFileSync(new URL('../supabase/migrations/20261212_re_target_areas.sql', import.meta.url), 'utf8');
let db;

const prop = async (key, pref, prefName, muni, scope = 'target') => {
  const r = await db.query(
    `insert into re_properties (property_key, address_raw, pref_code, pref_name, muni_code, addr_precision, property_type, scope, is_test)
     values ($1, 'テスト', $2, $3, $4, 'city', 'kodate', $5, true) returning property_id`,
    [key, pref, prefName, muni, scope],
  );
  const pid = r.rows[0].property_id;
  await db.query(
    `insert into re_property_observations (property_id, obs_key, observed_at, researcher, kind, verdict, is_test)
     values ($1, 'test:k1', now(), 'hawk', 'first', 'hold', true)`,
    [pid],
  );
  return pid;
};
const scopeOf = async (pid) =>
  (await db.query(`select scope, scope_is_draft, area_priority, in_planning_sheet from v_re_prop_latest where property_id=$1`, [pid])).rows[0];

before(async () => {
  db = new PGlite();
  await db.exec(`create role anon nologin; create role authenticated nologin; create role service_role nologin bypassrls;
                 grant usage on schema public to anon, authenticated, service_role;`);
  await db.exec(BASE);
  // 前の印（岐阜＝reference）が入った状態から置き換える
  await prop('test:gifu-old', '21', '岐阜県', '21201', 'reference');
  await db.exec(SQL);
  await db.exec(SQL); // 何度当てても同じ
});

test('下書きの一覧: 3県の市町村（区を除く）すべて対象・下書き・決めた人は空', async () => {
  const r = await db.query(`select count(*)::int n,
      count(*) filter (where scope='target')::int t,
      count(*) filter (where is_draft and decided_on is null and decided_by is null)::int d,
      count(*) filter (where in_planning_sheet)::int sheet
    from re_target_areas`);
  assert.equal(r.rows[0].n, 125); // 141 − 名古屋市の16区
  assert.equal(r.rows[0].t, 125);
  assert.equal(r.rows[0].d, 125);
  assert.equal(r.rows[0].sheet, 16);
  const ward = await db.query(`select count(*)::int c from re_target_areas where muni_code='23114'`);
  assert.equal(ward.rows[0].c, 0);
});

test('出典は行ごと。シートの市にはシートの出典、ホークの市名には Grok 条件の出典', async () => {
  const one = async (c) => (await db.query(`select sources from re_target_areas where muni_code=$1`, [c])).rows[0].sources;
  const docs = (s) => s.map((x) => x.doc);
  assert.ok(docs(await one('23202')).some((d) => d.includes('プランニングシート'))); // 岡崎市
  assert.ok(docs(await one('23100')).some((d) => d.includes('grok_property_search_criteria'))); // 名古屋市
  assert.ok(!docs(await one('23100')).some((d) => d.includes('プランニングシート')));
  for (const s of [await one('24562')]) assert.equal(s.length, 2); // 県単位の決定（12/3・12/5）だけ
});

test('下書きのまま確定にはできない（決めた日・人が要る）', async () => {
  await assert.rejects(() => db.query(`update re_target_areas set is_draft=false where muni_code='23202'`));
});

test('view の scope: 一覧の中は対象、区は親の市で決まる、仮の印は消える', async () => {
  const old = (await db.query(`select property_id from re_properties where property_key='test:gifu-old'`)).rows[0].property_id;
  assert.equal((await scopeOf(old)).scope, 'target');
  const ward = await prop('test:ward', '23', '愛知県', '23114');
  const w = await scopeOf(ward);
  assert.equal(w.scope, 'target');
  assert.equal(w.area_priority, 1);
  assert.equal(w.scope_is_draft, true);
});

test('view の scope: 一覧の外は参考、3県で自治体コードが無いのは未判定', async () => {
  await db.query(`update re_target_areas set scope='reference' where muni_code='24201'`);
  const tsu = await prop('test:tsu', '24', '三重県', '24201');
  assert.equal((await scopeOf(tsu)).scope, 'reference');
  await db.query(`delete from re_target_areas where muni_code='24202'`);
  const yok = await prop('test:yok', '24', '三重県', '24202');
  assert.equal((await scopeOf(yok)).scope, 'reference');
  const nocode = await prop('test:nocode', '23', '愛知県', null);
  assert.equal((await scopeOf(nocode)).scope, 'unknown');
  const out = await prop('test:out', '27', '大阪府', null);
  assert.equal((await scopeOf(out)).scope, 'reference');
});

test('anon / authenticated は読めない', async () => {
  const r = await db.query(`select has_table_privilege('anon', 're_target_areas', 'select') a,
                                   has_table_privilege('authenticated', 'v_re_prop_latest', 'select') b,
                                   has_table_privilege('service_role', 'v_re_prop_latest', 'select') c`);
  assert.deepEqual(r.rows[0], { a: false, b: false, c: true });
});

test('確定（12/11 回答）: 125行とも下書きを外し、決めた日・人と回答の出典が付く。2回当てても出典は1つ', async () => {
  const CONFIRM = readFileSync(new URL('../supabase/migrations/20261213_re_target_areas_confirm.sql', import.meta.url), 'utf8');
  const fresh = new PGlite();
  await fresh.exec(`create role anon nologin; create role authenticated nologin; create role service_role nologin bypassrls;
                    grant usage on schema public to anon, authenticated, service_role;`);
  await fresh.exec(BASE);
  await fresh.exec(SQL);
  await fresh.exec(CONFIRM);
  await fresh.exec(CONFIRM);
  const r = await fresh.query(`select count(*)::int n,
      count(*) filter (where not is_draft and decided_on = '2026-12-11' and decided_by = '松野さん（owner）')::int ok,
      count(*) filter (where scope = 'target')::int t,
      max((select count(*) from jsonb_array_elements(sources) s where s->>'by' = '松野さん（owner）'))::int answers
    from re_target_areas`);
  assert.deepEqual(r.rows[0], { n: 125, ok: 125, t: 125, answers: 1 });
  const sheet = await fresh.query(`select count(*)::int c from re_target_areas where in_planning_sheet`);
  assert.equal(sheet.rows[0].c, 16);
});
