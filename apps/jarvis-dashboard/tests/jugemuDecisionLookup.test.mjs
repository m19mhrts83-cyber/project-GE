// ジュゲムの「前の判断を引く」口（アイテム642・648）。実際の migration を PGlite に当て、MCP の入口から通す。行は全部架空
import { test, before, beforeEach, afterEach } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { createHash } from "node:crypto";
import { PGlite } from "@electric-sql/pglite";
import { handleJugemuReadMcp, resetForTest } from "../lib/jugemuReadMcp.ts";

const sql = (f) => readFileSync(new URL(`../supabase/${f}`, import.meta.url), "utf8");
const MIGRATION = sql("migrations/20270107_jugemu_decision_lookup.sql");
const LIVE = sql("migrations/20270108_jugemu_decision_lookup_live.sql");
const TO_TRIAL = sql("rollback/20270108_jugemu_decision_lookup_live_to_trial.sql");
const MCP = "m".repeat(64);
const TOKEN = "t".repeat(64);
const REAL = "正本の架空の判断";
let db;
let logs;
const realError = console.error;
const as = async (role, q, params) => {
  await db.exec(`set role ${role}`);
  try { return (await db.query(q, params)).rows; } finally { await db.exec("reset role"); }
};
// 読み口の土台（役割・鍵・schema）だけを、実際の migration の頭から当てる。ビューと元の13表はこのテストに要らない
const base = sql("migrations/20270101_jugemu_read.sql").split("-- ---------------------------------------------------------------- 許したビュー")[0];

before(async () => {
  db = new PGlite();
  await db.exec(`create role anon nologin; create role authenticated nologin; create role service_role nologin bypassrls;
    create role supa_postgres login createrole createdb bypassrls; grant anon, authenticated, service_role to supa_postgres with admin option;
    alter database postgres owner to supa_postgres; set session authorization supa_postgres;
    grant usage on schema public to anon, authenticated, service_role;
    alter default privileges in schema public grant all on tables to anon, authenticated, service_role;
    alter default privileges in schema public grant execute on functions to anon, authenticated, service_role;
    create table public.owner_decisions (id bigserial primary key, decided_at timestamptz not null default now(), surface text not null, action text not null, target_type text not null default 'item',
      target_id text not null default '-', subject text, ai_proposal text, final_text text, note text, partner text default '取引先の欄', payload jsonb not null default '{}');
    create table public.ask_ledger (id bigserial primary key, owner_decision_id bigint, status text, valid_until timestamptz, is_test boolean default false);
    alter table public.owner_decisions add folder text;
    create table public.triage_items (partner text, folder text); create table public.comm_parties (name text, partner_folder text);
    create table public.kurashift_ops_consult_events (partner_folder text); create table public.ai_advisory_ledger (counterparty text);
    create table public.kurashift_re_vendors (name text); create table public.kurashift_re_mgmt_vendors (name text); create table public.kurashift_re_repair_vendors (name text);
    create table public.kurashift_lenders (name text, display_name text); create table public.kurashift_loan_tracker_loans (name text, lender text);
    create table public.kurashift_buy_plan_events (bank text, property_name text); create table public.kurashift_re_loan_consults (via_person text);
    create table public.property_units (property_name text); create table public.property_occupancy_events (property_name text); create table public.re_properties (nickname text);
    create table public.jfc_fund_usage_ledger (property_name text, payee text); create table public.kurashift_re_gl_lines (counterparty text);
    insert into public.kurashift_re_vendors values ('株式会社カクウ商店　架空山'), ('KAKU-U Trading（本店）'), ('部屋'); insert into public.property_units values ('ソラノイエ');
    insert into public.triage_items values ('通知便ナナ　第二係', null), ('窓口ナナシ', 'P999_LINE_ナナシ企画'); insert into public.jfc_fund_usage_ledger values (null, '未確認');
    alter table public.owner_decisions enable row level security; alter table public.ask_ledger enable row level security;
    insert into public.owner_decisions (surface, action, target_id, subject, final_text, payload) values ('orca_chat', 'decide', '1', '試験題目 ${REAL}', '${REAL}', '{"scope":"standing"}');`);
  await db.exec(`${base}\ncommit;`);
  await db.exec(MIGRATION);
  await db.exec(MIGRATION); // 当て直しても同じ
  await db.query("insert into jugemu_private.tokens (label, token_sha256) values ('test', $1)", [createHash("sha256").update(TOKEN).digest("hex")]);
});
beforeEach(() => {
  resetForTest();
  logs = [];
  console.error = (...a) => logs.push(a.join(" "));
  Object.assign(process.env, {
    NEXT_PUBLIC_SUPABASE_URL: "https://example.test", NEXT_PUBLIC_SUPABASE_ANON_KEY: "publishable-dummy", JUGEMU_READ_MCP_KEY_JARVIS: MCP, JUGEMU_READ_TOKEN_JARVIS: TOKEN,
    JUGEMU_READ_MCP_KEY_KAMIOOYA: "k".repeat(64), JUGEMU_READ_TOKEN_KAMIOOYA: "n".repeat(64), JUGEMU_READ_URL_KAMIOOYA: "https://navi.test", JUGEMU_READ_ANON_KEY_KAMIOOYA: "x",
    ASK_LEDGER_MCP_KEY_JUGEMU: "a".repeat(64),
  });
});
afterEach(() => { console.error = realError; for (const k of [MCP, TOKEN]) assert.ok(!logs.join("\n").includes(k)); });

const viaDb = async (url, init) => {
  assert.equal(String(url), "https://example.test/rest/v1/rpc/jugemu_decision_lookup");
  const b = JSON.parse(init.body);
  const names = Object.keys(b);
  await db.query("select set_config('request.headers', $1, false)", [JSON.stringify({ "x-jugemu-token": init.headers["x-jugemu-token"] })]);
  try {
    return Response.json((await as("anon", `select public.jugemu_decision_lookup(${names.map((n, i) => `${n} => $${i + 1}`)}) r`, names.map((n) => b[n])))[0].r);
  } catch (e) { return Response.json({ message: String(e.message) }, { status: 400 }); }
};
const send = (body, { key = MCP, project = "jarvis", fetcher = viaDb } = {}) =>
  handleJugemuReadMcp(new Request(`https://dash.test/api/jugemu-read/${project}/mcp`, { method: "POST", headers: key ? { Authorization: `Bearer ${key}` } : {}, body: JSON.stringify(body) }), project, fetcher);
const rpc = (args, name = "lookup_decision") => ({ jsonrpc: "2.0", id: 1, method: "tools/call", params: { name, arguments: args } });
const look = async (args, opts) => {
  const { result } = await (await send(rpc(args), opts)).json();
  return { isError: result.isError === true, ...JSON.parse(result.content[0].text) };
};

test("既決の基準は、題目・対象・ID のどれでも再利用してよいと返る。条件・本人の理由・run_id も付く", async () => {
  for (const q of [{ topic: "試験題目01" }, { topic: "既決 の 基準" }, { target_type: "trial", target_id: "t1" }, { decision_id: 9000000001 }]) {
    const r = await look(q);
    assert.deepEqual([r.isError, r.data, r.result, r.reusable, r.total], [false, "trial", "reusable", true, 1], JSON.stringify(q));
    const { decision_id, decision, owner_reason, condition, scope, run_id, state } = r.rows[0];
    assert.deepEqual({ decision_id, decision, owner_reason, condition, scope, run_id, state },
      { decision_id: 9000000001, decision: "青い付せんを使う", owner_reason: "見分けやすいから", condition: "会議の時だけ", scope: "standing", run_id: "trial-run-1", state: "decided" });
  }
});

test("期限切れ・未回答・保留・提案・取り消し・期限が読めない・台帳の期限切れは、理由つきで再利用不可。本文は出ない", async () => {
  for (const [topic, why] of [["試験題目02", "expired"], ["試験題目03", "unanswered"], ["試験題目04", "on_hold"], ["試験題目05", "proposal_only"], ["試験題目06", "revoked"], ["試験題目10", "expiry_unreadable"], ["試験題目11", "expired"]]) {
    const r = await look({ topic });
    assert.deepEqual([r.isError, r.result, r.reusable, r.rows.length, r.rows[0].reusable, r.rows[0].not_reusable_reason, r.rows[0].decision], [false, "not_reusable", false, 1, false, why, null], topic);
  }
});

test("改定は新しい方だけを返し、古い ID には置き換え先が付く。今回だけは同じ対象の時だけ使える", async () => {
  const r = await look({ topic: "試験題目07" });
  assert.deepEqual([r.reusable, r.total, r.rows[0].decision_id, r.rows[0].decision], [true, 1, 9000000008, "付せんは小さい物"]);
  const old = await look({ decision_id: 9000000007 });
  assert.deepEqual([old.reusable, old.rows[0].not_reusable_reason, old.rows[0].superseded_by, old.rows[0].decision], [false, "superseded", 9000000008, null]);
  const once = await look({ topic: "試験題目09" });
  assert.deepEqual([once.reusable, once.rows[0].not_reusable_reason, once.rows[0].decision], [false, "once_only", "今回は白い付せん"]);
  assert.equal((await look({ target_type: "trial", target_id: "t9" })).reusable, true);
});

test("理由が無い時は null のまま。金額などの形に当たる行は本文を伏せる。当たらない題目は no_match", async () => {
  assert.equal((await look({ topic: "試験題目07" })).rows[0].owner_reason, null);
  const w = await look({ topic: "試験題目12" });
  assert.deepEqual([w.reusable, w.rows[0].not_reusable_reason, w.rows[0].decision, w.rows[0].subject], [false, "text_withheld", null, null]);
  assert.ok(!JSON.stringify(w).includes("1万円"));
  const n = await look({ topic: "どこにも無い題目" });
  assert.deepEqual([n.isError, n.result, n.reusable, n.rows], [false, "no_match", false, []]);
  // 広い題目でも5件まで。複数あれば全体としては再利用可にしない
  const m = await look({ topic: "試験題目" });
  assert.deepEqual([m.result, m.reusable, m.rows.length, m.total], ["multiple", false, 5, 11]);
});

test("試験行以外は見えない: 正本の行は題目・対象・ID で当たらず、jugemu_reader も正本・試験表・読む元を直接読めない", async () => {
  for (const q of [{ topic: REAL }, { target_type: "item", target_id: "1" }, { decision_id: 1 }]) assert.equal((await look(q)).result, "no_match", JSON.stringify(q));
  await db.exec("set session authorization postgres");
  try {
    for (const t of ["public.owner_decisions", "public.ask_ledger", "jugemu_private.decision_trial", "jugemu_private.v_decision_source"]) await assert.rejects(as("jugemu_reader", `select * from ${t}`), /permission denied/, t);
    assert.equal((await as("jugemu_reader", "select count(*)::int n from jugemu_private.v_decision_state"))[0].n, 12);
    await assert.rejects(as("jugemu_reader", "delete from jugemu_private.v_decision_state"), /permission denied|cannot delete/);
    const [f] = (await db.query("select pg_get_userbyid(proowner) o, prosecdef d, provolatile::text v from pg_proc where proname = 'jugemu_decision_lookup'")).rows;
    assert.deepEqual(f, { o: "jugemu_reader", d: true, v: "s" });
    assert.equal((await db.query("select count(*)::int n from pg_auth_members where roleid = 'jugemu_reader'::regrole and (inherit_option or set_option)")).rows[0].n, 0);
    assert.equal((await db.query("select has_schema_privilege('jugemu_reader', 'public', 'create') p")).rows[0].p, false);
  } finally { await db.exec("set session authorization supa_postgres"); }
  for (const role of ["anon", "authenticated", "service_role"]) for (const t of ["v_decision_state", "v_decision_source", "decision_trial"]) await assert.rejects(as(role, `select * from jugemu_private.${t}`), /permission denied/);
  for (const role of ["authenticated", "service_role"]) await assert.rejects(as(role, "select public.jugemu_decision_lookup('試験題目')"), /permission denied/);
});

test("鍵なし・違う鍵・別の口の鍵・DB の鍵は 401。AI ナビの口には道具が無い", async () => {
  for (const key of [null, "x".repeat(64), TOKEN, process.env.ASK_LEDGER_MCP_KEY_JUGEMU, process.env.JUGEMU_READ_MCP_KEY_KAMIOOYA]) assert.equal((await send(rpc({ topic: "試験題目01" }), { key })).status, 401);
  const list = async (project, key) => (await (await send({ jsonrpc: "2.0", id: 1, method: "tools/list" }, { project, key })).json()).result.tools.map((t) => t.name);
  assert.deepEqual(await list("jarvis", MCP), ["list_views", "read_view", "lookup_decision"]);
  assert.deepEqual(await list("kamiooya", "k".repeat(64)), ["list_views", "read_view"]);
  assert.equal((await look({ topic: "試験題目01" }, { project: "kamiooya", key: "k".repeat(64) })).kind, "unknown_tool");
});

test("失敗の時は止まる: DB の鍵違い・HTTP の失敗・時間切れ・形の違う返事・元が空は、どれもエラーで、判断なしと返さない", async () => {
  const stopped = async (reason, opts) => { const r = await look({ topic: "試験題目01" }, opts); assert.deepEqual([r.isError, r.kind, r.reason, r.result, r.rows], [true, "unreadable", reason, undefined, undefined]); };
  process.env.JUGEMU_READ_TOKEN_JARVIS = "z".repeat(64);
  await stopped("token_rejected");
  process.env.JUGEMU_READ_TOKEN_JARVIS = TOKEN;
  await stopped("http_error", { fetcher: async () => new Response("x", { status: 500 }) });
  await stopped("network", { fetcher: async () => { throw new TypeError("x"); } });
  await stopped("timeout", { fetcher: async () => { throw new DOMException("x", "TimeoutError"); } });
  await stopped("bad_response", { fetcher: async () => Response.json({ ok: true, project: "jarvis", rows: [] }) });
  await stopped("bad_response", { fetcher: async () => Response.json({ ok: true, project: "kamiooya", rows: [], result: "no_match", reusable: false }) });
  // 元の表が壊れた時・空の時
  await db.exec("alter table jugemu_private.decision_trial rename to decision_trial_x; alter view jugemu_private.v_decision_state rename to v_x");
  await stopped("http_error");
  await db.exec("alter view jugemu_private.v_x rename to v_decision_state; alter table jugemu_private.decision_trial_x rename to decision_trial");
  await db.exec("begin");
  await db.exec("delete from jugemu_private.decision_trial");
  const empty = await look({ topic: "試験題目01" });
  await db.exec("rollback");
  assert.deepEqual([empty.isError, empty.kind], [true, "source_empty"]);
});

test("引数: 何も無い・短い題目・片方だけの対象・余計な項目は断る", async () => {
  for (const a of [{}, { topic: "試験" }, { topic: 1 }, { target_id: "t1" }, { target_type: "trial" }, { target_type: "trial", target_id: "-" }, { decision_id: 0 }, { decision_id: "1" }, { topic: "試験題目01", limit: 200 }, { topic: "試験\n題目01" }])
    assert.equal((await look(a)).kind, "invalid_arguments", JSON.stringify(a));
  assert.equal((await look({ topic: "。。、、" })).kind, "invalid_query"); // 記号だけの題目で全件を引けない
});

test("正本 scope の書き方: 書く側が unknown・読み替えで残す形と、今までの「無し」「別の値」の行で、照会の扱いが同じ", async () => {
  const pairs = [[{}, { scope: "unknown" }], [{ scope: "たぶん" }, { scope: "unknown", scope_raw: "たぶん" }], [{ scope: "one_time" }, { scope: "once", scope_raw: "one_time" }],
    ...["next_standard", "次回基準", "always"].map((v) => [{ scope: v }, { scope: "standing", scope_raw: v }]), [{ scope: "next" }, { scope: "standing", scope_raw: "next" }]];
  let id = 300;
  for (const pl of pairs.flat()) await db.query("insert into public.owner_decisions (id, surface, action, target_type, target_id, subject, final_text, payload) values ($1::int, 'orca_chat', 'decide', 'chat', 's' || $1::int, '架空の書き方' || $1::int, '進める', $2)", [++id, pl]);
  await db.exec(LIVE);
  const seen = async (n) => Promise.all([{ topic: `架空の書き方${n}` }, { target_type: "chat", target_id: `s${n}` }].map(async (q) => { const r = (await look(q)).rows[0]; return [r.state, r.scope, r.reusable, r.not_reusable_reason]; }));
  const got = [];
  for (let i = 0; i < pairs.length; i++) got.push([await seen(301 + i * 2), await seen(302 + i * 2)]);
  await db.exec("delete from public.owner_decisions where id between 301 and 399");
  await db.exec(MIGRATION);
  for (const [i, [old, now]] of got.entries()) assert.deepEqual(now, old, JSON.stringify(pairs[i]));
  assert.deepEqual(got[0][1][0], ["decided", "unknown", false, "scope_unknown"]); // 題目で引いた時は再利用不可
  assert.deepEqual(got.at(-1).map((x) => x[0]), [["decided", "standing", true, null], ["decided", "standing", true, null]]); // next も書く側と同じ読み替え
});

test("名前の一覧に当たる行は、題目も本文も出さず参照だけ。名前は返さず、引けない時は止まる", async () => {
  const texts = { 401: "カクウ商店へ頼む", 402: "ソラノイエの札", 403: "kaku-u  tradingの件", 404: "ﾅﾅｼ企画に合わせる", 405: "mytradingroomの件", 406: "部屋の明かりは未確認", 407: "第二係に任せる", 409: "通知便ナナ　第二係の件" };
  for (const [id, t] of Object.entries(texts)) await db.query("insert into public.owner_decisions (id, surface, action, target_id, subject, final_text, payload) values ($1::int, 'orca_chat', 'decide', 'n' || $1::int, '架空の名前つき' || $1::int, $2, '{\"scope\":\"standing\"}')", [id, t]);
  await db.exec("insert into public.owner_decisions (id, surface, action, target_id, subject, final_text, payload) values (408, 'orca_chat', 'hesitated', 'n408', '架空の保留 ソラノイエ', '迷う', '{}')");
  await db.exec(LIVE);
  const got = {};
  for (let id = 401; id <= 409; id++) got[id] = (await look({ decision_id: id })).rows[0];
  for (const id of [401, 402, 403, 404, 409]) {
    const x = got[id];
    assert.deepEqual([x.not_reusable_reason, x.subject, x.decision, x.question, x.owner_reason, x.condition, x.decision_id], ["text_withheld", null, null, null, null, null, id]);
  }
  for (const id of [405, 406, 407]) assert.equal(got[id].decision, texts[id]); // 別の英単語・2文字・ふつうの言葉・担当フォルダの無い差出人の名前の一部では伏せない
  assert.deepEqual([got[408].state, got[408].subject], ["on_hold", null]); // 題目だけ出る行も同じ
  assert.equal((await look({ topic: "架空の名前つき401" })).rows[0].subject, null);
  // 口の役割は、名前の表も伏せる前の文も直接読めない。補助関数が返すのは ID だけ
  await db.exec("set session authorization postgres");
  for (const t of ["public.kurashift_re_vendors", "public.property_units", "public.triage_items"]) await assert.rejects(as("jugemu_reader", `select * from ${t}`), /permission denied/);
  for (const role of ["anon", "authenticated", "service_role"]) await assert.rejects(as(role, "select jugemu_private.known_name_ids(array[401])"), /permission denied/);
  assert.deepEqual(await as("jugemu_reader", "select jugemu_private.known_name_ids(array[401, 405])::int id"), [{ id: 401 }]);
  await db.exec("set session authorization supa_postgres");
  // 名前が1つも引けない時は、伏せずに出すのではなく止まる
  await db.exec("begin");
  await db.exec("delete from public.kurashift_re_vendors; delete from public.property_units; delete from public.triage_items; update public.owner_decisions set partner = null");
  await db.exec("savepoint s");
  await assert.rejects(db.query("select jugemu_private.known_name_ids(array[405])"), /names are empty/);
  await db.exec("rollback");
  await db.exec("delete from public.owner_decisions where id between 401 and 409");
  await db.exec(TO_TRIAL);
});

test("正本への切り替え: 許した入口だけを読み、後の保留・コメント・台帳の期限を見る。試験へ戻せ、消しても正本は残る", async () => {
  await db.exec(`insert into public.owner_decisions (id, decided_at, surface, action, target_id, subject, ai_proposal, final_text, payload) values
    (101, '2026-12-01', 'triage', 'decide', '1', '架空メールの件', null, '見えてはいけない', '{"scope":"standing"}'),
    (102, '2026-12-01', 'orca_item', 'answer', '2', '架空アイテムの題', '問い1', '進める', '{}'), (103, '2026-12-02', 'orca_item', 'answer', '2', '架空アイテムの題', '問い2', '待つ', '{}'),
    (104, '2026-12-01', 'orca_item', 'answer', '3', '架空の後で撤回', '問い', '進める', '{}'), (105, '2026-12-02', 'orca_item', 'comment', '3', '架空の後で撤回', null, 'やはりやめる', '{}'),
    (106, '2026-12-01', 'orca_chat', 'decide', '4', '架空の後で保留', null, '進める', '{"scope":"standing"}'), (107, '2026-12-02', 'orca_chat', 'hesitated', '4', '架空の後で保留', null, '迷う', '{"scope":"standing","outcome":"hesitate"}'),
    (108, '2026-12-01', 'orca_chat', 'decide', '5', '架空の台帳つき', null, '進める', '{"scope":"standing"}'), (109, '2026-12-01', 'slack', 'approval', '-', null, null, '進める', '{"scope":"standing"}'), (110, '2026-12-02', 'slack', 'approval', '-', null, null, 'やめる', '{"scope":"standing"}');
    insert into public.ask_ledger (owner_decision_id, status, valid_until) values (108, 'answered', '2026-12-10');`);
  await db.exec(LIVE);
  const live = await look({ topic: REAL });
  assert.deepEqual([live.data, live.reusable, live.rows[0].decision], ["live", true, REAL]);
  assert.ok(!JSON.stringify(live).includes("取引先の欄"));
  assert.equal((await look({ topic: "架空メールの件" })).result, "no_match");
  // 1つのアイテムに問いが2つ: 改定とは見ず両方返し、全体としては再利用可にしない。題目だけなら範囲が分からない
  const two = await look({ target_type: "item", target_id: "2" });
  assert.deepEqual([two.result, two.reusable, two.rows.map((x) => x.decision_id)], ["multiple", false, [103, 102]]);
  assert.deepEqual((await look({ topic: "架空アイテムの題" })).rows.map((x) => x.not_reusable_reason), ["scope_unknown", "scope_unknown"]);
  assert.equal((await look({ target_type: "item", target_id: "3" })).rows[0].not_reusable_reason, "commented_later");
  assert.equal((await look({ topic: "架空の後で保留" })).rows[0].not_reusable_reason, "on_hold");
  assert.equal((await look({ topic: "架空の台帳つき" })).rows[0].not_reusable_reason, "expired");
  assert.equal((await look({ decision_id: 109 })).rows[0].superseded_by, null); // 題目も対象も無い行どうしを同じ件と見ない
  // 取り消し: 題目も対象も無い行でも、payload.revokes の ID で元の判断が再利用不可になる。ほかの行は変わらない
  assert.equal((await look({ decision_id: 109 })).rows[0].state, "decided");
  await db.exec(`insert into public.owner_decisions (id, decided_at, surface, action, target_id, final_text, payload) values (111, '2026-12-03', 'slack', 'revoke', '-', '取り消す', '{"revokes":109}')`);
  assert.deepEqual((await look({ decision_id: 109 })).rows.map((x) => [x.state, x.reusable, x.decision]), [["revoked", false, null]]);
  assert.equal((await look({ decision_id: 110 })).rows[0].state, "decided");
  // 対象の欄に手で書いた名前は出ない。同じ名前どうしは同じ件のまま
  await db.exec(`insert into public.owner_decisions (id, decided_at, surface, action, target_id, subject, final_text, payload) values (112, '2026-12-01', 'orca_chat', 'decide', '架空ハウス', '架空の置き場', '右', '{"scope":"standing"}'), (113, '2026-12-02', 'orca_chat', 'decide', '架空ハウス', '架空の置き場', '左', '{"scope":"standing"}')`);
  const named = await look({ topic: "架空の置き場" });
  assert.deepEqual(named.rows.map((x) => [x.decision_id, x.reusable]), [[113, true]]);
  assert.ok(!JSON.stringify(named).includes("架空ハウス") && named.rows[0].target_id.startsWith("hidden:"));
  // 試験行は実データの結果に混ざらない
  assert.equal((await look({ topic: "試験題目01" })).result, "no_match");
  assert.equal((await look({ decision_id: 9000000001 })).result, "no_match");
  await db.exec("delete from public.owner_decisions where id between 111 and 113");
  await db.exec(TO_TRIAL);
  assert.equal((await look({ topic: "試験題目01" })).data, "trial");
  assert.equal((await look({ topic: REAL })).result, "no_match");
  await db.exec(sql("rollback/20270107_jugemu_decision_lookup_drop.sql"));
  assert.deepEqual((await db.query("select (select count(*)::int from pg_proc where proname in ('jugemu_decision_lookup', 'norm', 'until_at', 'looks_private', 'known_name_ids')) f, (select count(*)::int from public.owner_decisions) o")).rows[0], { f: 0, o: 11 });
});
