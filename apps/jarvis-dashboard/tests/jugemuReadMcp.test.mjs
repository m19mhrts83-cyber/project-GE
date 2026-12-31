// ジュゲムの読むだけの MCP。実際の migration を、本番と同じ「superuser でない postgres」で PGlite に当て、入口から通す。鍵は架空。
import { test, before, beforeEach, afterEach } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { createHash } from "node:crypto";
import { PGlite } from "@electric-sql/pglite";
import { handleJugemuReadMcp, resetForTest, PER_MINUTE } from "../lib/jugemuReadMcp.ts";

const sql = (f) => readFileSync(new URL(`../supabase/${f}`, import.meta.url), "utf8");
const MIGRATION = sql("migrations/20270101_jugemu_read.sql");
const DROP = sql("rollback/20270101_jugemu_read_drop.sql");
const MCP = "m".repeat(64);
const TOKEN = "t".repeat(64);
const SECRET = "外に出ない文";
const VIEWS = ["agent_handoffs", "ai_token_usage", "deal_stall_113_runs", "integrity_checks", "kpi_weekly_counts", "mac_watch_status",
  "owner_decision_counts", "property_research_117_runs", "property_research_runs", "red_signal_stage", "red_signals", "schedule_heartbeats", "watch_status_ops"];
const RUN = `run_date date default (now() at time zone 'Asia/Tokyo')::date, planned_owner text default 'orca', holder text default 'orca', is_proxy boolean default false,
  trigger text default 'manual', mode text default 'apply', targets int, passed int, held int, imported int, inserted int, updated int, import_failed int, b_lane int,
  result text default 'success', is_test boolean default false, started_at timestamptz, finished_at timestamptz, reason text default '${SECRET}', payload jsonb default '{"x":"${SECRET}"}'`;
const BASE = `
  create table public.schedule_heartbeats (day date, job_id text, source text, kind text, room text, interval_min int, runs int, woke int, fails int, seen int,
    last_run_at timestamptz, last_result text, next_due_at timestamptz, state text, streak_days int, label text default '${SECRET}', note text default '${SECRET}');
  create table public.red_signals (id text, signal_key text default '${SECRET}', agent_no text, role_name text, room text, first_red_on date, last_red_on date, run_days int, red_days int,
    red_posts int, is_open boolean, closed_on date, over_line boolean, runs_total int, updated_at timestamptz, latest_line text default '${SECRET}');
  create table public.red_signal_stage (signal_id text, stage text, next_look_on date, updated_at timestamptz, note text default '${SECRET}');
  create table public.integrity_checks (check_date date, check_group text, check_name text, status text, auto_fixed boolean, fixed_at timestamptz, detail text default '${SECRET}');
  create table public.kpi_weekly_counts (topic text, week_start date, metric text, route text, is_test boolean, state text, numerator bigint, denominator bigint,
    value double precision, reason text, counted_at timestamptz, note text default '${SECRET}');
  create table public.ai_token_usage_daily (day date, provider text, model text, lane text, unit_label text default '${SECRET}', bot text, measure text, requests int, sub_requests int,
    input_new bigint, cache_write bigint, cache_read bigint, output bigint, reasoning bigint);
  create table public.agent_handoffs (happened_at timestamptz default now(), kind text, task text default '${SECRET}', from_agent text, to_agent text, model text, reason text default '${SECRET}',
    result text, until_at timestamptz, is_test boolean);
  create table public.property_research_runs (agent text default 'orca', ingest_state text, ${RUN});
  create table public.property_research_117_runs (executor text default 'orca', ${RUN});
  create table public.deal_stall_113_runs (day date, ran_at timestamptz, trigger text, status text, targets int, not_target int, stalled int, high int, mid int, low int, due int,
    viewing_overdue int, no_date int, items jsonb, head_line text default '${SECRET}');
  create table public.owner_decisions (decided_at timestamptz default now(), surface text, action text, subject text default '${SECRET}');
  create table public.watch_status (id text, category text, title text default '${SECRET}', level text, status text, checked_at timestamptz, updated_at timestamptz);
  create table public.mac_watch_status (check_id text, notified_state text, state_changed_at timestamptz, updated_at timestamptz);
  create table public.triage_items (id text default '${SECRET}');`;
const TODAY = "(now() at time zone 'Asia/Tokyo')::date";
const SEED = `
  insert into public.schedule_heartbeats (day, job_id, room, source) select ${TODAY} - g, 'gha:x.yml', '300', 'collector' from generate_series(0, 120) g;
  insert into public.schedule_heartbeats (day, job_id, room) values (${TODAY}, '${SECRET}', '${SECRET}');
  insert into public.red_signals (id, agent_no, room) values ('0123456789ab', '318', '300'); insert into public.red_signal_stage (signal_id) values ('0123456789ab');
  insert into public.integrity_checks (check_date, check_name) values (${TODAY}, 'owner_decisions:slack*');
  insert into public.kpi_weekly_counts (week_start, topic, state) values (${TODAY}, 'question', 'unmeasured');
  insert into public.ai_token_usage_daily (day, provider, model, lane, bot, output) values (${TODAY}, 'codex', 'gpt-6.1-sol', 'worker', '300', 2), (${TODAY}, 'codex', 'gpt-6.1-sol', 'worker', '300', 3), (${TODAY}, 'codex', '${SECRET}', 'worker', '${SECRET}', 3);
  insert into public.agent_handoffs (kind, from_agent, to_agent, model, result) values ('handoff', 'ホーク', '${SECRET}', '${SECRET}', '${SECRET}'), ('handoff', 'ホーク', 'Orca', 'Claude Sonnet', 'done');
  insert into public.property_research_runs default values; insert into public.property_research_117_runs default values;
  insert into public.deal_stall_113_runs (day) values (${TODAY});
  insert into public.owner_decisions (surface, action) values ('triage', 'done'), ('triage', 'done'), ('${SECRET}', '${SECRET}');
  insert into public.watch_status (id, category) values ('gha', 'ops'), ('${SECRET}', 'ops'), ('hidden_property', 'properties');
  insert into public.red_signals (id, agent_no, role_name, room) values ('${SECRET}', '${SECRET}', '${SECRET}', '${SECRET}');
  insert into public.red_signal_stage (signal_id) values ('${SECRET}');
  insert into public.integrity_checks (check_date, check_group, check_name) values (${TODAY}, '${SECRET}', '${SECRET}');
  insert into public.watch_status (id, category, level) values ('gha_ok', 'ops', 'ok'), ('gha_bad', 'ops', '${SECRET}');
  insert into public.mac_watch_status (check_id) values ('mac'), ('${SECRET}'); insert into public.triage_items default values;`;
let db;
let calls;
let logs;
const realError = console.error;
const as = async (role, q, params) => {
  await db.exec(`set role ${role}`);
  try { return (await db.query(q, params)).rows; } finally { await db.exec("reset role"); }
};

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
  await db.exec(BASE);
  await db.exec("do $$ declare t text; begin for t in select tablename from pg_tables where schemaname = 'public' loop execute format('alter table public.%I enable row level security', t); end loop; end $$;");
  await db.exec(SEED);
  await db.exec(MIGRATION);
  await db.exec(MIGRATION); // 当て直しても同じ
  await db.query("insert into jugemu_private.tokens (label, token_sha256) values ('test', $1)", [createHash("sha256").update(TOKEN).digest("hex")]);
});

beforeEach(() => {
  resetForTest();
  calls = [];
  logs = [];
  console.error = (...a) => logs.push(a.join(" "));
  Object.assign(process.env, {
    NEXT_PUBLIC_SUPABASE_URL: "https://example.test", NEXT_PUBLIC_SUPABASE_ANON_KEY: "publishable-dummy",
    JUGEMU_READ_MCP_KEY_JARVIS: MCP, JUGEMU_READ_TOKEN_JARVIS: TOKEN,
  });
  for (const n of ["JUGEMU_READ_MCP_DISABLE", "ASK_LEDGER_MCP_KEY_JUGEMU"]) delete process.env[n];
});
afterEach(() => {
  console.error = realError;
  for (const k of [MCP, TOKEN]) assert.ok(!logs.join("\n").includes(k));
});

/** PostgREST の代わり。anon になって jugemu_read だけを呼ぶ */
const viaDb = async (url, init) => {
  calls.push({ url: String(url), init });
  const b = JSON.parse(init.body);
  await db.query("select set_config('request.headers', $1, false)", [JSON.stringify({ "x-jugemu-token": init.headers["x-jugemu-token"] })]);
  const names = Object.keys(b);
  return Response.json((await as("anon", `select public.jugemu_read(${names.map((n, i) => `${n} => $${i + 1}`)}) r`, names.map((n) => b[n])))[0].r);
};
const send = (body, { key = MCP, headers, project = "jarvis", method = "POST", query = "", fetcher = viaDb } = {}) =>
  handleJugemuReadMcp(new Request(`https://dash.test/api/jugemu-read/${project}/mcp${query}`, {
    method, headers: headers ?? { Authorization: `Bearer ${key}` }, ...(method === "POST" ? { body: JSON.stringify(body) } : {}),
  }), project, fetcher);
const call = async (name, args = {}, opts) => {
  const { result } = await (await send({ jsonrpc: "2.0", id: 1, method: "tools/call", params: { name, arguments: args } }, opts)).json();
  return { isError: result.isError === true, ...JSON.parse(result.content[0].text) };
};
const LIST = { jsonrpc: "2.0", id: 1, method: "tools/list" };

test("鍵なし・違う鍵・URL の鍵・DB の鍵・使い回し・短い鍵は 401、知らないプロジェクトは 404", async () => {
  assert.equal((await send(LIST, { headers: {} })).status, 401);
  assert.equal((await send(LIST, { headers: {}, query: `?key=${MCP}` })).status, 401);
  assert.equal((await send(LIST, { headers: {}, method: "GET" })).status, 401);
  for (const key of ["x".repeat(64), TOKEN]) assert.equal((await send(LIST, { key })).status, 401);
  for (const project of ["unknown", "constructor"]) assert.equal((await send(LIST, { project })).status, 404);
  process.env.ASK_LEDGER_MCP_KEY_JUGEMU = MCP;
  assert.equal((await send(LIST)).status, 401);
  assert.equal((await send(LIST)).status, 401);
  assert.deepEqual(logs, ['[jugemu-read-mcp] {"project":"jarvis","reason":"entry_key_reused"}']);
  delete process.env.ASK_LEDGER_MCP_KEY_JUGEMU;
  assert.equal((await send(LIST, { method: "GET" })).status, 405);
  process.env.JUGEMU_READ_MCP_KEY_JARVIS = "short";
  assert.equal((await send(LIST, { key: "short" })).status, 401);
  process.env.JUGEMU_READ_MCP_KEY_JARVIS = MCP;
  process.env.JUGEMU_READ_MCP_DISABLE = "1";
  assert.equal((await send(LIST)).status, 503);
  assert.equal(calls.length, 0);
});

test("道具は読みの3つだけ。一覧は許した13のビュー", async () => {
  const { result } = await (await send(LIST)).json();
  assert.deepEqual(result.tools.map((t) => [t.name, t.annotations.readOnlyHint, t.inputSchema.additionalProperties]), [["list_views", true, false], ["read_view", true, false], ["lookup_decision", true, false]]);
  const r = await call("list_views");
  assert.equal(r.isError, false);
  assert.deepEqual(r.views.map((v) => v.view), VIEWS);
  assert.ok(!r.views.find((v) => v.view === "agent_handoffs").columns.includes("task"));
});

test("全部のビューが読め、自由文は1つも出ない。集計と other への置き換えも効く", async () => {
  const rows = {};
  for (const { view, columns } of (await call("list_views")).views) {
    const r = await call("read_view", { view });
    assert.equal(r.isError, false, view);
    assert.ok(r.rows.length > 0, view);
    assert.deepEqual(Object.keys(r.rows[0]).sort(), [...columns].sort(), view);
    assert.ok(!JSON.stringify(r).includes(SECRET), view);
    rows[view] = r.rows;
  }
  assert.equal(rows.ai_token_usage.find((x) => x.bot === "300").output, 5);
  assert.equal(rows.owner_decision_counts.find((x) => x.surface === "triage").decisions, 2);
  assert.deepEqual(rows.watch_status_ops.map((x) => x.id).sort(), ["gha", "gha_bad", "gha_ok", "other"]);
  // 値の制約が無い列: 外れた値は other、決まった形の値はそのまま
  for (const [view, column, kept] of [["red_signals", "id", "0123456789ab"], ["red_signals", "agent_no", "318"], ["red_signals", "room", "300"], ["red_signal_stage", "signal_id", "0123456789ab"],
    ["integrity_checks", "check_group", null], ["integrity_checks", "check_name", "owner_decisions:slack*"], ["ai_token_usage", "model", "gpt-6.1-sol"],
    ["watch_status_ops", "level", "ok"], ["mac_watch_status", "check_id", "mac"]]) {
    const got = rows[view].map((x) => x[column]);
    assert.ok(got.includes("other"), `${view}.${column}`);
    if (kept) assert.ok(got.includes(kept), `${view}.${column}`);
  }
  assert.ok(rows.red_signals.every((x) => !("role_name" in x)));
  assert.ok(rows.agent_handoffs.some((x) => x.to_agent === "other" && x.model === "other" && x.result === "other"));
  assert.ok(rows.agent_handoffs.some((x) => x.to_agent === "Orca" && x.model === "Claude Sonnet" && x.result === "done"));
  assert.deepEqual([...new Set(calls.map((c) => c.url))], ["https://example.test/rest/v1/rpc/jugemu_read"]);
  assert.ok(calls.every((c) => !("Authorization" in c.init.headers) && c.init.redirect === "error"));
});

test("期間・件数・続き。続きを全部つなぐと抜けも重なりも無い", async () => {
  const view = "schedule_heartbeats";
  assert.equal((await call("read_view", { view })).rows.length, 32); // 31日＋同じ日のもう1行
  const day = (n) => new Date(Date.now() + 9 * 36e5 - n * 864e5).toISOString().slice(0, 10);
  const span = { view, from: day(91), to: day(0) };
  const all = (await call("read_view", { ...span, limit: 200 })).rows;
  assert.equal(all.length, 93);
  const paged = [];
  let offset = 0;
  while (offset !== null) {
    const r = await call("read_view", { ...span, limit: 40, offset });
    paged.push(...r.rows);
    offset = r.next_offset;
  }
  assert.deepEqual(paged, all);
  for (const [from, to] of [[day(92), day(0)], [day(0), day(1)]]) {
    const r = await call("read_view", { view, from, to });
    assert.deepEqual([r.isError, r.kind], [true, "invalid_period"]);
  }
  assert.equal((await call("read_view", { view: "red_signals", from: day(1) })).kind, "period_not_supported");
});

test("許していない表・列・余計な項目・SQL は断る", async () => {
  for (const view of ["triage_items", "owner_decisions", "tokens", "catalog", "v_red_signals"]) {
    const r = await call("read_view", { view });
    assert.deepEqual([r.isError, r.kind, r.rows], [true, "view_not_allowed", undefined], view);
  }
  const before = calls.length;
  for (const a of [{}, { view: "red_signals; drop table x" }, { view: "public.users" }, { view: "red_signals", columns: "*" }, { view: "red_signals", limit: 201 },
    { view: "red_signals", limit: "1" }, { view: "red_signals", offset: -1 }, { view: "agent_handoffs", from: "2026-02-30" }]) {
    assert.equal((await call("read_view", a)).kind, "invalid_arguments", JSON.stringify(a));
  }
  for (const n of ["execute_sql", "write", "ask_ledger_take"]) assert.equal((await call(n)).kind, "unknown_tool");
  assert.equal(calls.length, before);
});

test("DB: anon は関数の実行だけ。jugemu_reader はビューの外を読めず、どこにも書けない", async () => {
  for (const role of ["anon", "authenticated", "service_role"]) {
    await assert.rejects(as(role, "select * from jugemu_private.v_red_signals"), /permission denied/);
    await assert.rejects(as(role, "select * from jugemu_private.tokens"), /permission denied/);
    await assert.rejects(as(role, `select jugemu_private.token_ok('${TOKEN}')`), /permission denied/);
  }
  for (const role of ["authenticated", "service_role"]) await assert.rejects(as(role, "select public.jugemu_read()"), /permission denied/);
  // 持ち主の権限を、superuser の目で1つずつ見る
  await db.exec("set session authorization postgres");
  const [f] = (await db.query("select pg_get_userbyid(proowner) o, prosecdef, provolatile::text v from pg_proc where proname = 'jugemu_read'")).rows;
  assert.deepEqual([f.o, f.prosecdef, f.v], ["jugemu_reader", true, "s"]);
  const [r] = (await db.query("select rolcanlogin l, rolsuper s, rolbypassrls b, rolcreaterole c from pg_roles where rolname = 'jugemu_reader'")).rows;
  assert.deepEqual(r, { l: false, s: false, b: false, c: false });
  assert.equal((await db.query("select has_schema_privilege('jugemu_reader', 'public', 'create') p")).rows[0].p, false);
  // migration の後に postgres 側へ残るのは、作った時の admin だけ（役割になる・権限を引き継ぐ道は無い）
  assert.equal((await db.query("select count(*)::int n from pg_auth_members where roleid = 'jugemu_reader'::regrole and (inherit_option or set_option)")).rows[0].n, 0);
  const can = (await db.query(`select n.nspname || '.' || c.relname t, p from pg_class c join pg_namespace n on n.oid = c.relnamespace,
    unnest(array['select','insert','update','delete','truncate']) p
    where n.nspname in ('public', 'jugemu_private') and c.relkind in ('r', 'v') and has_table_privilege('jugemu_reader', c.oid, p) order by 1`)).rows;
  assert.deepEqual([...new Set(can.map((x) => x.p))], ["select"]);
  assert.deepEqual(can.map((x) => x.t).sort(), ["jugemu_private.catalog", ...VIEWS.map((v) => `jugemu_private.v_${v}`)].sort());
  // 役割になれたことを先に確かめる。なれないまま permission denied で合格させない
  assert.equal((await as("jugemu_reader", "select current_user::text u"))[0].u, "jugemu_reader");
  assert.ok((await as("jugemu_reader", "select * from jugemu_private.v_mac_watch_status")).length > 0);
  for (const q of ["insert into public.triage_items default values", "update public.red_signals set id = 'b'", "delete from public.owner_decisions",
    "update jugemu_private.v_red_signals set is_open = false", "delete from jugemu_private.v_mac_watch_status", "select * from public.triage_items", "select * from jugemu_private.tokens", "create table public.x (a int)"]) {
    await assert.rejects(as("jugemu_reader", q), /permission denied for (table|view|schema)/, q);
  }
  await db.exec("set session authorization supa_postgres");
});

test("DB の鍵が違う・止めた・無い時は読めないと返し、0件とは返さない", async () => {
  const kind = async () => { const r = await call("read_view", { view: "red_signals" }); return [r.isError, r.kind, r.reason, r.rows]; };
  process.env.JUGEMU_READ_TOKEN_JARVIS = "z".repeat(64);
  assert.deepEqual(await kind(), [true, "unreadable", "token_rejected", undefined]);
  delete process.env.JUGEMU_READ_TOKEN_JARVIS;
  assert.deepEqual(await kind(), [true, "unreadable", "not_configured", undefined]);
  process.env.JUGEMU_READ_TOKEN_JARVIS = TOKEN;
  await db.exec("update jugemu_private.tokens set revoked_at = now()");
  assert.deepEqual(await kind(), [true, "unreadable", "token_rejected", undefined]);
  await db.exec("update jugemu_private.tokens set revoked_at = null");
  assert.equal((await kind())[0], false);
  await assert.rejects(db.query("insert into jugemu_private.tokens (label, token_sha256) values ('空', $1)", [createHash("sha256").update("").digest("hex")]), /check constraint/);
});

test("HTTP の失敗・形の違う返事・ほかのプロジェクトの返事は信じず、鍵も出さない", async () => {
  const args = { view: "red_signals" };
  const ok = { ok: true, project: "jarvis", view: "red_signals", rows: [] };
  for (const [fetcher, reason] of [
    [async () => new Response("x", { status: 500 }), "http_error"],
    [async () => new Response("x"), "bad_response"],
    [async () => Response.json([]), "bad_response"],
    [async () => Response.json({ ...ok, project: "kamiooya" }), "bad_response"],
    [async () => Response.json({ ...ok, rows: null }), "bad_response"],
    [async () => { throw new Error(`fetch failed ${TOKEN}`); }, "network"],
    [async () => { throw new DOMException("x", "TimeoutError"); }, "timeout"],
  ]) {
    const r = await call("read_view", args, { fetcher });
    assert.deepEqual([r.isError, r.kind, r.reason], [true, "unreadable", reason]);
    assert.ok(!JSON.stringify(r).includes(TOKEN));
  }
});

test("1分の上限を超えたら DB を呼ばない", async () => {
  const fetcher = async () => { calls.push(1); return Response.json({ ok: true, project: "jarvis", views: [] }); };
  for (let i = 0; i < PER_MINUTE; i++) assert.equal((await call("list_views", {}, { fetcher })).isError, false);
  assert.equal((await call("list_views", {}, { fetcher })).kind, "rate_limited");
  assert.equal(calls.length, PER_MINUTE);
});

test("middleware は2つの道だけを、丸ごとの一致で通す", () => {
  const m = readFileSync(new URL("../middleware.ts", import.meta.url), "utf8");
  assert.ok(m.includes('path === "/api/jugemu-read/jarvis/mcp"'));
  assert.ok(m.includes('path === "/api/jugemu-read/kamiooya/mcp"'));
  assert.equal(m.match(/jugemu-read/g).length, 2);
});

test("賃貸のビュー: 合計・明細とも、自由文・番号を出さず、外すと13に戻る（アイテム673）", async () => {
  await db.exec(`set session authorization supa_postgres;
    create table public.kurashift_mq_period_facts (business_line text, entity text, period_month date, scenario_kind text, plan_variant_id text default '', pq numeric, vq numeric, f numeric,
      f_annual numeric, cash_in numeric, cash_out numeric, note text default '${SECRET}', updated_at timestamptz);
    create table public.kurashift_finance_transactions (txn_date date, category text default '${SECRET}', subcategory text, description text default '${SECRET}', memo text default '${SECRET}',
      from_account text, to_account text, income_jpy numeric default 0, expense_jpy numeric default 0, entity text, kind text);
    create table public.kurashift_mq_monthly_bs_snapshots (unit text, as_of_month text, data_through date, partial boolean, diff_jpy numeric, revision int, lines jsonb default '{"x":"${SECRET}"}',
      note text default '${SECRET}', created_at timestamptz);
    insert into public.kurashift_mq_period_facts (business_line, entity, period_month, scenario_kind, pq) values ('realestate', 'personal', '2026-02-01', 'actual', 1), ('ai', 'personal', '2026-02-01', 'actual', 2),
      ('realestate', 'personal', '2025-12-01', 'actual', 3), ('realestate', 'personal', '2026-02-01', 'plan', 4);
    insert into public.kurashift_finance_transactions (txn_date, subcategory, from_account, expense_jpy, entity, kind) values
      (${TODAY}, '[不]修繕費(法人)', '★架空銀行 見本支店 普通 ****999', 10, 'corporate', 'rental_expense'), (${TODAY}, '[不]修繕費(法人)', '見本カード -9999', 5, 'corporate', 'rental_expense'),
      (${TODAY}, '${SECRET}', '${SECRET}', 7, 'corporate', 'rental_expense'), (${TODAY}, '食費', '-', 100, 'personal', 'other_expense'), ('2025-12-31', '経費(法人)', '-', 200, 'corporate', 'rental_expense');
    insert into public.kurashift_finance_transactions (txn_date, subcategory, from_account, to_account, income_jpy, entity, kind) values (${TODAY}, '-', '-', '★MUFG(見本) 見本999', 50, 'personal', 'rent_income');
    insert into public.kurashift_mq_monthly_bs_snapshots (unit, as_of_month, diff_jpy, revision) values ('corporate', '2026-01', 9, 1), ('corporate', '2026-01', 0, 2), ('personal_ai', '2026-01', 8, 1);
    alter table public.kurashift_mq_period_facts enable row level security; alter table public.kurashift_finance_transactions enable row level security; alter table public.kurashift_mq_monthly_bs_snapshots enable row level security;`);
  const rows = async (view) => {
    const r = await call("read_view", { view });
    assert.equal(r.isError, false, view);
    assert.doesNotMatch(JSON.stringify(r), new RegExp(`${SECRET}|999|支店|見本`), view);
    return r.rows;
  };
  const TOTALS = ["rental_bs_check", "rental_mq_monthly", "rental_txn_monthly"];
  await db.exec(sql("migrations/20270103_jugemu_read_rental_totals.sql"));
  await db.exec(sql("migrations/20270103_jugemu_read_rental_totals.sql"));
  assert.deepEqual((await call("list_views")).views.map((v) => v.view), [...VIEWS, ...TOTALS].sort());
  assert.deepEqual((await rows("rental_mq_monthly")).map((r) => [r.period_month, r.entity, r.pq]), [["2026-02-01", "personal", 1]]);
  assert.deepEqual((await rows("rental_txn_monthly")).map((r) => [r.entity, r.item, r.txns, r.income_jpy, r.expense_jpy]).sort(),
    [["corporate", "other", 1, 0, 7], ["corporate", "修繕費", 2, 0, 15], ["personal", "家賃収入", 1, 50, 0]]);
  assert.deepEqual((await rows("rental_bs_check")).map((r) => [r.as_of_month, r.entity, r.diff_jpy, r.revision]), [["2026-01", "corporate", 0, 2]]);
  assert.equal((await call("read_view", { view: "rental_txn_rows" })).kind, "view_not_allowed");
  await db.exec(sql("migrations/20270104_jugemu_read_rental_rows.sql"));
  assert.deepEqual((await rows("rental_txn_rows")).map((r) => [r.item, r.bank, r.income_jpy, r.expense_jpy]).sort(),
    [["other", "other", 0, 7], ["修繕費", "カード", 0, 5], ["修繕費", "架空銀行", 0, 10], ["家賃収入", "MUFG", 50, 0]]);
  for (const role of ["anon", "authenticated", "service_role"]) for (const v of [...TOTALS, "rental_txn_rows"]) await assert.rejects(as(role, `select * from jugemu_private.v_${v}`), /permission denied/);
  await db.exec(sql("rollback/20270103_jugemu_read_rental_drop.sql"));
  assert.deepEqual((await call("list_views")).views.map((v) => v.view), VIEWS);
});

test("消す SQL で全部消え、元の表は残る（最後に回す）", async () => {
  await db.exec(DROP);
  const [r] = (await db.query(`select (select count(*)::int from pg_roles where rolname = 'jugemu_reader') role, (select count(*)::int from pg_namespace where nspname = 'jugemu_private') nsp,
    (select count(*)::int from pg_proc where proname = 'jugemu_read') fn, (select count(*)::int from public.red_signals) kept`)).rows;
  assert.deepEqual(r, { role: 0, nsp: 0, fn: 0, kept: 2 });
});
