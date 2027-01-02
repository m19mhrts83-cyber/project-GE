// ジュゲムの判断の照会: ミッションの結論・開始日・操作の答え・本人限定（アイテム865）。実際の migration を PGlite に当てる。行は全部架空
import { test, before } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { createHash } from "node:crypto";
import { PGlite } from "@electric-sql/pglite";
import { buildMissions, parseMissionIndex } from "../lib/missions.ts";

const sql = (f) => readFileSync(new URL(`../supabase/${f}`, import.meta.url), "utf8");
const M07 = sql("migrations/20270107_jugemu_decision_lookup.sql");
const M08 = sql("migrations/20270108_jugemu_decision_lookup_live.sql");
// 時刻を動かして試すため、now() だけを試験の時計に替える
const CLOCK = "current_setting('test.now')::timestamptz";
const M15 = sql("migrations/20270115_jugemu_mission_lookup.sql").replaceAll("now()", CLOCK);
const DROP = sql("rollback/20270115_jugemu_mission_lookup_drop.sql");
const TOKEN = "t".repeat(64);
const T1 = "1700000001.000001";
const T2 = "1700000002.000002";
const T3 = "1700000003.000003";
const T4 = "1700000004.000004";
const INDEX = {
  v: 1,
  missions: [
    { no: "901", title: "付せんの色と置き場", aliases: ["ふせん会議"], thread: T1, items: [11], state: "concluded" },
    { no: "902", title: "本人だけの架空の件", thread: T2, items: [12], state: "open", restricted: true },
    { no: "903", title: "会議の時間の相談", thread: T3, items: [13], state: "open" },
    { no: "904", title: "期間つきの試し", thread: T4, items: [51], state: "concluded" },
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
const setClock = (t) => db.query("select set_config('test.now', $1, false)", [t]);
const setMarks = (marks) => db.query("insert into public.sync_meta (key, value) values ('decision_marks', $1) on conflict (key) do update set value = excluded.value", [JSON.stringify({ v: 1, marks })]);
// 画面に出る論点と判断 ID・状態（本番と同じ行を画面の組み立てに通す）
const screen = async (now) => {
  const rows = (await db.query("select id::int, decided_at, action, null as employee, target_id, subject, final_text, payload from public.owner_decisions where target_type = 'mission'")).rows;
  const all = buildMissions(parseMissionIndex(INDEX), rows.map((r) => ({ ...r, decided_at: r.decided_at.toISOString() })), Date.parse(now));
  return Object.fromEntries(all.missions.flatMap((m) => m.issues).map((i) => [i.key, [i.decisionId, i.state]]));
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
  await setClock("2027-01-02T12:00:00+09:00");
  await db.exec(M07); await db.exec(M08); await db.exec(M15);
  await db.exec(M15); // 当て直しても同じ
  const s = (t) => `ミッション901 結論：${t}`;
  await put(1, { target_id: `${T1}:11:p1`, subject: s("色"), final_text: "赤にする" });
  await put(2, { target_id: `${T1}:11:p1`, subject: s("色"), final_text: "松野さんが確かめてから青にする", decided_at: "2026-12-02T00:00:00Z", payload: { scope: "standing", idem_key: `mission:${T1}:11:p1:v2` } });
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
  assert.equal((await look({ decision_id: 1 })).kind, "decision_marks_missing");
  await setMarks({ 33: "show_again", 34: "operation", 41: "operation" });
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
  const held = await look({ target_type: "item", target_id: "41" });
  assert.deepEqual([held.result, held.current_decision_id], ["no_match", null]);
  await put(42, { surface: "orca_item", action: "answer", target_type: "item", target_id: "31", subject: "架空アイテム31", ai_proposal: "次は?", final_text: "後で決める", decided_at: "2026-12-09T00:00:00Z" });
  assert.equal((await look({ target_type: "item", target_id: "31" })).current_decision_id, null); // 一番新しい答えが保留なら、古い版を「今」と言わない
});

test("使い方は3つ: 別の問いの古い答えは「確かめてから使う」。今の版を取り消した後も「使ってよい」に戻らない", async () => {
  const q31 = { target_type: "item", target_id: "31" };
  const row31 = (over) => ({ surface: "orca_item", action: "answer", target_type: "item", target_id: "31", subject: "架空アイテム31", ...over });
  const view = async (q) => (await look(q)).rows.map((x) => [x.decision_id, x.usability, x.reusable, x.later_decision_id]);
  await db.query("delete from public.owner_decisions where id = 42"); // 前のテストの保留の行
  assert.deepEqual(await view(q31), [[32, "usable", true, null], [31, "confirm_first", false, 32], [30, "confirm_first", false, 32]]);
  const old = await look({ ...q31, decision_id: 30 });
  assert.deepEqual([old.result, old.reusable, old.rows[0].not_reusable_reason, old.rows[0].decision], ["confirm_first", false, "confirm_first", "この版で送る"]); // 本文は読める
  assert.deepEqual([(await look({ ...q31, decision_id: 32 })).result, (await look({ decision_id: 30 })).rows[0].usability], ["reusable", "do_not_use"]); // 範囲の記録が無い答えは、ID だけでは使わない
  // 「次回も」の答えは、どう引いても「確かめてから使う」
  await put(36, row31({ ai_proposal: "色は?", final_text: "赤", decided_at: "2026-11-30T00:00:00Z", payload: { scope: "standing" } }));
  for (const q of [{ decision_id: 36 }, { ...q31, decision_id: 36 }, { topic: "架空アイテム31", decision_id: 36 }]) assert.deepEqual(await view(q), [[36, "confirm_first", false, 32]]);
  // 32 を取り消す
  await put(35, row31({ action: "revoke", ai_proposal: "直した版を送りますか", final_text: "やめる", decided_at: "2026-12-08T00:00:00Z", payload: { revokes: 32 } }));
  for (const q of [q31, { topic: "架空アイテム31" }, ...[30, 31, 32, 36].flatMap((d) => [{ decision_id: d }, { ...q31, decision_id: d }])]) {
    const r = await look(q);
    assert.deepEqual([r.reusable, r.current_decision_id, r.rows.filter((x) => x.reusable || x.usability === "usable" || x.current)], [false, null, []], JSON.stringify(q));
  }
  assert.deepEqual([await view({ ...q31, decision_id: 30 }), (await view({ ...q31, decision_id: 32 }))[0][1]], [[[30, "confirm_first", false, 35]], "do_not_use"]);
});

test("同じ問いの前の答えと、後の行が ID で指した前の答えは「使わない」。後が操作の答えだけなら「使ってよい」のまま", async () => {
  const use = async (id) => { const r = (await look({ target_type: "item", target_id: "71", decision_id: id })).rows[0]; return [r.usability, r.state, r.superseded_by]; };
  const r71 = (day, over) => ({ surface: "orca_item", action: "answer", target_type: "item", target_id: "71", subject: "架空アイテム71", decided_at: `2026-12-0${day}T00:00:00Z`, ...over, payload: { scope: "standing", ...(over.payload || {}) } });
  await put(80, r71(1, { ai_proposal: "色は?", final_text: "赤" }));
  await put(81, r71(2, { ai_proposal: "入れる?", final_text: "当ててマージしてよい", payload: { answer_kind: "operation" } }));
  assert.deepEqual(await use(80), ["usable", "decided", null]);
  await put(82, r71(3, { ai_proposal: "色は?", final_text: "青" }));
  assert.deepEqual([await use(80), await use(82)], [["do_not_use", "superseded", 82], ["usable", "decided", null]]);
  await put(83, r71(4, { ai_proposal: "色をもう一度決めますか", final_text: "緑", payload: { prev_id: 82 } }));
  assert.deepEqual([await use(82), await use(83)], [["do_not_use", "superseded", 83], ["usable", "decided", null]]);
  await put(84, r71(5, { ai_proposal: "色の最後の確認", final_text: "黄", payload: { origin: "決めた人=松野さん／直した行=83／元=x" } }));
  assert.deepEqual([await use(83), await use(84)], [["do_not_use", "superseded", 84], ["usable", "decided", null]]);
});

test("今の版は論点ごとに1つ。画面と照会で同じ判断 ID になり、取り消した後に古い版が戻らない", async () => {
  const same = async (label) => {
    const now = "2027-01-02T12:00:00+09:00";
    const r = await mission("901");
    const shown = await screen(now);
    const current = Object.fromEntries(r.rows.filter((x) => x.current).map((x) => [x.target_id, x.decision_id]));
    assert.deepEqual(current, Object.fromEntries(Object.entries(shown).filter(([k, v]) => k.startsWith(T1) && v[1] !== "revoked").map(([k, v]) => [k, v[0]])), label);
    return current;
  };
  const before = await same("はじめ");
  assert.deepEqual([before[`${T1}:11:p1`], before[`${T1}:11:p3`], before[`${T1}:11:p4`], Object.keys(before).length], [2, 4, 5, 6]);
  assert.equal((await look({ target_type: "mission", target_id: `${T1}:11:p1` })).current_decision_id, 2);
  // 題が変わっても同じ論点。古い版は残らない
  await put(50, { target_id: `${T1}:11:p2`, subject: "ミッション901 結論：置き場（言い直し）", final_text: "机の左", decided_at: "2026-12-05T00:00:00Z" });
  assert.equal((await same("題を変えた版"))[`${T1}:11:p2`], 50);
  assert.equal((await look({ decision_id: 3 })).rows[0].state, "superseded");
  // コメントは決定ではない
  await put(51, { action: "comment", target_id: `${T1}:11:p1`, final_text: "あとで見る", decided_at: "2026-12-05T00:00:00Z" });
  assert.equal((await screen("2027-01-02T12:00:00+09:00"))[`${T1}:11:p1`][0], 2);
  await db.query("delete from public.owner_decisions where id = 51");
  // 新しい版を取り消す
  await put(52, { action: "revoke", target_id: `${T1}:11:p1`, subject: "ミッション901 結論：色", final_text: "やめる", decided_at: "2026-12-06T00:00:00Z", payload: { revokes: 2 } });
  assert.equal((await same("取り消しの後"))[`${T1}:11:p1`], undefined);
  const one = await look({ target_type: "mission", target_id: `${T1}:11:p1` });
  assert.deepEqual([one.current_decision_id, one.reusable, one.rows.some((x) => x.reusable || x.decision)], [null, false, false]);
  assert.deepEqual([(await look({ decision_id: 1 })).rows[0].state, (await look({ decision_id: 2 })).rows[0].reusable], ["superseded", false]);
  assert.equal((await screen("2027-01-02T12:00:00+09:00"))[`${T1}:11:p1`][1], "revoked");
  // アイテムも同じ
  const item = { surface: "orca_item", target_type: "item", target_id: "61", subject: "架空アイテム61", payload: {} };
  await put(60, { ...item, action: "answer", ai_proposal: "どれ?", final_text: "甲" });
  await put(61, { ...item, action: "answer", ai_proposal: "どちら?", final_text: "乙", decided_at: "2026-12-02T00:00:00Z" });
  await put(62, { ...item, action: "answer", ai_proposal: "入れる?", final_text: "当ててマージしてよい", decided_at: "2026-12-03T00:00:00Z", payload: { answer_kind: "operation" } });
  assert.equal((await look({ target_type: "item", target_id: "61" })).current_decision_id, 61);
  await put(63, { ...item, action: "revoke", ai_proposal: "どちら?", final_text: "やめる", decided_at: "2026-12-04T00:00:00Z", payload: { revokes: 61 } });
  assert.equal((await look({ target_type: "item", target_id: "61" })).current_decision_id, null);
});

test("期間つきの決定: 1/3 は開始前、1/4〜10 は有効、1/11 は期限切れ。ミッションとアイテムの両方・画面も同じ", async () => {
  const period = { scope: "once", condition: "試行 1/4〜1/10", valid_until: "2027-01-10T23:59:59+09:00" };
  const at = { decided_at: "2026-12-31T04:15:00Z" };
  const m = { ...at, target_id: `${T4}:51:p1`, subject: "ミッション904 結論：試し", final_text: "1週間だけ使う" };
  const i = { ...at, surface: "orca_item", target_type: "item", target_id: "51", subject: "架空アイテム51", ai_proposal: "使いますか", final_text: "1週間だけ使う" };
  await put(70, { ...m, payload: period });
  await put(71, { ...i, payload: period });
  // 開始日時を足した直しの行。決めた時刻は元と同じで、ID が後の方が今の版
  await put(72, { ...m, payload: { ...period, valid_from: "2027-01-04T09:00:00+09:00" } });
  await put(73, { ...i, payload: { ...period, valid_from: "2027-01-04T09:00:00+09:00" } });
  for (const [now, state, shown] of [
    ["2027-01-03T12:00:00+09:00", "not_started", "not_started"], ["2027-01-04T08:59:59+09:00", "not_started", "not_started"],
    ["2027-01-04T09:00:00+09:00", "decided", "active"], ["2027-01-10T23:59:00+09:00", "decided", "active"], ["2027-01-11T00:00:00+09:00", "expired", "expired"],
  ]) {
    await setClock(now);
    for (const [q, id] of [[{ target_type: "mission", target_id: "904" }, 72], [{ target_type: "item", target_id: "51" }, 73]]) {
      const r = await look(q);
      assert.deepEqual([ids(r), r.current_decision_id, r.rows[0].state, r.reusable, r.rows[0].decision], [[id], id, state, state === "decided", state === "decided" ? "1週間だけ使う" : null], `${now} ${q.target_type}`);
    }
    assert.deepEqual((await screen(now))[`${T4}:51:p1`], [72, shown], now);
  }
  await setClock("2027-01-02T12:00:00+09:00");
});

test("伏せ方の例外は、確認済みの結論の題と文の3語だけ。ほかの人名・ほかの欄・ほかの行は今までどおり伏せる", async () => {
  let id = 100;
  const key = () => `${T4}:51:p${id}`;
  const withheld = async (over, mark = true) => {
    id += 1;
    const target_id = key();
    await put(id, { target_id, subject: "ミッション904 結論：伏せ方", final_text: "赤にする", ...over, payload: { scope: "standing", ...(mark ? { idem_key: `mission:${target_id}:v1` } : {}), ...(over.payload || {}) } });
    const r = (await look({ decision_id: id })).rows[0];
    assert.equal(r.decision === null, r.not_reusable_reason === "text_withheld");
    return r.decision === null;
  };
  for (const t of ["松野さんが決める", "D 松野さんの時間", "番頭さん（1件ごと）", "管理会社を一覧に載せる", "まとめて松野さんへ説明する"]) assert.equal(await withheld({ final_text: t }), false, t);
  assert.equal(await withheld({ subject: "ミッション904 結論：管理会社は一覧に載せる" }), false);
  for (const t of ["林さんに聞く", "森 さんへ渡す", "佐藤さんに頼む", "小松野さんへ渡す", "架空管理会社に頼む", "カクウ管理会社に頼む", "松野さんと林さんで決める", "松野様へ", "架空不動産に頼む", "カクウ商店に頼む", "架空1万円", "先生に聞く", "番頭さんの口座 12345678"]) assert.equal(await withheld({ final_text: t }), true, t);
  assert.equal(await withheld({ ai_proposal: "松野さんが見ますか" }), true);
  assert.equal(await withheld({ payload: { condition: "番頭さんが見る時" } }), true);
  assert.equal(await withheld({ final_text: "松野さんが決める" }, false), true); // 締める手順で書いていない行
  await db.query("insert into public.owner_decisions (id, decided_at, surface, action, target_type, target_id, subject, final_text, note, payload) values (150, '2026-12-01', 'orca_chat', 'decide', 'mission', $1, '結論', '赤にする', '松野さんの都合', $2)", [`${T4}:51:p150`, { scope: "standing", idem_key: `mission:${T4}:51:p150:v1` }]);
  assert.equal((await look({ decision_id: 150 })).rows[0].not_reusable_reason, "text_withheld");
});

test("権限: 対応表のビューと補助の関数は外から読めない。戻して 20270107・20270108 を当てると元の形になる", async () => {
  for (const role of ["anon", "authenticated", "service_role"]) {
    await db.exec(`set role ${role}`);
    for (const q of ["select * from jugemu_private.v_mission", "select * from jugemu_private.v_mission_issue", "select * from jugemu_private.v_decision_state", "select * from jugemu_private.v_decision_marks", "select jugemu_private.without_known_words('x')"]) await assert.rejects(db.query(q), /permission denied/, `${role} ${q}`);
    await db.exec("reset role");
  }
  assert.deepEqual((await db.query("select pg_get_userbyid(proowner) o, prosecdef d from pg_proc where proname = 'jugemu_decision_lookup'")).rows, [{ o: "jugemu_reader", d: true }]);
  await db.exec(DROP);
  await assert.rejects(look({ decision_id: 3 }));
  // 戻し方の手順: 鍵を休ませる → 07（試験用の行）→ 08 → 鍵を戻す。本当に止めた鍵は戻らない
  await db.exec("insert into jugemu_private.tokens (label, token_sha256, revoked_at) values ('old', repeat('0', 64), '2026-12-01T00:00:00Z')");
  const step = (n) => DROP.split("\n").find((l) => l.startsWith(`--   ${n}. update`)).replace(/^--   \d\. /, "");
  await db.exec(step(1));
  await db.exec(M07);
  assert.equal((await look({ decision_id: 3 })).kind, "not_authorized");
  await db.exec(M08);
  await db.exec(step(3));
  assert.deepEqual((await db.query("select label from jugemu_private.tokens where revoked_at is null")).rows, [{ label: "test" }]);
  const r = await look({ decision_id: 3 });
  assert.deepEqual([r.data, r.rows[0].state, "mission" in r], ["live", "decided", false]);
});
