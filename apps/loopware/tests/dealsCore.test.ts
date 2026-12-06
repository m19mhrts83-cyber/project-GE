import { test } from "node:test";
import assert from "node:assert/strict";
import {
  availableActs,
  buildDealCards,
  decisionFor,
  isMissingTable,
  listingUrl,
  parseActBody,
  yieldPercent,
  type DealRequestRow,
  type DealRow,
} from "../lib/dealsCore.ts";
import { normalizeDecision } from "../lib/decisionContract.ts";

// 架空の物件（実在の取引先・物件・金額ではない）
const D1 = "11111111-1111-4111-8111-111111111111";
const D2 = "22222222-2222-4222-8222-222222222222";
const D3 = "33333333-3333-4333-8333-333333333333";
const deal = (id: string, over: Partial<DealRow> = {}): DealRow => ({
  id, title: `見本物件${id.slice(0, 1)}`, status: "viewing", match_score: 5, first_seen_at: "2026-12-01T00:00:00Z", summary_json: {}, ...over,
});
const req = (deal_id: string, over: Partial<DealRequestRow>): DealRequestRow => ({
  id: `r-${deal_id.slice(0, 1)}-${over.kind}-${over.status}`, deal_id, kind: "inquiry_draft", status: "requested", created_at: "2026-12-06T00:00:00Z", ...over,
});

test("並び: 結果あり → 依頼中 → 未判断（点数順）。依頼の無い見送りは出さない", () => {
  const cards = buildDealCards(
    [deal(D1, { match_score: 9 }), deal(D2, { match_score: 3 }), deal(D3, { status: "passed" })],
    [req(D2, { kind: "deep_research", status: "done", result: { verdict: "go_view", summary: "s", sources: ["x"] } })],
  );
  assert.deepEqual(cards.map((c) => c.id), [D2, D1]);
  assert.equal(cards[0].requests.deep_research?.label, "結果あり");
  assert.equal(cards[0].requests.deep_research?.tone, "ready");
});

test("状態の表示: 依頼済み／作成中／下書きあり／調査中", () => {
  const [c] = buildDealCards([deal(D1)], [
    req(D1, { kind: "inquiry_draft", status: "in_progress" }),
    req(D1, { kind: "deep_research", status: "requested", requested_by: "bot" }),
  ]);
  assert.equal(c.requests.inquiry_draft?.label, "作成中");
  assert.equal(c.requests.deep_research?.label, "依頼済み");
  assert.equal(c.requests.deep_research?.by, "bot");
  const [d] = buildDealCards([deal(D1)], [req(D1, { status: "done", result: { subject: "件名" } })]);
  assert.equal(d.requests.inquiry_draft?.label, "下書きあり");
});

test("同じ種類が複数なら、作業中を優先・次に新しい物", () => {
  const [c] = buildDealCards([deal(D1)], [
    req(D1, { id: "old", kind: "deep_research", status: "done", created_at: "2026-12-07T00:00:00Z" }),
    req(D1, { id: "new", kind: "deep_research", status: "in_progress", created_at: "2026-12-06T00:00:00Z" }),
  ]);
  assert.equal(c.requests.deep_research?.status, "in_progress");
});

test("押せるボタン: 依頼中の種類は押せない・結果ありはやり直せる・見送り済みは何も無い", () => {
  const [c] = buildDealCards([deal(D1)], [req(D1, { kind: "inquiry_draft", status: "requested" }), req(D1, { kind: "deep_research", status: "done" })]);
  assert.deepEqual(availableActs(c), ["deep_research", "pass"]);
  const [p] = buildDealCards([deal(D1, { status: "passed" })], [req(D1, { status: "cancelled" })]);
  assert.deepEqual(availableActs(p), []);
});

test("中身の確認: dealId は uuid・act は3つ・idemKey は8字以上", () => {
  assert.equal(parseActBody({ dealId: D1, act: "deep_research", idemKey: "lw-deal-abcdef" }).ok, true);
  assert.equal(parseActBody({ dealId: "x", act: "deep_research", idemKey: "lw-deal-abcdef" }).ok, false);
  assert.equal(parseActBody({ dealId: D1, act: "send", idemKey: "lw-deal-abcdef" }).ok, false);
  assert.equal(parseActBody({ dealId: D1, act: "pass", idemKey: "short" }).ok, false);
});

test("判断ログ: 契約を通る形。見送り=skipped・下書き=inquiry_draft(511)・調査=deep_research(117)", () => {
  for (const [act, action, emp] of [["inquiry_draft", "inquiry_draft", "511"], ["deep_research", "deep_research", "117"], ["pass", "skipped", "114"]] as const) {
    const p = parseActBody({ dealId: D1, act, idemKey: `lw-deal-${act}`, shownAt: "2026-12-06T00:00:00Z" });
    assert.ok(p.ok);
    const input = decisionFor(p.v, { id: D1, title: "見本物件", status: "viewing" }, "2026-12-06T00:00:30Z");
    const n = normalizeDecision({ ...input, payload: { ...input.payload, actor: "owner" } });
    assert.ok(n.ok, act);
    assert.equal(n.row.surface, "kurashift_deal");
    assert.equal(n.row.source, "loopware");
    assert.equal(n.row.action, action);
    assert.equal(n.row.employee, emp);
    assert.equal(n.row.target_id, D1);
    assert.equal(n.row.payload.deal_action, act);
    assert.equal(n.row.payload.outcome, act === "pass" ? "ng" : "take");
    assert.equal(n.row.payload.decide_ms, 30_000);
  }
});

test("掲載URL: Google 転送を外す・http(s) 以外は出さない", () => {
  assert.equal(listingUrl({ url: "https://www.google.com/url?q=https://example.com/p/1" }), "https://example.com/p/1");
  assert.equal(listingUrl({ grok: { listing_url: "https://example.com/a（掲載）" } }), "https://example.com/a");
  assert.equal(listingUrl({ url: "javascript:alert(1)" }), "");
  assert.equal(listingUrl({}), "");
});

test("表が無い（migration 未適用）を見分ける", () => {
  assert.equal(isMissingTable({ code: "PGRST205", message: "Could not find the table" }), true);
  assert.equal(isMissingTable({ code: "42P01" }), true);
  assert.equal(isMissingTable({ code: "23505", message: "duplicate key" }), false);
  assert.equal(isMissingTable(null), false);
});

test("利回り: 割合（0.1469）は % に直す・% のままの値はそのまま", () => {
  assert.equal(yieldPercent(0.1469), 14.69);
  assert.equal(yieldPercent(14.2), 14.2);
  assert.equal(yieldPercent(null), null);
});
