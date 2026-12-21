import { test } from "node:test";
import assert from "node:assert/strict";
import { countsText, displayName, reasonText, sortItems } from "../lib/dealStall113.ts";

const it = (ref, priority, idle_days, extra = {}) => ({
  deal_id: `id-${ref}`, ref, stage: "買付", idle_days, priority, due: false, viewing_overdue: false, no_date: false, ...extra,
});

test("高→中→低、同じ優先度は日数の長い順", () => {
  const out = sortItems([it("a", "low", 3), it("b", "mid", 15), it("c", "high", 22), it("d", "mid", 18)]);
  assert.deepEqual(out.map((x) => x.ref), ["c", "d", "b", "a"]);
});

test("理由の文字", () => {
  assert.equal(reasonText(it("a", "mid", 15, { viewing_overdue: true })), "15日動きなし・内見日超過");
  assert.equal(reasonText(it("a", "low", null, { no_date: true, due: true })), "動いた日が出せない・次回確認日超過");
});

test("読めなかった回は停滞0件と書かない", () => {
  const failed = { status: "failed", stalled: null, targets: null, high: null, mid: null, low: null };
  assert.match(countsText(failed), /停滞0件ではありません/);
  assert.equal(countsText({ status: "ok", stalled: 2, targets: 5, high: 1, mid: 1, low: 0 }), "停滞 2件（高 1／中 1／低 0）・対象 5件");
});

test("名前が引けなければ伏せた印", () => {
  const titles = new Map([["id-a", "見本の案件"]]);
  assert.equal(displayName(it("a", "mid", 15), titles), "見本の案件");
  assert.equal(displayName(it("b", "mid", 15), titles), "案件 b");
});
