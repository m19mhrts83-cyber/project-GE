/**
 * 候補の一括整理の判定（アイテム740）。値は架空。
 * Run: npx tsx lib/reDealCleanup.selftest.ts
 */
import assert from "node:assert/strict";
import test from "node:test";
import { cleanupReasons, type CleanupDealFields } from "./reDealCleanup";

const NOW = Date.parse("2030-02-01T00:00:00Z");
const deal = (extra: Partial<CleanupDealFields> = {}) =>
  ({ id: "d1", title: "見本", status: "info", match_score: 0.5, updated_at: "2030-01-31T00:00:00Z", summary_json: {}, ...extra }) as CleanupDealFields;

test("業者の返信の印がある行は、点数・エリアでは整理候補にしない。放置は今まで通り", () => {
  assert.deepEqual(cleanupReasons(deal(), NOW), ["low_score", "out_of_area"]);
  assert.deepEqual(cleanupReasons(deal({ summary_json: { vendor_reply: true } }), NOW), []);
  assert.deepEqual(cleanupReasons(deal({ summary_json: { vendor_reply: true }, updated_at: "2029-12-01T00:00:00Z" }), NOW), ["stale_30d"]);
});
