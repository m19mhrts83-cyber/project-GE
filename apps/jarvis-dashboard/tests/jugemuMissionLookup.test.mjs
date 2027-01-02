// ジュゲムの判断の照会: ミッションの結論・開始日・操作の答え・本人限定（アイテム865）。実際の migration を PGlite に当てる。行は全部架空
import { test, before } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { createHash } from "node:crypto";
import { PGlite } from "@electric-sql/pglite";

const sql = (f) => readFileSync(new URL(`../supabase/${f}`, import.meta.url), "utf8");
const M07 = sql("migrations/20270107_jugemu_decision_lookup.sql");
const M08 = sql("migrations/20270108_jugemu_decision_lookup_live.sql");
const M15 = sql("migrations/20270115_jugemu_mission_lookup.sql");
const DROP = sql("rollback/20270115_jugemu_mission_lookup_drop.sql");
const TOKEN = "t".repeat(64);
const T1 = "1700000001.000001";
const T2 = "1700000002.000002";
const T3 = "1700000003.000003";
const INDEX = {
  v: 1,
  missions: [
    { no: "901", title: "付せんの色と置き場", aliases: ["ふせん会議"], thread: T1, items: [11], state: "concluded" },
    { no: "902", title: "本人だけの架空の件", thread: T2, items: [12], state: "open", restricted: true },
    { no: "903", title: "会議の時間の相談", thread: T3, items: [13], state: "open" },
  ],
  issues: { [`${T1}:11:p2`]: { no: "901-2" } },
};
let db;
const put = (id, over) => {
  const r = { decided_at: "2026-12-01T00:00:00Z", surface: "orca_chat", action: "decide", target_type: "mission", target_id: "-", subject: null, ai_proposal: null, final_text: `文${id}`, payload: { scope: "standing" }, ...over };
  return db.query("insert into public.owner_decisions (id, decided_at, surface, action, target_type, target_id, subject, ai_proposal, final_text, payload) values ($1,$2,$3,$4,$5,$6,$7,$8,$9,$10)",
    [id, r.decided_at, r.surface, r.action, r.target_type, r.target_id, r.subject, r.ai_proposal, r.final_text, r.payload]);
};
const setIndex = (v) => db.query("insert into public.sync_meta (key, value) values ('mission_index', $1) on conflict (key) do update set value = excluded.value", [typeof v === "string" ? v : JSON.stringify(v)]);
const look = async (q) => {
  await db.query("select set_config('request.headers', $1, false)", [JSON.stringify({ "x-jugemu-token": TOKEN })]);
  const names = Object.keys(q);
  await db.exec("set role anon");
  try { return (await db.query(`select public.jugemu_decision_lookup(${names.map((n, i) => `p_${n} => $${i + 1}`)}) r`, names.map((n) => q[n]))).rows[0].r; } finally { await db.exec("reset role"); }
};
const mission = (no) => look({ target_type: "mission", target_id: no });
const ids = (r) => r.rows.map((x) => x.decision_id);

before(async () => {
  db = new PGlite();
  await db.exec(`create role anon nologin; create role authenticated nologin; create role service_role nologin bypassrls;
    create role supa_postgres login createrole createdb bypassrls; grant anon, authenticated, service_role to supa_postgres with admin option;
    alter database postgres owner to supa_postgres; set session authorization supa_postgres;
    grant usage on schema public to anon, authenticated, service_role;
    create table public.sync_meta (key text primary key, value text, updated_at timestamptz default now()); alter table public.sync_meta enable row level security;
    create table public.owner_decisions (id bigserial primary key, decided_at timestamptz not null default now(), surface text not null, action text not null, target_type text not null default 'item',
      target_id text not null default '-', subject text, ai_proposal text, final_text text, note text, partner text, folder text, payload jsonb not null default '{}');
    create table public.ask_ledger (id bigserial primary key, owner_decision_id bigint, status text, valid_until timestamptz, is_test boolean default false);
    create table public.triage_items (partner text, folder text); create table public.comm_parties (name text, partner_folder text);
    create table public.kurashift_ops_consult_events (partner_folder text); create table public.ai_advisory_ledger (counterparty text);
    create table public.kurashift_re_vendors (name text); create table public.kurashift_re_mgmt_vendors (name text); create table public.kurashift_re_repair_vendors (name text);
    create table public.kurashift_lenders (name text, display_name text); create table public.kurashift_loan_tracker_loans (name text, lender text);
    create table public.kurashift_buy_plan_events (bank text, property_name text); create table public.kurashift_re_loan_consults (via_person text);
    create table public.property_units (property_name text); create table public.property_occupancy_events (property_name text); create table public.re_properties (nickname text);
    create table public.jfc_fund_usage_ledger (property_name text, payee text); create table public.kurashift_re_gl_lines (counterparty text);
    insert into public.kurashift_re_vendors values ('カクウ商店');`);
  await db.exec(`${sql("migrations/20270101_jugemu_read.sql").split("-- ---------------------------------------------------------------- 許したビュー")[0]}\ncommit;`);
  await db.query("insert into jugemu_private.tokens (label, token_sha256) values ('test', $1)", [createHash("sha256").update(TOKEN).digest("hex")]);
  await db.exec(M07); await db.exec(M08); await db.exec(M15);
  await db.exec(M15); // 当て直しても同じ
  const s = (t) => `ミッション901 結論：${t}`;
  await put(1, { target_id: `${T1}:11:p1`, subject: s("色"), final_text: "赤にする" });
  await put(2, { target_id: `${T1}:11:p1`, subject: s("色"), final_text: "松野さんが確かめてから青にする", decided_at: "2026-12-02T00:00:00Z" });
  await put(3, { target_id: `${T1}:11:p2`, subject: s("置き場"), final_text: "机の右", payload: { scope: "once" } });
  await put(4, { target_id: `${T1}:11:p3`, subject: s("まだ先の試し"), payload: { scope: "once", valid_from: "2999-01-01" } });
  await put(5, { target_id: `${T1}:11:p4`, subject: s("済んだ試し"), payload: { scope: "once", valid_until: "2026-12-10" } });
  await put(6, { target_id: `${T1}:11:p5`, subject: s("買う物"), final_text: "架空1万円の付せん" });
  await put(7, { target_id: `${T1}:11:p6`, subject: s("買う先"), final_text: "カクウ商店" });
  const item = (id, n, q, a, day) => put(id, { surface: "orca_item", action: "answer", target_type: "item", target_id: String(n), subject: `架空アイテム${n}`, ai_proposal: q, final_text: a, decided_at: `2026-12-0${day}T00:00:00Z`, payload: {} });
  await item(20, 12, "出してよい?", "見えてはいけない答え", 1);
  await put(21, { surface: "slack", action: "decision", target_type: "slack_message", target_id: "abc", subject: "見えてはいけない題", payload: { link: `https://x.slack.com/archives/C1/p1700000002000002?x=1` } });
  await item(30, 31, "この版を送りますか", "この版で送る", 1);
  await item(31, 31, "いつ出しますか", "毎月1日に出す", 2);
  await item(32, 31, "直した版を送りますか", "直した版を送りますか → 直した版で送る", 3);
  await item(33, 31, "直した版を送りますか", "もう一回出して", 4);
  await item(34, 31, "PR をマージしてよいですか", "マージしてよい", 5);
  await item(40, 41, "進めますか", "少し保留にして", 1);
  await item(41, 41, "進めますか", "マージしてよい", 2);
});

test("対応表が無い・空の時は止まる。形が壊れている時も、判断を返さない", async () => {
  assert.deepEqual([(await look({ topic: "見えてはいけない題" })).kind, (await look({ decision_id: 1 })).kind], ["mission_index_missing", "mission_index_missing"]);
  await setIndex({ v: 1, missions: [] });
  assert.equal((await look({ decision_id: 1 })).kind, "mission_index_missing");
  await setIndex("{");
  await assert.rejects(look({ decision_id: 1 }));
  await setIndex(INDEX);
});

test("番号で引くと、論点ごとの今の決定が全部返る。言葉づかいで保留・聞き返し・伏せ字にしない", async () => {
  const r = await mission("901");
  assert.deepEqual([r.ok, r.result, r.total, r.mission], [true, "multiple", 6, { no: "901", title: "付せんの色と置き場", state: "concluded", has_open_points: false, state_only: false }]);
  const by = Object.fromEntries(r.rows.map((x) => [x.decision_id, x]));
  assert.ok(!by[1]); // 前の版は出ない
  assert.deepEqual([by[2].reusable, by[2].decision, by[3].reusable], [true, "松野さんが確かめてから青にする", true]);
  assert.deepEqual([4, 5, 6, 7].map((i) => [by[i].not_reusable_reason, by[i].decision]), [["not_started", null], ["expired", null], ["text_withheld", null], ["text_withheld", null]]);
  assert.deepEqual(ids(await mission("901-2")), [3]);
  assert.deepEqual(ids(await mission("901-9")), []);
  const one = await look({ target_type: "mission", target_id: `${T1}:11:p1` });
  assert.deepEqual([one.result, one.reusable, one.mission.no, ids(one)], ["reusable", true, "901", [2]]);
  assert.deepEqual([(await look({ decision_id: 1 })).rows[0].superseded_by, (await look({ topic: "ふせん会議" })).mission.no], [2, "901"]);
});

test("協議中は「結論なし」と分かる。知らない番号は no_match", async () => {
  for (const q of [{ target_type: "mission", target_id: "903" }, { topic: "ミッション903" }, { topic: "会議の時間" }]) {
    const r = await look(q);
    assert.deepEqual([r.result, r.reusable, r.rows, r.mission.title, r.mission.state], ["mission_open", false, [], "会議の時間の相談", "open"], JSON.stringify(q));
  }
  const none = await mission("999");
  assert.deepEqual([none.result, none.mission, none.rows], ["no_match", null, []]);
});

test("本人限定の件は題と状態だけ。アイテム・題目・ID・リンクのどれで引いても、判断の行は出ない", async () => {
  await put(8, { target_id: `${T2}:12:p1`, subject: "ミッション902 結論：見えてはいけない題", final_text: "見えてはいけない答え" });
  const head = { no: "902", title: "本人だけの架空の件", state: "open", has_open_points: true, state_only: true };
  for (const q of [{ target_type: "mission", target_id: "902" }, { target_type: "mission", target_id: `${T2}:12:p1` }, { target_type: "item", target_id: "12" }, { topic: "ミッション902" }, { topic: "本人だけの架空" }]) {
    const r = await look(q);
    assert.deepEqual([r.result, r.reusable, r.total, r.rows, r.mission], ["mission_open", false, 0, [], head], JSON.stringify(q));
  }
  for (const q of [{ decision_id: 8 }, { decision_id: 20 }, { decision_id: 21 }, { topic: "見えてはいけない題" }, { topic: "架空アイテム12" }]) assert.deepEqual([(await look(q)).result, (await look(q)).rows], ["no_match", []], JSON.stringify(q));
  await setIndex({ ...INDEX, missions: INDEX.missions.map((m) => (m.no === "902" ? { ...m, state: "concluded" } : m)) });
  assert.deepEqual([(await mission("902")).result, (await mission("902")).rows], ["mission_state_only", []]);
  await setIndex(INDEX);
});

test("アイテムで複数当たった時は、操作の答えを除いた一番新しい既決に current が付く", async () => {
  const r = await look({ target_type: "item", target_id: "31" });
  assert.deepEqual([r.result, r.reusable, r.current_decision_id, ids(r), r.rows.map((x) => x.current)], ["multiple", false, 32, [32, 31, 30], [true, false, false]]);
  // 「もう一回出して」は前の答えを消さない。マージの了承は基準として返さないが、同じ問いの前の答えは置き換える
  assert.deepEqual([(await look({ decision_id: 33 })).rows[0].state, (await look({ decision_id: 34 })).rows[0].state], ["not_a_decision", "operation"]);
  assert.equal((await db.query("select jugemu_private.operation_kind('orca_item', 'マージしてよい（今後この種は任せる）') k")).rows[0].k, null);
  const held = await look({ target_type: "item", target_id: "41" });
  assert.deepEqual([held.result, held.current_decision_id], ["no_match", null]);
  await put(42, { surface: "orca_item", action: "answer", target_type: "item", target_id: "31", subject: "架空アイテム31", ai_proposal: "次は?", final_text: "後で決める", decided_at: "2026-12-09T00:00:00Z" });
  assert.equal((await look({ target_type: "item", target_id: "31" })).current_decision_id, null); // 一番新しい答えが保留なら、古い版を「今」と言わない
});

test("権限: 対応表のビューと補助の関数は外から読めない。戻して 20270107・20270108 を当てると元の形になる", async () => {
  for (const role of ["anon", "authenticated", "service_role"]) {
    await db.exec(`set role ${role}`);
    for (const q of ["select * from jugemu_private.v_mission", "select * from jugemu_private.v_mission_issue", "select * from jugemu_private.v_decision_state", "select jugemu_private.operation_kind('orca_item', 'x')"]) await assert.rejects(db.query(q), /permission denied/, `${role} ${q}`);
    await db.exec("reset role");
  }
  assert.deepEqual((await db.query("select pg_get_userbyid(proowner) o, prosecdef d from pg_proc where proname = 'jugemu_decision_lookup'")).rows, [{ o: "jugemu_reader", d: true }]);
  await db.exec(DROP);
  await assert.rejects(look({ decision_id: 3 }));
  await db.exec(M07); await db.exec(M08);
  const r = await look({ decision_id: 3 });
  assert.deepEqual([r.data, r.rows[0].state, "mission" in r], ["live", "decided", false]);
});
