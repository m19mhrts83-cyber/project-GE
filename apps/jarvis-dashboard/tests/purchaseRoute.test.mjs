import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import {
  PURCHASE_ROUTE_KEY as KEY, parsePurchaseButton, purchaseRoutePayload, withoutPickBlocks,
} from "../lib/purchaseRoute.ts";

const at = "2026-12-29T00:00:00.000Z";
const deal = "00000000-0000-4000-8000-000000000001";

test("ボタンの値を読む", () => {
  assert.deepEqual(parsePurchaseButton("pr:back:re-vendor-abc123"), { action: "back", id: "re-vendor-abc123" });
  assert.deepEqual(parsePurchaseButton(`pr:this:${deal}:gha-a:1`), { action: "this", dealId: deal, id: "gha-a:1" });
  for (const v of ["pr:this:re-vendor-abc123", "pr:send:re-vendor-abc123", "vr:send:re-vendor-abc123", "pr:back:", ""]) {
    assert.equal(parsePurchaseButton(v), null, v);
  }
});

test("移す・戻す: 出した印を外す。元の payload は変えない", () => {
  const src = { keep: 1, slack_vr_posted_at: "x", slack_ma_posted_at: "x", slack_ma_pending: {}, [KEY]: { status: "posted" } };
  const back = purchaseRoutePayload(src, { action: "back", id: "t" }, at);
  assert.deepEqual(back, { keep: 1, [KEY]: { status: "returned", at } });
  const pick = purchaseRoutePayload(src, { action: "this", id: "t", dealId: deal }, at);
  assert.deepEqual(pick[KEY], { status: "requested", at, deal_id: deal });
  assert.equal(src[KEY].status, "posted");
});

test("どれでもない: 記録だけで出し直さない。返信のボタンは残る", () => {
  const src = { slack_vr_posted_at: "x", [KEY]: { status: "posted" } };
  const out = purchaseRoutePayload(src, { action: "none", id: "t" }, at);
  assert.equal(out.slack_vr_posted_at, "x");
  assert.deepEqual(out[KEY], { status: "posted", picked: "none", picked_at: at });
  const left = withoutPickBlocks([{ block_id: "purchase_pick_1" }, { block_id: "pr_actions_t" }, { type: "divider" }]);
  assert.equal(left.length, 2);
});

test("印の名前と block_id の頭は Python と同じ", () => {
  const py = readFileSync(new URL("../../../scripts/jarvis_purchase_route.py", import.meta.url), "utf8");
  assert.ok(py.includes(`ROUTE_KEY = "${KEY}"`));
  assert.ok(py.includes('"block_id": f"purchase_pick_{n}"'));
});
