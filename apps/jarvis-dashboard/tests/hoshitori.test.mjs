// 星取表（アイテム607）の判定。物件はテスト用の架空の値だけ。
import assert from "node:assert/strict";
import test from "node:test";
import { buildBoard, titleKey } from "../lib/hoshitori.ts";

const NOW = Date.parse("2026-01-20T12:00:00+09:00");
const cities = [{ pref_name: "愛知県", city_name: "見本市" }, { pref_name: "岐阜県", city_name: "例町" }];
const deal = (id, extra = {}) => ({
  id, title: "[Grok調査] 見本市 架空町一丁目 111万", status: "viewing", stage: "candidate", stage_updated_at: "2026-01-02T00:00:00Z",
  inquiry_status: "none", inquiry_sent_at: null, owner_handed_on: null, price_man: 111, area: "名古屋",
  property_fingerprint: null, summary_json: {}, created_at: "2026-01-01T00:00:00Z", updated_at: "2026-01-02T00:00:00Z", ...extra,
});
const ev = (deal_id, event_type, payload = {}, occurred_at = "2026-01-05T10:00:00+09:00") => ({
  id: `${deal_id}-${event_type}-${occurred_at}`, deal_id, event_type, actor: "テスト", summary: event_type, payload, occurred_at,
});
const board = (deals, events = [], extra = {}) => buildBoard({ deals, events, messages: [], loans: [], cities, ...extra }, NOW);
const marks = (card) => Object.fromEntries(Object.entries(card.cells).map(([k, c]) => [k, c.mark]));

test("返事ありなのに送った日が空なら、資料請求は？で担当と期限が付き3日超が分かる", () => {
  const b = board([deal("a", { inquiry_status: "has_reply" })]);
  const c = b.active[0];
  assert.equal(c.cells.inquiry.mark, "unknown");
  assert.equal(c.cells.reply.mark, "unknown");
  assert.equal(c.cells.consult.mark, "none");
  assert.equal(c.cells.inquiry.unknown.due, "2026-01-05");
  assert.equal(c.cells.inquiry.unknown.overdue, true);
  assert.equal(b.overdue.length, 2);
  assert.equal(c.consultStop, false);
});

test("送った日と返事の記録がそろえば○。運営相談は空のまま", () => {
  const b = board(
    [deal("a", { inquiry_status: "has_reply", inquiry_sent_at: "2026-01-03T09:00:00+09:00", stage: "replied" })],
    [ev("a", "inquiry_reply", {}, "2026-01-04T08:00:00+09:00")]
  );
  const m = marks(b.active[0]);
  assert.equal(m.inquiry, "ok");
  assert.equal(m.reply, "ok");
  assert.equal(m.consult, "none");
  assert.equal(m.desk, "none");
});

test("返事に足りない物があれば△で名前を出す", () => {
  const b = board(
    [deal("a", { inquiry_status: "has_reply", inquiry_sent_at: "2026-01-03T09:00:00+09:00" })],
    [ev("a", "inquiry_reply", { missing: ["接道"] })]
  );
  assert.equal(b.active[0].cells.reply.mark, "partial");
  assert.match(b.active[0].cells.reply.reason, /接道/);
});

test("机上の確認は5項目そろった時だけ○。机上まで来て運営相談が無ければ先頭で止める", () => {
  const all = Object.fromEntries(["land", "hazard", "rent", "repair", "road"].map((k) => [k, { state: "ok" }]));
  const run = (items) =>
    board([deal("a", { inquiry_sent_at: "2026-01-03T09:00:00+09:00" })], [ev("a", "note", { action: "desk_check", items })]).active[0];
  assert.equal(run(all).cells.desk.mark, "ok");
  const short = run({ ...all, road: { state: "partial", note: "道路の種別" } });
  assert.equal(short.cells.desk.mark, "partial");
  assert.match(short.cells.desk.reason, /接道と再建築（道路の種別）/);
  assert.equal(short.consultStop, true);
  assert.match(short.stops[0], /運営へ購入相談がまだ/);
  const { road, ...four } = all;
  assert.equal(run(four).cells.desk.mark, "partial");
  assert.equal(run({ ...all, road: { state: "ng" } }).cells.desk.mark, "ng");
});

test("内見の記録があるのに運営相談が無ければ？で止め、確かめた記録があれば空に戻る", () => {
  const base = deal("a", { inquiry_sent_at: "2026-01-03T09:00:00+09:00" });
  const before = board([base], [ev("a", "viewing_done")]).active[0];
  assert.equal(before.cells.consult.mark, "unknown");
  assert.equal(before.consultStop, true);
  const after = board([base], [ev("a", "viewing_done"), ev("a", "note", { action: "unei_consult_checked_none" })]).active[0];
  assert.equal(after.cells.consult.mark, "none");
  assert.equal(after.consultStop, true);
});

test("運営相談と回答の記録で○。見送りの回答は×", () => {
  const base = deal("a", { inquiry_sent_at: "2026-01-03T09:00:00+09:00" });
  const sent = board([base], [ev("a", "unei_consult_sent")]).active[0];
  assert.equal(sent.cells.consult.mark, "ok");
  assert.equal(sent.cells.answer.mark, "partial");
  assert.equal(sent.consultStop, false);
  const old = board([base], [ev("a", "ops_consult_form_submitted"), ev("a", "note", { action: "ops_consult_answered" })]).active[0];
  assert.equal(old.cells.consult.mark, "ok");
  assert.equal(old.cells.answer.mark, "ok");
  const no = board([base], [ev("a", "unei_consult_sent"), ev("a", "unei_reply", { verdict: "見送り" })]).active[0];
  assert.equal(no.cells.answer.mark, "ng");
});

test("物件の行の status=viewing だけでは内見と数えない。段階だけの内見は？", () => {
  const c = board([deal("a", { inquiry_sent_at: "2026-01-03T09:00:00+09:00" })]).active[0];
  assert.equal(c.cells.viewing.mark, "none");
  const s = board([deal("a", { inquiry_sent_at: "2026-01-03T09:00:00+09:00", stage: "viewing" })]).active[0];
  assert.equal(s.cells.viewing.mark, "unknown");
});

test("調査の依頼（Grok へ渡した）だけの行は載せない", () => {
  const b = board([
    deal("a", { inquiry_status: "awaiting_grok", inquiry_sent_at: "2026-01-03T09:00:00Z", summary_json: { inquiry_channel: "grok_handoff" } }),
  ]);
  assert.equal(b.active.length + b.passed.length + b.excluded.length, 0);
});

test("配信メール由来の行は外す。松野さんが続けるとした物は残す", () => {
  const d = deal("a", { title: "新着物件：架空", inquiry_status: "awaiting_reply" });
  assert.equal(board([d]).excluded.length, 1);
  assert.equal(board([d], [ev("a", "note", { action: "continue" })]).active.length, 1);
});

test("同じ物件は1行にまとめる（重複の印・題名と価格）", () => {
  assert.equal(
    titleKey({ title: "[Grok調査] 見本市架空町 向山2棟111万", price_man: 111 }),
    titleKey({ title: "[Grok調査] 見本市架空町 向山 追記 portal_sent", price_man: 111 })
  );
  const b = board(
    [
      deal("a", { inquiry_status: "awaiting_reply" }),
      deal("b", { status: "archived", summary_json: { duplicate_of: "a" }, title: "別の題名", price_man: 999 }),
    ],
    [ev("b", "inquiry_sent")]
  );
  assert.equal(b.active.length, 1);
  assert.equal(b.active[0].cells.inquiry.mark, "ok");
  assert.equal(b.active[0].memberIds.length, 2);
});

test("松野さんの一言（段と記号）はそのセルに効き、次の一手も差し替える", () => {
  const c = board(
    [deal("a", { inquiry_sent_at: "2026-01-03T09:00:00+09:00" })],
    [ev("a", "owner_said", { words: "内見はやめる", step: "viewing", mark: "ng", next_action: "指値は出さない", owner: "ワムウ", due: "2026-01-25" })]
  ).active[0];
  assert.equal(c.cells.viewing.mark, "ng");
  assert.equal(c.next.text, "指値は出さない");
  assert.equal(c.next.due, "2026-01-25");
});

test("見送りの行は別の一覧に入り、止まった段が×になる", () => {
  const b = board([deal("a", { status: "passed", stage: "passed", inquiry_sent_at: "2026-01-03T09:00:00+09:00" })]);
  assert.equal(b.active.length, 0);
  assert.equal(b.passed[0].cells.reply.mark, "ng");
  assert.equal(b.passed[0].consultStop, false);
});

test("推奨エリア", () => {
  const area = (title) => board([deal("a", { title, area: null, inquiry_status: "awaiting_reply" })]).active[0].area.rank;
  assert.equal(area("見本市の戸建て"), 1);
  assert.equal(area("例町の戸建て"), 2);
  assert.equal(area("よその市の戸建て"), 3);
});
