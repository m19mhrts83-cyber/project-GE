// ジュゲムの読むだけの MCP の AI ナビ側。AI ナビの DB の migration を PGlite に当て、入口から通す。鍵は架空。
// 入口の共通の決まり（引数・上限・失敗の返し方）は jugemuReadMcp.test.mjs で見る。
import { test, before, beforeEach } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { createHash } from "node:crypto";
import { PGlite } from "@electric-sql/pglite";
import { handleJugemuReadMcp, resetForTest } from "../lib/jugemuReadMcp.ts";

const read = (f) => readFileSync(new URL(f, import.meta.url), "utf8");
const MIGRATION = read("../../kamiooya-qa-web/supabase/migrations/20270102_jugemu_read.sql");
const DROP = read("../../kamiooya-qa-web/supabase/rollback/20270102_jugemu_read_drop.sql");
const JARVIS = read("../supabase/migrations/20270101_jugemu_read.sql");
const MCP = "k".repeat(64);
const TOKEN = "u".repeat(64);
const SECRET = "外に出ない文";
const COLUMNS = {
  change_log: ["released_on", "title", "body"],
  feature_flags: ["feature", "stage", "updated_at"],
  feedback_counts: ["day", "rating", "answer_mode", "answers"],
  heartbeat: ["source", "touched_at"],
  search_counts: ["day", "search_mode", "result_status", "events", "gemini_calls", "prompt_tokens", "output_tokens"],
  source_counts: ["source", "kind", "month", "items"],
};
const S = `text default '${SECRET}'`;
// 本番の列（2026-12-27 に読み取りで確認）。文の列はどれも SECRET が既定値
const BASE = `
  create table public.qa_change_log (id bigserial, released_on date default (now() at time zone 'Asia/Tokyo')::date, title ${S}, body ${S}, trigger ${S}, visible boolean, audience text);
  create table public.qa_feature_flags (feature text check (feature ~ '^[a-z0-9_]{1,40}$'), stage text, owner_ids text[] default '{${SECRET}}', reviewer_ids text[] default '{${SECRET}}', note ${S}, updated_at timestamptz default now());
  create table public.app_qa_search_events (id bigserial, created_at timestamptz default now(), search_mode text, query_text ${S}, session_id ${S}, user_id ${S}, used_sources jsonb default '["${SECRET}"]', meta jsonb default '{"x":"${SECRET}"}',
    result_status text, error_message ${S}, gemini_model ${S}, gemini_prompt_tokens int, gemini_output_tokens int, gemini_calls int);
  create table public.qa_answer_feedback (id bigserial, user_id ${S}, chat_id ${S}, message_id ${S}, rating text, comment ${S}, question ${S}, answer ${S}, created_at timestamptz default now(), reasons text[] default '{${SECRET}}', answer_mode text, answer_model ${S});
  create table public.knowledge_sources (id bigint, source_key ${S}, source_kind text, title ${S}, video_url ${S}, instructor ${S}, published_at timestamptz, origin_path ${S}, meta_json jsonb default '{"x":"${SECRET}"}');
  create table public.knowledge_chunks (id bigserial, source_id bigint, speaker ${S}, content ${S}, search_text ${S});
  create table public.comments (id bigserial, posted_at timestamptz, author_name ${S}, author_email ${S}, content ${S}, source_kind text, topic_title ${S});
  create table public.line_openchat_logs (id ${S}, chat_title ${S}, chat_name ${S}, stream_type text, thread_title ${S}, posted_at timestamptz, sender_name ${S}, content ${S});
  create table public.jarvis_heartbeat (id ${S}, source text, note ${S}, touched_at timestamptz default now());`;
const SEED = `
  insert into public.qa_change_log (title, body, visible, audience) values ('公開の題', '公開の文', true, 'members');
  insert into public.qa_change_log (visible, audience) values (false, 'members'), (true, 'admins'), (false, 'admins'), (null, 'members');
  insert into public.qa_feature_flags (feature, stage) values ('change_log', 'all');
  insert into public.app_qa_search_events (search_mode, result_status, gemini_calls, gemini_prompt_tokens, gemini_output_tokens)
    values ('semantic', 'ok', 1, 10, 3), ('semantic', 'ok', 2, 20, 4), ('normal', '${SECRET}', null, null, null);
  insert into public.qa_answer_feedback (rating, answer_mode) values ('great', 'semantic'), ('great', 'semantic'), ('bad', null), ('good', '${SECRET}');
  insert into public.knowledge_sources (id, source_kind, published_at) values (1, 'video', '2026-10-31 15:30+00'), (2, 'video', null);
  insert into public.knowledge_chunks (source_id) values (1), (1), (1);
  insert into public.comments (source_kind, posted_at) values ('コミュニティ情報', '2026-10-01 00:00+09'), ('${SECRET}', '2026-10-01 00:00+09'), (null, null);
  insert into public.line_openchat_logs (stream_type, posted_at) values ('main', '2026-10-01 00:00+09'), ('${SECRET}', '2026-10-01 00:00+09');
  insert into public.jarvis_heartbeat (source) values ('jarvis'), ('${SECRET}');`;
let db;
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
  for (const n of Object.keys(process.env)) if (n.startsWith("JUGEMU_READ_")) delete process.env[n];
  Object.assign(process.env, {
    JUGEMU_READ_MCP_KEY_KAMIOOYA: MCP, JUGEMU_READ_TOKEN_KAMIOOYA: TOKEN, JUGEMU_READ_URL_KAMIOOYA: "https://navi.test", JUGEMU_READ_ANON_KEY_KAMIOOYA: "navi-publishable",
    JUGEMU_READ_MCP_KEY_JARVIS: "m".repeat(64), JUGEMU_READ_TOKEN_JARVIS: "t".repeat(64), NEXT_PUBLIC_SUPABASE_URL: "https://jarvis.test", NEXT_PUBLIC_SUPABASE_ANON_KEY: "jarvis-publishable",
  });
});

let sent;
const viaDb = async (url, init) => {
  sent = { url: String(url), headers: init.headers };
  const b = JSON.parse(init.body);
  await db.query("select set_config('request.headers', $1, false)", [JSON.stringify({ "x-jugemu-token": init.headers["x-jugemu-token"] })]);
  const names = Object.keys(b);
  return Response.json((await as("anon", `select public.jugemu_read(${names.map((n, i) => `${n} => $${i + 1}`)}) r`, names.map((n) => b[n])))[0].r);
};
const send = (body, { key = MCP, project = "kamiooya" } = {}) => handleJugemuReadMcp(new Request(`https://dash.test/api/jugemu-read/${project}/mcp`, {
  method: "POST", headers: { Authorization: `Bearer ${key}` }, body: JSON.stringify({ jsonrpc: "2.0", id: 1, ...body }),
}), project, viaDb);
const call = async (name, args = {}, opts) => {
  const { result } = await (await send({ method: "tools/call", params: { name, arguments: args } }, opts)).json();
  return { isError: result.isError === true, ...JSON.parse(result.content[0].text) };
};

test("2つの入口の鍵は互いに使えない。行き先は AI ナビの DB と、その公開鍵だけ", async () => {
  assert.equal((await send({ method: "tools/list" }, { key: "m".repeat(64) })).status, 401);
  assert.equal((await send({ method: "tools/list" }, { project: "jarvis" })).status, 401);
  assert.equal((await send({ method: "tools/list" }, { key: TOKEN })).status, 401);
  assert.equal((await call("list_views")).project, "kamiooya");
  assert.equal(sent.url, "https://navi.test/rest/v1/rpc/jugemu_read");
  assert.deepEqual([sent.headers.apikey, sent.headers["x-jugemu-token"]], ["navi-publishable", TOKEN]);
  // 設定が欠けた時に Jarvis 側へ流れない
  delete process.env.JUGEMU_READ_URL_KAMIOOYA;
  assert.equal((await call("list_views")).reason, "not_configured");
  // 相手を取り違えても、Jarvis の名で返事を渡さない
  process.env.JUGEMU_READ_TOKEN_JARVIS = TOKEN;
  assert.equal((await call("list_views", {}, { project: "jarvis", key: "m".repeat(64) })).reason, "bad_response");
});

test("6つのビューと列だけが読め、SECRET は1つも出ない", async () => {
  const views = (await call("list_views")).views;
  assert.deepEqual(Object.fromEntries(views.map((v) => [v.view, v.columns])), COLUMNS);
  const rows = {};
  for (const view of Object.keys(COLUMNS)) {
    const r = await call("read_view", { view });
    assert.equal(r.isError, false, view);
    assert.ok(r.rows.length > 0, view);
    assert.ok(!JSON.stringify(r).includes(SECRET), view);
    rows[view] = r.rows;
  }
  assert.deepEqual(rows.change_log.map((x) => [x.title, x.body]), [["公開の題", "公開の文"]]);
  const search = rows.search_counts.find((x) => x.search_mode === "semantic");
  assert.deepEqual([search.result_status, search.events, search.gemini_calls, search.prompt_tokens, search.output_tokens], ["ok", 2, 3, 30, 7]);
  assert.equal(rows.search_counts.find((x) => x.search_mode === "normal").result_status, "other");
  assert.deepEqual(rows.feedback_counts.map((x) => [x.rating, x.answer_mode, x.answers]).sort(), [["bad", null, 1], ["good", "other", 1], ["great", "semantic", 2]]);
  assert.deepEqual(rows.heartbeat.map((x) => x.source).sort(), ["jarvis", "other"]);
  // 月は日本時間（10/31 15:30 UTC は 11月）。日付なしは null の行に残る
  assert.deepEqual(rows.source_counts.map((x) => [x.source, x.kind, x.month, x.items].join("|")).sort(), [
    "comments|other|2026-10-01|1", "comments|コミュニティ情報|2026-10-01|1", "comments|||1", "knowledge_chunks|video|2026-11-01|3",
    "knowledge_sources|video|2026-11-01|1", "knowledge_sources|video||1", "line_openchat_logs|main|2026-10-01|1", "line_openchat_logs|other|2026-10-01|1"].sort());
  for (const view of ["comments", "knowledge_sources", "qa_change_log", "app_qa_search_events", "tokens"]) assert.equal((await call("read_view", { view })).kind, "view_not_allowed");
});

test("DB: anon は関数の実行だけ。jugemu_reader は許したビューの外を読めず、書けない", async () => {
  for (const role of ["anon", "authenticated", "service_role"]) await assert.rejects(as(role, "select * from jugemu_private.v_change_log"), /permission denied/);
  for (const role of ["authenticated", "service_role"]) await assert.rejects(as(role, "select public.jugemu_read()"), /permission denied/);
  await db.exec("set session authorization postgres");
  const [f] = (await db.query("select pg_get_userbyid(proowner) o, prosecdef d, provolatile::text v from pg_proc where proname = 'jugemu_read'")).rows;
  assert.deepEqual(f, { o: "jugemu_reader", d: true, v: "s" });
  const [r] = (await db.query("select rolcanlogin l, rolsuper s, rolbypassrls b, rolcreaterole c, has_schema_privilege('jugemu_reader', 'public', 'create') p from pg_roles where rolname = 'jugemu_reader'")).rows;
  assert.deepEqual(r, { l: false, s: false, b: false, c: false, p: false });
  const can = (await db.query(`select c.relname t, p from pg_class c, unnest(array['select','insert','update','delete','truncate']) p
    where c.relnamespace in ('public'::regnamespace, 'jugemu_private'::regnamespace) and c.relkind in ('r', 'v') and has_table_privilege('jugemu_reader', c.oid, p)`)).rows;
  assert.deepEqual(can.map((x) => `${x.t}:${x.p}`).sort(), ["catalog:select", ...Object.keys(COLUMNS).map((v) => `v_${v}:select`)].sort());
  // 役割になれたことを先に確かめる
  assert.equal((await as("jugemu_reader", "select current_user::text u"))[0].u, "jugemu_reader");
  assert.equal((await as("jugemu_reader", "select * from jugemu_private.v_change_log")).length, 1);
  for (const q of ["select * from public.comments", "select * from jugemu_private.tokens", "insert into public.comments default values", "update public.qa_change_log set visible = true",
    "delete from public.jarvis_heartbeat", "update jugemu_private.v_change_log set title = 'x'"]) await assert.rejects(as("jugemu_reader", q), /permission denied for (table|view)/, q);
  await db.exec("set session authorization supa_postgres");
});

test("鍵・役割・入口の SQL は Jarvis 側と同じ（違いは project の名前だけ）", () => {
  const part = (s) => [s.slice(s.indexOf("begin;\n"), s.indexOf("-- ---------------------------------------------------------------- 許したビュー")), s.slice(s.indexOf("-- ---------------------------------------------------------------- 入口"))];
  assert.ok(part(MIGRATION).every((x) => x.length > 1000));
  assert.deepEqual(part(MIGRATION), part(JARVIS).map((x) => x.replace("'project', 'jarvis'", "'project', 'kamiooya'")));
});

test("消す SQL で口が全部消え、元の表と行は残る（最後に回す）", async () => {
  const kept = async () => (await db.query("select (select count(*)::int from public.comments) c, (select count(*)::int from public.qa_change_log) l, (select count(*)::int from pg_class where relnamespace = 'public'::regnamespace) t")).rows[0];
  const was = await kept();
  await db.exec(DROP);
  const [r] = (await db.query(`select (select count(*)::int from pg_proc where proname = 'jugemu_read') fn, (select count(*)::int from pg_namespace where nspname = 'jugemu_private') nsp,
    (select count(*)::int from pg_roles where rolname = 'jugemu_reader') role`)).rows;
  assert.deepEqual(r, { fn: 0, nsp: 0, role: 0 });
  assert.deepEqual(await kept(), was);
});
