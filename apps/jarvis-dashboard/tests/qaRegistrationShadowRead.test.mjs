// アイテム745: 登録人数の読み口（神大家AIナビの DB）。migration を PGlite に当てて確かめる。値は架空。
import { test, before } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { createHash } from "node:crypto";
import { PGlite } from "@electric-sql/pglite";

const read = (f) => readFileSync(new URL(f, import.meta.url), "utf8");
const MIGRATION = read("../../kamiooya-qa-web/supabase/migrations/20270104_qa_registration_shadow_read.sql");
const DROP = read("../../kamiooya-qa-web/supabase/rollback/20270104_qa_registration_shadow_read_drop.sql");
const DAILY = read("../../kamiooya-qa-web/supabase/migrations/20261227_qa_registration_daily.sql");
const TOKEN = "s".repeat(64);
let db;

const as = async (role, q, token) => {
  await db.query("select set_config('request.headers', $1, false)", [token ? JSON.stringify({ "x-shadow-token": token }) : ""]);
  await db.exec(`set role ${role}`);
  try { return (await db.query(q)).rows; } finally { await db.exec("reset role"); }
};
const call = async (token) => (await as("anon", "select public.qa_registration_shadow_read() as r", token))[0].r;

before(async () => {
  db = new PGlite();
  await db.exec(`create role anon nologin; create role authenticated nologin; create role service_role nologin bypassrls;
    create role supa_postgres login createrole createdb bypassrls;
    grant anon, authenticated, service_role to supa_postgres with admin option;
    alter database postgres owner to supa_postgres;
    set session authorization supa_postgres;
    grant usage on schema public to anon, authenticated, service_role;
    alter default privileges in schema public grant all on tables to anon, authenticated, service_role;
    alter default privileges in schema public grant execute on functions to anon, authenticated, service_role;`);
  await db.exec(DAILY);
  await db.exec(`
    create table public.qa_application_auto_approvals (user_id text primary key, key_hash text, status text, created_at timestamptz default now(), approved_at timestamptz);
    create table public.qa_application_meta (id int primary key, auto_approve jsonb);
    alter table public.qa_application_auto_approvals enable row level security;
    alter table public.qa_application_meta enable row level security;
    insert into public.qa_registration_daily (day, total, active, pending, stopped)
      select date '2026-01-01' + g, 3, 1, 1, 1 from generate_series(0, 6) g;
    insert into public.qa_application_auto_approvals (user_id, key_hash, status) values ('secret-user', 'secret-hash', 'approved');
    insert into public.qa_application_meta values (1, '{"mode":"on","note":"secret-note"}');`);
  await db.exec(MIGRATION);
  await db.exec(MIGRATION); // 当て直しても同じ
  await db.query("insert into shadow745_private.tokens (token_sha256) values ($1)", [createHash("sha256").update(TOKEN).digest("hex")]);
});

test("鍵が無い・違う時は何も返さない", async () => {
  for (const t of [null, "x".repeat(64), "short"]) assert.deepEqual(await call(t), { ok: false, kind: "not_authorized" });
});

test("件数と時刻だけを返し、ID や文は出ない", async () => {
  const r = await call(TOKEN);
  assert.equal(r.ok, true);
  assert.equal(r.days.length, 5);
  assert.deepEqual(Object.keys(r.days[0]).sort(), ["active", "day", "pending", "recorded_at", "stopped", "total"]);
  assert.deepEqual(Object.keys(r.sheet_approvals[0]).sort(), ["created_at", "status"]);
  assert.equal(r.mode, "on");
  assert.doesNotMatch(JSON.stringify(r), /secret/);
});

test("読む以外のことはできない", async () => {
  for (const q of ["select * from public.qa_registration_daily", "select * from shadow745_private.v_days",
    "insert into public.qa_registration_daily (day,total,active,pending,stopped) values ('2026-02-01',0,0,0,0)"]) {
    await assert.rejects(as("anon", q, TOKEN), /permission denied/);
  }
  for (const q of ["select * from public.qa_application_auto_approvals", "delete from shadow745_private.v_days",
    "select * from shadow745_private.tokens"]) {
    await assert.rejects(as("shadow745_reader", q), /permission denied/);
  }
});

test("消す SQL で口が無くなり、元の表は残る", async () => {
  await db.exec(DROP);
  await assert.rejects(call(TOKEN), /does not exist/);
  assert.equal((await db.query("select count(*)::int as n from public.qa_registration_daily")).rows[0].n, 7);
});
