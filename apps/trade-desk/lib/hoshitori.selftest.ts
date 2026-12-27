/**
 * 星取表（アイテム607／652）の判定。物件はテスト用の架空の値だけ。
 * Run: npx tsx lib/hoshitori.selftest.ts
 */
import assert from "node:assert/strict";
import test from "node:test";
import { buildBoard, cardFor, titleKey, type Card, type DealRow, type EventRow, type HoshitoriInput } from "./hoshitori";
import { rowCell, starRow, summarize } from "./hoshitoriSummary";

const NOW = Date.parse("2026-01-20T12:00:00+09:00");
const cities = [{ pref_name: "愛知県", city_name: "見本市" }, { pref_name: "岐阜県", city_name: "例町" }];
const deal = (id: string, extra: Partial<DealRow> = {}): DealRow => ({
  id, title: "[Grok調査] 見本市 架空町一丁目 111万", status: "viewing", stage: "candidate", stage_updated_at: "2026-01-02T00:00:00Z",
  inquiry_status: "none", inquiry_sent_at: null, owner_handed_on: null, price_man: 111, area: "名古屋",
  property_fingerprint: null, summary_json: {}, created_at: "2026-01-01T00:00:00Z", updated_at: "2026-01-02T00:00:00Z", ...extra,
});
const ev = (deal_id: string, event_type: string, payload: Record<string, unknown> = {}, occurred_at = "2026-01-05T10:00:00+09:00"): EventRow => ({
  id: `${deal_id}-${event_type}-${occurred_at}`, deal_id, event_type, actor: "テスト", summary: event_type, payload, occurred_at,
});
const board = (deals: DealRow[], events: EventRow[] = [], extra: Partial<HoshitoriInput> = {}) => buildBoard({ deals, events, messages: [], loans: [], cities, ...extra }, NOW);
const marks = (card: Card) => Object.fromEntries(Object.entries(card.cells).map(([k, c]) => [k, c.mark]));

test("返事ありなのに送った日が空なら、資料請求は？で担当と期限が付き3日超が分かる", () => {
  const b = board([deal("a", { inquiry_status: "has_reply" })]);
  const c = b.active[0];
  assert.equal(c.cells.inquiry.mark, "unknown");
  assert.equal(c.cells.reply.mark, "unknown");
  assert.equal(c.cells.consult.mark, "none");
  assert.equal(c.cells.inquiry.unknown!.due, "2026-01-05");
  assert.equal(c.cells.inquiry.unknown!.overdue, true);
  assert.equal(b.overdue.length, 2);
  assert.equal(c.consultStop, false);
});

test("送った日と返事の記録がそろえば○。運営相談は空のまま", () => {
  const b = board(
    [deal("a", { inquiry_status: "has_reply", inquiry_sent_at: "2026-01-03T09:00:00+09:00", stage: "replied" })],
    [ev("a", "inquiry_sent", {}, "2026-01-03T09:00:00+09:00"), ev("a", "inquiry_reply", {}, "2026-01-04T08:00:00+09:00")]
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
  const run = (items: Record<string, unknown>) =>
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
  const b = board([deal("a", { status: "passed", stage: "passed", inquiry_sent_at: "2026-01-03T09:00:00+09:00" })], [ev("a", "inquiry_sent")]);
  assert.equal(b.active.length, 0);
  assert.equal(b.passed[0].cells.reply.mark, "ng");
  assert.equal(b.passed[0].consultStop, false);
});

test("推奨エリア", () => {
  const area = (title: string) => board([deal("a", { title, area: null, inquiry_status: "awaiting_reply" })]).active[0].area.rank;
  assert.equal(area("見本市の戸建て"), 1);
  assert.equal(area("例町の戸建て"), 2);
  assert.equal(area("よその市の戸建て"), 3);
});

test("列 inquiry_sent_at だけでは○にしない（要確認）。出来事か控えがあれば○", () => {
  const onlyRow = board([deal("a", { inquiry_sent_at: "2026-01-03T09:00:00+09:00", summary_json: { inquiry_channel: "listing_web" } })]).active[0];
  assert.equal(onlyRow.cells.inquiry.mark, "unknown");
  assert.match(onlyRow.cells.inquiry.reason, /列にだけ/);
  const withEvent = board([deal("a", { inquiry_sent_at: "2026-01-03T09:00:00+09:00" })], [ev("a", "inquiry_listing_web")]).active[0];
  assert.equal(withEvent.cells.inquiry.mark, "ok");
  const withReceipt = board([deal("a", { inquiry_sent_at: "2026-01-03T09:00:00+09:00" })], [], {
    messages: [{ deal_id: "a", direction: "outbound", kind: "first_inquiry", occurred_at: "2026-01-03T09:00:00+09:00", subject: "架空の件名" }],
  }).active[0];
  assert.equal(withReceipt.cells.inquiry.mark, "ok");
});

test("Grok への依頼（grok_handoff）の行は、列に日付があっても載せない", () => {
  const b = board([deal("a", { inquiry_sent_at: "2026-01-03T09:00:00Z", summary_json: { inquiry_channel: "grok_handoff" } })]);
  assert.equal(b.active.length, 0);
});

test("星取1行は ○・要確認・見送り（理由1行）・まだ の4つ", () => {
  assert.equal(rowCell({ mark: "ok", reason: "", evidence: [] }).text, "○");
  assert.equal(rowCell({ mark: "unknown", reason: "x", evidence: [] }).text, "要確認");
  assert.equal(rowCell({ mark: "ng", reason: "見送り（架空の理由）", evidence: [] }).text, "見送り（架空の理由）");
  assert.equal(rowCell({ mark: "partial", reason: "返事待ち", evidence: [] }).text, "まだ");
  assert.equal(rowCell({ mark: "none", reason: "", evidence: [] }).text, "まだ");
  const c = board([deal("a", { inquiry_status: "awaiting_reply" })], [ev("a", "inquiry_sent")]).active[0];
  const row = starRow(c);
  assert.deepEqual(row.cells.map((x) => x.label), ["資料請求", "運営相談", "内見", "指値・買付", "融資"]);
  assert.equal(row.cells[0].text, "○");
  assert.match(row.href, /deals\?deal=a$/);
});

test("要約: 進行中・判断待ち・期限超過の数と上位5件", () => {
  const deals = ["a", "b", "c", "d", "e", "f"].map((id) => deal(id, { title: `[Grok調査] 架空${id}の戸建て 二階`, price_man: 100 + id.charCodeAt(0), inquiry_status: "awaiting_reply" }));
  const events = [
    ...deals.map((d) => ev(d.id, "inquiry_sent")),
    ev("a", "note", { action: "desk_check", items: Object.fromEntries(["land", "hazard", "rent", "repair", "road"].map((k) => [k, { state: "ok" }])) }),
  ];
  const s = summarize(buildBoard({ deals: [...deals, deal("g", { inquiry_status: "has_reply" })], events, messages: [], loans: [], cities }, NOW), NOW);
  assert.equal(s.counts.active, 7);
  assert.equal(s.counts.overdue, 1);
  assert.equal(s.counts.waiting, 1);
  assert.equal(s.top.length, 5);
  assert.equal(s.allPath, "/realestate/hoshitori");
});

test("物件ページの1行は、載せる範囲の外でも作る", () => {
  const input = { deals: [deal("a")], events: [], messages: [], loans: [], cities };
  assert.equal(buildBoard(input, NOW).active.length, 0);
  const c = cardFor(input, "a", NOW);
  assert.ok(c);
  assert.equal(starRow(c!).cells.every((x) => x.text === "まだ"), true);
  assert.equal(cardFor(input, "zzz", NOW), null);
});
