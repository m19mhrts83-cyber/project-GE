// 自治体コード表の読み取り（アイテム724）を PGlite で確かめる。名簿の人だけが読め、書けない。台帳の表は閉じたまま。
import { test, before } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { PGlite } from '@electric-sql/pglite';

const mig = (f) => readFileSync(new URL(`../supabase/migrations/${f}`, import.meta.url), 'utf8');
const BASE = mig('20261211_re_property_db.sql');
const READ = mig('20261228_jp_municipalities_member_read.sql');
const OWNER = '00000000-0000-4000-8000-000000000001';
const BOT = '00000000-0000-4000-8000-000000000002';
const STRANGER = '00000000-0000-4000-8000-000000000003';
// lib/hoshitoriLoad.ts と同じ問い合わせ
const CITIES = 'select pref_name, city_name from jp_municipalities where ward_name is null order by muni_code';
let db;

async function as(role, uid, fn) {
  await db.query(`select set_config('test.uid', $1, false)`, [uid]);
  await db.exec(`set role ${role}`);
  try {
    return await fn();
  } finally {
    await db.exec('reset role');
  }
}

async function freshDb() {
  db = new PGlite();
  await db.exec(`create role anon nologin; create role authenticated nologin; create role service_role nologin bypassrls;
    grant usage on schema public to anon, authenticated, service_role;
    create schema auth; grant usage on schema auth to anon, authenticated, service_role;
    create table auth.users (id uuid primary key);
    create function auth.uid() returns uuid language sql stable as $$ select nullif(current_setting('test.uid', true), '')::uuid $$;`);
  await db.exec(mig('20261129_app_members_a_table.sql'));
  await db.exec(`insert into auth.users values ('${OWNER}'), ('${BOT}'), ('${STRANGER}');
    insert into private.app_members (user_id, role) values ('${OWNER}', 'owner'), ('${BOT}', 'bot');`);
  await db.exec(BASE);
}

const policies = async () => (await db.query(
  `select policyname, cmd, roles::text roles, qual from pg_policies where schemaname = 'public' and tablename = 'jp_municipalities'`)).rows;

/** 当てた後の形: policy は1件だけ。名簿の人は全部、名簿に無い人は0件、anon と書き込みは拒否 */
async function assertMembersOnly() {
  const pol = await policies();
  assert.equal(pol.length, 1);
  assert.equal(pol[0].policyname, 'jp_municipalities_members_read');
  assert.equal(pol[0].cmd, 'SELECT');
  assert.equal(pol[0].roles, '{authenticated}');
  assert.match(pol[0].qual, /private\.app_is_member\(\)/);
  const all = (await db.query(CITIES)).rows;
  assert.ok(all.length > 100);
  for (const uid of [OWNER, BOT]) {
    assert.deepEqual((await as('authenticated', uid, () => db.query(CITIES))).rows, all);
  }
  assert.equal((await as('authenticated', STRANGER, () => db.query(CITIES))).rows.length, 0);
  await as('anon', '', () => assert.rejects(() => db.query(CITIES), /permission denied/));
  await as('authenticated', OWNER, async () => {
    for (const q of ['update jp_municipalities set city_name = city_name', 'delete from jp_municipalities',
      `insert into jp_municipalities (muni_code, pref_code, pref_name, city_name) values ('99999', '99', 'x', 'x')`]) {
      await assert.rejects(() => db.query(q), /permission denied/);
    }
  });
}

before(freshDb);

test('当てる前: 名簿の人でも permission denied（本番で起きた失敗）', async () => {
  await as('authenticated', OWNER, () => assert.rejects(() => db.query(CITIES), /permission denied for table jp_municipalities/));
});

test('権限が無い状態から当てる（2回当てても同じ）', async () => {
  for (let i = 0; i < 2; i += 1) {
    await db.exec(READ);
    await assertMembersOnly();
  }
});

test('付くのは authenticated の select だけ。書けず、台帳の表は閉じたまま', async () => {
  const { rows } = await db.query(`select r, p from unnest(array['anon','authenticated']) r,
    unnest(array['SELECT','INSERT','UPDATE','DELETE','TRUNCATE','REFERENCES','TRIGGER']) p
    where has_table_privilege(r, 'public.jp_municipalities', p)`);
  assert.deepEqual(rows, [{ r: 'authenticated', p: 'SELECT' }]);
  await as('authenticated', OWNER, async () => {
    await assert.rejects(() => db.query(`update jp_municipalities set city_name = city_name`), /permission denied/);
    for (const t of ['re_properties', 're_property_observations', 're_property_deal_links', 'v_re_prop_latest']) {
      await assert.rejects(() => db.query(`select 1 from ${t} limit 1`), /permission denied/);
    }
  });
});

test('本番の 12/29 の状態（using (true) の policy と grant）から当てる（2回当てても同じ）', async () => {
  await freshDb();
  await db.exec(`grant select on table public.jp_municipalities to authenticated;
    create policy jp_municipalities_select_authenticated on public.jp_municipalities for select to authenticated using (true);`);
  // 当てる前は、名簿に無い人にも全部見えている
  assert.ok((await as('authenticated', STRANGER, () => db.query(CITIES))).rows.length > 100);
  for (let i = 0; i < 2; i += 1) {
    await db.exec(READ);
    await assertMembersOnly();
  }
});
