// 質問台帳の MCP。実際の migration を PGlite に当て、入口から ask_direct まで通す。鍵は架空。
import { test, before, beforeEach, afterEach } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { createHash } from "node:crypto";
import { PGlite } from "@electric-sql/pglite";
import { handleAskLedgerMcp, resetForTest, PER_MINUTE, TOOLS } from "../lib/askLedgerMcp.ts";

const mig = (f) => readFileSync(new URL(`../supabase/migrations/${f}`, import.meta.url), "utf8");
const LAST = "20261230_ask_ledger_lookup_log.sql";
const LEMON_OPS = ["lookup", "keys", "open", "take", "send_begin", "send_result", "answer", "dup_mark"];
const MCP = "m".repeat(64);
const LEMON = "n".repeat(64);
const TOK = { jugemu: "j".repeat(64), banto: "b".repeat(64), miss_lemon: "l".repeat(64) };
const REUSE = ["OBSIDIAN_REVIEW_READ_KEY", "FLOWFORGE_READ_PROXY_KEY", "MAC_WATCH_KEY", "CRON_SECRET", "JOB_RECOVERY_KEYS", "COMM_INTAKE_KEYS"];
const KEY = { theme: "zz_theme", target: "zz_target", qtype: "zz_go" };
let db;
let calls;
let logs;
const realError = console.error;

before(async () => {
  db = new PGlite();
  await db.exec(`create role anon nologin; create role authenticated nologin; create role service_role nologin;
                 grant usage on schema public to anon, authenticated, service_role;
                 create table public.owner_decisions (id bigserial primary key);`);
  await db.exec(mig("20261227_ask_ledger.sql"));
  await db.exec(mig("20261227_ask_ledger_direct.sql"));
  await db.exec(mig("20261228_ask_ledger_direct_read_only.sql"));
  await db.exec(mig("20261229_ask_ledger_dup_mark_and_allowed_ops.sql"));
  await db.exec(mig(LAST));
  for (const [agent, t] of Object.entries(TOK)) {
    await db.query("insert into ask_private.direct_tokens (agent,label,token_sha256,allowed_ops) values ($1,'test',$2,$3)", [agent, createHash("sha256").update(t).digest("hex"), agent === "miss_lemon" ? LEMON_OPS : null]);
  }
});

beforeEach(async () => {
  resetForTest();
  calls = [];
  logs = [];
  console.error = (...a) => logs.push(a.join(" "));
  Object.assign(process.env, {
    NEXT_PUBLIC_SUPABASE_URL: "https://example.test",
    NEXT_PUBLIC_SUPABASE_ANON_KEY: "publishable-dummy",
    ASK_LEDGER_MCP_KEY_JUGEMU: MCP,
    ASK_LEDGER_TOKEN_JUGEMU: TOK.jugemu,
  });
  for (const n of ["ASK_LEDGER_MCP_KEY_MISS_LEMON", "ASK_LEDGER_TOKEN_MISS_LEMON", "ASK_LEDGER_MCP_LIVE", "ASK_LEDGER_MCP_DISABLE", ...REUSE]) delete process.env[n];
  await db.query("select public.ask_purge_test()");
  for (const [k, c] of [["theme", "zz_theme"], ["target", "zz_target"], ["qtype", "zz_go"]]) {
    await db.query("select public.ask_key_add($1,$2,'試し','taisa',true)", [k, c]);
  }
});

afterEach(() => {
  console.error = realError;
  // ログに鍵が出ていないことを毎回確かめる
  for (const k of [MCP, LEMON, ...Object.values(TOK)]) assert.ok(!logs.join("\n").includes(k));
});

/** PostgREST の代わり。anon になって ask_direct だけを呼ぶ */
const viaDb = async (url, init) => {
  calls.push({ url: String(url), init });
  const { p_op, p } = JSON.parse(init.body);
  await db.query("select set_config('request.headers', $1, false)", [JSON.stringify({ "x-ask-token": init.headers["x-ask-token"] })]);
  await db.exec("set role anon");
  try {
    return Response.json((await db.query("select public.ask_direct($1,$2) r", [p_op, p])).rows[0].r);
  } finally {
    await db.exec("reset role");
  }
};
const send = (body, { key = MCP, headers, url = "https://dash.test/api/ask-ledger/mcp", method = "POST", fetcher = viaDb } = {}) =>
  handleAskLedgerMcp(new Request(url, {
    method,
    headers: headers ?? { Authorization: `Bearer ${key}` },
    ...(method === "POST" ? { body: typeof body === "string" ? body : JSON.stringify(body) } : {}),
  }), fetcher);
const call = async (name, args = {}, opts) => {
  const res = await send({ jsonrpc: "2.0", id: 1, method: "tools/call", params: { name: `ask_ledger_${name}`, arguments: args } }, opts);
  const { result } = await res.json();
  return { isError: result.isError === true, ...JSON.parse(result.content[0].text) };
};
const takeArgs = (request_id = "r1") => ({ ...KEY, summary: "試しの質問", request_id });

test("鍵が無い・違う・URL の鍵・短い鍵・使い回しの鍵は 401 で、台帳を呼ばない", async () => {
  const list = { jsonrpc: "2.0", id: 1, method: "tools/list" };
  assert.equal((await send(list, { headers: {} })).status, 401);
  assert.equal((await send(list, { key: "x".repeat(64) })).status, 401);
  assert.equal((await send(list, { headers: {}, url: `https://dash.test/api/ask-ledger/mcp?key=${MCP}` })).status, 401);
  assert.equal((await send(null, { headers: {}, method: "GET" })).status, 401);
  // 台帳の鍵そのものを入口の鍵にしてはいけない
  process.env.ASK_LEDGER_MCP_KEY_JUGEMU = TOK.jugemu;
  assert.equal((await send(list, { key: TOK.jugemu })).status, 401);
  process.env.ASK_LEDGER_MCP_KEY_JUGEMU = MCP;
  for (const n of REUSE) {
    process.env[n] = n.endsWith("KEYS") ? `hawk:${"h".repeat(64)}, banto:${MCP}` : MCP;
    assert.equal((await send(list)).status, 401, n);
    delete process.env[n];
  }
  // 同じ理由は何度呼ばれても1回だけ
  assert.deepEqual(logs, ['[ask-ledger-mcp] {"agent":"jugemu","reason":"entry_key_reused"}']);
  assert.equal((await send(list)).status, 200);
  process.env.ASK_LEDGER_MCP_KEY_JUGEMU = "short";
  assert.equal((await send(list, { key: "short" })).status, 401);
  delete process.env.ASK_LEDGER_MCP_KEY_JUGEMU;
  assert.equal((await send(list, { key: "" })).status, 401);
  assert.equal(calls.length, 0);
});

test("ツールは台帳の9つだけ・停止の設定が効く", async () => {
  const { result } = await (await send({ jsonrpc: "2.0", id: 1, method: "tools/list" })).json();
  assert.deepEqual(result.tools.map((t) => t.name), ["lookup", "keys", "open", "take", "release", "send_begin", "send_result", "answer", "dup_mark"].map((n) => `ask_ledger_${n}`));
  assert.ok(result.tools.every((t) => t.inputSchema.additionalProperties === false));
  for (const n of ["handover", "key_add", "purge_test"]) assert.equal((await call(n)).kind, "unknown_tool");
  process.env.ASK_LEDGER_MCP_DISABLE = "1";
  assert.equal((await send({ jsonrpc: "2.0", id: 1, method: "tools/list" })).status, 503);
  assert.equal(calls.length, 0);
});

test("照会→担当→送信権→結果→回答→前の答え。担当は鍵からジュゲムに決まる", async () => {
  const l = await call("lookup", KEY);
  assert.deepEqual([l.isError, l.action, l.may_send, l.may_send_test, l.is_test], [false, "ask_ok", false, false, true]);
  assert.ok(l.notice);
  const t = await call("take", takeArgs());
  assert.deepEqual([t.isError, t.holder, t.may_send], [false, "jugemu", false]);
  assert.equal((await call("take", takeArgs())).kind, "duplicate_request");
  const other = await call("take", takeArgs("r2"));
  assert.deepEqual([other.isError, other.action, other.instruction], [true, "wait", "聞かずに待つ"]);
  assert.equal((await call("open")).items[0].ask_id, t.ask_id);
  const begin = { ask_id: t.ask_id, kind: "first", dest: "test_sink" };
  const b = await call("send_begin", begin);
  assert.deepEqual([b.isError, b.may_send, b.may_send_test, b.notice], [false, false, true, "試し。松野さんへ実際には送らない"]);
  const again = await call("send_begin", begin);
  assert.deepEqual([again.isError, again.may_send, again.kind], [true, false, "send_open"]);
  for (const [result, kind] of [["sent", "place_ref_required"], ["not_sent", "evidence_required"]]) {
    const r = await call("send_result", { send_id: b.send_id, result });
    assert.deepEqual([r.isError, r.kind, r.instruction], [true, kind, "送り直さず、項目を直して同じ記録だけやり直す"]);
  }
  assert.equal((await call("send_result", { send_id: b.send_id, result: "sent", place_ref: "sink:1" })).status, "asked");
  const answer = { ask_id: t.ask_id, outcome: "answered", summary: "進めてよい", ref: "sink:2" };
  const noUntil = await call("answer", answer);
  assert.deepEqual([noUntil.kind, noUntil.instruction], ["until_required_within_90_days", "送り直さず、項目を直して同じ記録だけやり直す"]);
  assert.equal((await call("answer", { ...answer, valid_until: new Date(Date.now() + 864e5).toISOString() })).isError, false);
  // 書けた後にもう一度書くと断られる（時間切れのやり直しでも同じ）。lookup で確かめられる
  const twice = await call("answer", { ...answer, valid_until: new Date(Date.now() + 864e5).toISOString() });
  assert.deepEqual([twice.kind, twice.instruction], ["answer_not_allowed_answered", "送り直さず、大佐へ"]);
  const last = await call("lookup", KEY);
  assert.deepEqual([last.action, last.answer_summary], ["use_previous", "進めてよい"]);
  // ask_direct 以外は呼ばず、service_role も渡さない
  assert.deepEqual([...new Set(calls.map((c) => c.url))], ["https://example.test/rest/v1/rpc/ask_direct"]);
  assert.ok(calls.every((c) => !("Authorization" in c.init.headers) && c.init.redirect === "error"));
});

test("担当を返せる・keys が読める", async () => {
  const { ask_id } = await call("take", takeArgs());
  assert.equal((await call("release", { ask_id })).kind, "released");
  assert.ok((await call("keys")).items.some((k) => k.kind === "theme" && k.code === "zz_theme"));
});

test("名乗り・余計な項目・形の違う値は台帳を呼ぶ前に断り、値を返さない", async () => {
  const bad = [
    ["take", { ...takeArgs(), agent: "taisa" }], ["lookup", { ...KEY, is_test: false }], ["lookup", { ...KEY, expect_test: false }],
    ["lookup", { theme: "zz_theme" }], ["lookup", { ...KEY, theme: "秘密の値" }], ["take", { ...takeArgs(), summary: "あ".repeat(201) }],
    ["take", { ...takeArgs(), answer_due_at: "2026-12-28T09:00:00" }], ["send_begin", { ask_id: "1", kind: "first", dest: "x" }],
    ["send_begin", { ask_id: 1, kind: "third", dest: "x" }], ["release", { ask_id: 0 }],
  ];
  for (const [n, a] of bad) {
    const r = await call(n, a);
    assert.deepEqual([r.isError, r.kind, r.may_send], [true, "invalid_arguments", false], n);
    assert.ok(!JSON.stringify(r).includes("秘密の値"));
  }
  assert.equal(calls.length, 0);
});

test("本番の設定と返事の時だけ may_send が true になる", async () => {
  process.env.ASK_LEDGER_MCP_LIVE = "1";
  const live = async (_u, init) => Response.json(JSON.parse(init.body).p_op === "open"
    ? { ok: true, me: "jugemu", items: [], is_test: false }
    : { ok: true, kind: "send_right", send_id: 5, ask_id: 1, is_test: false });
  const r = await call("send_begin", { ask_id: 1, kind: "first", dest: "slack_dm" }, { fetcher: live });
  assert.deepEqual([r.isError, r.may_send, r.may_send_test, r.notice], [false, true, undefined, undefined]);
});

test("別の AI の鍵を取り違えて入れたら、書く前に止まる", async () => {
  process.env.ASK_LEDGER_TOKEN_JUGEMU = TOK.banto;
  const r = await call("take", takeArgs());
  assert.deepEqual([r.kind, r.reason], ["ledger_unreadable", "wrong_agent"]);
  assert.equal((await db.query("select count(*)::int n from public.ask_ledger")).rows[0].n, 0);
});

test("試しの鍵のまま本番の設定にすると止まる", async () => {
  process.env.ASK_LEDGER_MCP_LIVE = "1";
  const r = await call("lookup", KEY);
  assert.deepEqual([r.kind, r.reason], ["ledger_unreadable", "mode_mismatch"]);
});

test("読めない・形が違う時は聞いてよいと返さず、鍵も出さない", async () => {
  const okOpen = { ok: true, me: "jugemu", items: [], is_test: true };
  // 持ち主の確認は通し、その次の返事だけを壊す
  const then = (fn) => async (_u, init) => (JSON.parse(init.body).p_op === "open" ? Response.json(okOpen) : fn());
  const timeout = () => { throw new DOMException(`${TOK.jugemu}`, "TimeoutError"); };
  const broken = [
    [() => Response.json({ ok: true, action: "ask_ok", is_test: true }, { status: 500 }), "http_error", 500],
    [() => Response.json({ ok: true, action: "ask_ok", is_test: true }, { status: 201 }), "http_error", 201],
    [() => { throw new Error(`fetch failed ${TOK.jugemu}`); }, "network", undefined],
    [timeout, "timeout", undefined],
    [() => new Response("<html>", { status: 200 }), "bad_response", 200],
    [() => Response.json([]), "bad_response", 200], [() => Response.json(null), "bad_response", 200],
    [() => Response.json({ ok: "true", action: "ask_ok", is_test: true }), "bad_response", 200],
    [() => Response.json({ ok: true, action: "ask_ok" }), "bad_response", 200],
    [() => Response.json({ ok: true, action: "maybe", is_test: true }), "bad_response", 200],
    [() => Response.json({ ok: true, action: "ask_ok", is_test: false }), "mode_mismatch", 200],
    [() => Response.json({ ok: false, kind: "not_authorized" }), "token_rejected", 200],
  ];
  for (const [fn, reason, status] of broken) {
    logs = [];
    const r = await call("lookup", KEY, { fetcher: then(fn) });
    assert.deepEqual([r.isError, r.ok, r.kind, r.may_send, r.action, r.reason, r.http_status], [true, false, "ledger_unreadable", false, undefined, reason, status]);
    assert.ok(!JSON.stringify(r).includes(TOK.jugemu));
    assert.deepEqual(logs, [`[ask-ledger-mcp] ${JSON.stringify({ agent: "jugemu", op: "lookup", reason, http_status: status })}`]);
  }
  const rec = await call("send_result", { send_id: 1, result: "unknown" }, { fetcher: then(timeout) });
  assert.match(rec.instruction, /^送り直さず/);
  const s = await call("send_begin", { ask_id: 1, kind: "first", dest: "x" }, { fetcher: then(() => Response.json({ ok: true, kind: "other", is_test: true })) });
  assert.deepEqual([s.isError, s.may_send], [true, false]);
  delete process.env.ASK_LEDGER_TOKEN_JUGEMU;
  assert.equal((await call("lookup", KEY)).reason, "not_configured");
});

test("1分あたりの上限を超えたら止まる", async () => {
  for (let i = 0; i < PER_MINUTE; i++) assert.equal((await call("keys")).isError, false);
  const n = calls.length;
  const r = await call("lookup", KEY);
  assert.deepEqual([r.isError, r.kind, r.may_send], [true, "rate_limited", false]);
  assert.equal(calls.length, n);
  // 記録は別の枠なので、照会で使い切っても書ける
  const rec = { send_id: 999, result: "unknown" };
  for (let i = 0; i < PER_MINUTE; i++) assert.equal((await call("send_result", rec)).kind, "not_found");
  const over = await call("send_result", rec);
  assert.deepEqual([over.kind, over.instruction, over.retry_after_seconds], ["rate_limited", "送り直さず、60秒後に同じ記録だけやり直す", 60]);
});

test("壊れた JSON-RPC・id の無い呼び出しでは何も動かない", async () => {
  for (const b of ["{", "null", "[]", '{"jsonrpc":"2.0"}']) assert.equal((await send(b)).status, 400);
  assert.equal((await send("x".repeat(17 * 1024))).status, 413);
  const note = await send({ jsonrpc: "2.0", method: "tools/call", params: { name: "ask_ledger_take", arguments: takeArgs() } });
  assert.equal(note.status, 202);
  assert.equal(calls.length, 0);
  assert.equal((await (await send({ jsonrpc: "2.0", id: 1, method: "initialize" })).json()).result.serverInfo.name, "jarvis-ask-ledger");
  assert.equal((await (await send({ jsonrpc: "2.0", id: 1, method: "resources/list" })).json()).error.code, -32601);
});

test("ツールの項目は migration の許可一覧と同じ", () => {
  const sql = mig(LAST);
  for (const t of Object.values(TOOLS)) {
    const [, list] = sql.match(new RegExp(`when '${t.op}' then array\\[([^\\]]*)\\]`));
    assert.deepEqual(Object.keys(t.fields).sort(), [...list.matchAll(/'(\w+)'/g)].map((m) => m[1]).sort(), t.op);
  }
});

const lemonEnv = () => Object.assign(process.env, { ASK_LEDGER_MCP_KEY_MISS_LEMON: LEMON, ASK_LEDGER_TOKEN_MISS_LEMON: TOK.miss_lemon });
const asLemon = { key: LEMON };

test("ミス・レモンには返却のほかの8つが見え、返却は台帳を呼ばずに断る", async () => {
  lemonEnv();
  const list = { jsonrpc: "2.0", id: 1, method: "tools/list" };
  const { result } = await (await send(list, asLemon)).json();
  assert.deepEqual(result.tools.map((t) => t.name), LEMON_OPS.map((op) => `ask_ledger_${op}`));
  assert.equal((await (await send(list)).json()).result.tools.length, 9);
  const r = await call("release", { ask_id: 1 }, asLemon);
  assert.deepEqual([r.isError, r.kind, r.may_send, r.instruction], [true, "op_not_allowed", false, "この口ではできない操作。大佐に頼む"]);
  for (const n of ["handover", "key_add"]) assert.equal((await call(n, {}, asLemon)).kind, "unknown_tool");
  assert.equal(calls.length, 0);
});

test("ミス・レモンは自分の鍵で取る→送信権→結果→回答→重複の印まで書け、送ってよいとは返らない", async () => {
  lemonEnv();
  const t = await call("take", takeArgs(), asLemon);
  assert.deepEqual([t.isError, t.holder, t.may_send], [false, "miss_lemon", false]);
  const s = await call("send_begin", { ask_id: t.ask_id, kind: "first", dest: "test_sink" }, asLemon);
  assert.deepEqual([s.may_send, s.may_send_test, s.is_test], [false, true, true]);
  assert.equal((await call("send_result", { send_id: s.send_id, result: "sent", place_ref: "sink:1" }, asLemon)).isError, false);
  const m = await call("dup_mark", { ask_id: t.ask_id }, asLemon);
  assert.deepEqual([m.isError, m.kind, m.ask_id], [false, "dup_marked", t.ask_id]);
  const miss = await call("dup_mark", {}, asLemon);
  assert.deepEqual([miss.isError, miss.kind, miss.instruction], [true, "request_id_required", "送り直さず、項目を直して同じ記録だけやり直す"]);
  const until = new Date(Date.now() + 5 * 864e5).toISOString();
  assert.equal((await call("answer", { ask_id: t.ask_id, outcome: "answered", summary: "了承", ref: "r", valid_until: until }, asLemon)).kind, "answered");
  assert.equal((await call("dup_mark", { ask_id: t.ask_id })).kind, "not_sender"); // ジュゲムは他人の質問に付けられない
  assert.deepEqual([...new Set(calls.map((c) => c.init.headers["x-ask-token"]))], [TOK.miss_lemon, TOK.jugemu]);
});

test("ミス・レモンはほかの AI の行を送れず、DB の鍵が読みだけの間は書けない", async () => {
  lemonEnv();
  const t = await call("take", takeArgs());
  assert.equal((await call("send_begin", { ask_id: t.ask_id, kind: "first", dest: "test_sink" }, asLemon)).kind, "not_holder");
  await db.exec("update ask_private.direct_tokens set read_only=true where agent='miss_lemon'");
  try {
    assert.equal((await call("take", takeArgs(), asLemon)).kind, "op_not_allowed");
    assert.equal((await call("lookup", KEY, asLemon)).action, "wait");
  } finally {
    await db.exec("update ask_private.direct_tokens set read_only=false where agent='miss_lemon'");
  }
});

test("鍵の共用・取り違えは通らず、回数の枠は AI ごと", async () => {
  lemonEnv();
  // 台帳の鍵が入れ違っていたら読まない
  process.env.ASK_LEDGER_TOKEN_MISS_LEMON = TOK.jugemu;
  assert.equal((await call("lookup", KEY, asLemon)).reason, "wrong_agent");
  process.env.ASK_LEDGER_TOKEN_MISS_LEMON = TOK.miss_lemon;
  for (let i = 0; i < PER_MINUTE; i++) await call("keys", {}, asLemon);
  assert.equal((await call("keys", {}, asLemon)).kind, "rate_limited");
  assert.equal((await call("keys")).isError, false);
  // 入口の鍵を2つの AI で共用したら、どちらも通さない
  process.env.ASK_LEDGER_MCP_KEY_MISS_LEMON = MCP;
  logs = [];
  assert.equal((await send({ jsonrpc: "2.0", id: 1, method: "ping" })).status, 401);
  assert.equal(logs.filter((l) => l.includes("entry_key_reused")).length, 2);
  // 鍵を入れていない間は、ジュゲムだけが今までどおり使える
  delete process.env.ASK_LEDGER_MCP_KEY_MISS_LEMON;
  assert.equal((await send({ jsonrpc: "2.0", id: 1, method: "ping" })).status, 200);
  assert.equal((await send({ jsonrpc: "2.0", id: 1, method: "ping" }, asLemon)).status, 401);
});

test("SSE の待ち受けの GET は 405", async () => {
  const headers = { Authorization: `Bearer ${MCP}`, Accept: "text/event-stream" };
  assert.equal((await send(null, { method: "GET", headers })).status, 405);
  assert.equal((await send(null, { method: "GET" })).status, 200);
});

test("照会に実行の種類と候補の ID を付けると記録に残り、言葉は入口で断る", async () => {
  lemonEnv();
  const l = await call("lookup", { ...KEY, run_kind: "morning_brief", candidate_id: "brief-20261228-1", after_send: false }, asLemon);
  assert.deepEqual([l.isError, l.action, l.logged], [false, "ask_ok", true]);
  assert.deepEqual((await db.query("select agent, run_kind, candidate_id, action from public.ask_ledger_lookups")).rows,
    [{ agent: "miss_lemon", run_kind: "morning_brief", candidate_id: "brief-20261228-1", action: "ask_ok" }]);
  const n = calls.length;
  for (const [o, field] of [[{ run_kind: "brief" }, "run_kind"], [{ candidate_id: "物件の件" }, "candidate_id"], [{ after_send: "true" }, "after_send"]]) {
    const r = await call("lookup", { ...KEY, ...o }, asLemon);
    assert.deepEqual([r.isError, r.kind, r.field], [true, "invalid_arguments", field]);
  }
  assert.equal(calls.length, n);
});
