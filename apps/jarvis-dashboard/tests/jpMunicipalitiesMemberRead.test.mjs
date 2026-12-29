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

before(async () => {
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
});

test('当てる前: 名簿の人でも permission denied（本番で起きた失敗）', async () => {
  await as('authenticated', OWNER, () => assert.rejects(() => db.query(CITIES), /permission denied for table jp_municipalities/));
});

test('当てた後（2回当てる）: 名簿の人は全部、名簿に無い人は0件、anon は拒否', async () => {
  await db.exec(READ);
  await db.exec(READ);
  const all = (await db.query(CITIES)).rows;
  assert.ok(all.length > 100);
  for (const uid of [OWNER, BOT]) {
    assert.deepEqual((await as('authenticated', uid, () => db.query(CITIES))).rows, all);
  }
  assert.equal((await as('authenticated', STRANGER, () => db.query(CITIES))).rows.length, 0);
  await as('anon', '', () => assert.rejects(() => db.query(CITIES), /permission denied/));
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
