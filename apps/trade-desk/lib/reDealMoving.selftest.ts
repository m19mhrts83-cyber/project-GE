/** 動いている物件（アイテム740 PR5）。データは全部架空。 実行: npx --yes tsx lib/reDealMoving.selftest.ts */
import assert from "node:assert/strict";
import { test } from "node:test";
import { cardFor, type DealRow, type EventRow, type HoshitoriInput } from "./hoshitori";
import { movingCards, movingNext, movingRows, seatThreads, slackThreadUrl } from "./reDealMoving";

const NOW = Date.parse("2026-01-20T03:00:00Z");
const deal = (id: string, over: Partial<DealRow> = {}): DealRow => ({
  id, title: `架空の戸建て ${id}`, status: "info", stage: null, stage_updated_at: null, inquiry_status: null, inquiry_sent_at: null,
  owner_handed_on: null, price_man: 100 + id.charCodeAt(0), area: null, property_fingerprint: null, summary_json: {},
  created_at: "2026-01-01T00:00:00Z", updated_at: "2026-01-02T00:00:00Z", ...over,
});
const said = (id: string, payload: Record<string, unknown>): EventRow => ({
  id: `e-${id}`, deal_id: id, event_type: "owner_said", actor: "x", summary: null, payload, occurred_at: "2026-01-10T00:00:00Z",
});
const thread = (state = "active", over = {}) => ({ slack_deal_active: { channel: "C0OLDTEST", ts: "11.22", state, ...over } });
const input = (deals: DealRow[], events: EventRow[] = []): HoshitoriInput => ({ deals, events, messages: [], loans: [], cities: [] });
const rows = (deals: DealRow[], events: EventRow[] = [], seats = new Map()) => movingRows(input(deals, events), seats, NOW);

test("星取表・買付と融資・Slack のスレッドが生きている物件を載せ、ただの候補と見送りは載せない", () => {
  const got = movingCards(input([
    deal("a", { inquiry_status: "awaiting_reply" }),
    deal("b", { status: "offer" }),
    deal("c", { summary_json: thread() }),
    deal("d"),
    deal("e", { status: "passed", inquiry_status: "has_reply" }),
    deal("f", { summary_json: thread("closed") }),
    deal("g", { status: "purchased", summary_json: thread() }),
  ]), NOW).map((c) => c.id).sort();
  assert.deepEqual(got, ["a", "b", "c"]);
});

test("担当・次の一手・期限は星取表と同じ。Slack へ渡す物も同じ", () => {
  const deals = [deal("a", { inquiry_status: "awaiting_reply" })];
  const events = [said("a", { next_action: "架空の一手", owner: "松野さん", due: "2026-01-15" })];
  const r = rows(deals, events)[0];
  assert.deepEqual([r.owner, r.next, r.due, r.overdue], ["松野さん", "架空の一手", "2026-01-15", true]);
  assert.equal(r.waiting, "次の一手が松野さん");
  assert.deepEqual(movingNext(movingCards(input(deals, events), NOW)).a, cardFor(input(deals, events), "a", NOW)!.next);
});

test("期限が無い物は null（画面は「期限なし」）。内見の予定があればその日", () => {
  assert.equal(rows([deal("b", { status: "offer" })])[0].due, null);
  const v = deal("v", { status: "viewing", summary_json: { pursue: true, viewing: { step: "scheduled", date: "2026-01-25" } } });
  assert.deepEqual([rows([v])[0].due, rows([v])[0].overdue], ["2026-01-25", false]);
});

test("松野さん待ちが先頭。月曜カードに答えていない物も待ちに数える", () => {
  const got = rows([deal("a", { inquiry_status: "awaiting_reply" }), deal("b", { status: "offer", summary_json: thread("needs_check") })]);
  assert.deepEqual(got.map((r) => [r.id, !!r.waiting]), [["b", true], ["a", false]]);
});

test("Slack リンク: 今のスレッド → 台帳の席 → 閉じたスレッド。消えた物はリンクにしない", () => {
  assert.equal(slackThreadUrl("C0OLDTEST", "11.22"), "https://slack.com/archives/C0OLDTEST/p1122");
  assert.equal(slackThreadUrl("javascript:x", "11.22"), null);
  const seat = { state: "posted", channel: "C0NEWTEST", ts: "33.44", aliases: ["b"] };
  const seats = seatThreads([
    { key: "purchase_thread:x", value: JSON.stringify(seat) },
    { key: "purchase_thread:c", value: { state: "posting" } },
    { key: "purchase_thread:d", value: "{" },
  ]);
  assert.deepEqual([...seats.keys()].sort(), ["b", "x"]);
  const url = (state: string, s = seats, over = {}) => rows([deal("b", { status: "offer", summary_json: thread(state, over) })], [], s)[0].slackUrl;
  assert.match(url("active")!, /C0OLDTEST/);
  assert.match(url("closed")!, /C0NEWTEST/);
  assert.match(url("closed", new Map())!, /C0OLDTEST/);
  assert.equal(url("missing", new Map()), null);
  assert.equal(url("closed", new Map(), { deleted_at: "2026-01-01" }), null);
});
