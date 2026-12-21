import { test } from "node:test";
import assert from "node:assert/strict";
import { countsText, lightSummaryText, sortFindings, unconfirmedText } from "../lib/appSecurity319.ts";

const row = (extra = {}) => ({
  run_id: "r1", ran_at: "2026-12-21T12:00:00Z", kind: "deep", target: "kurashift", status: "ok",
  findings_total: 2, high: 1, mid: 1, low: 0, findings: [], unconfirmed: [], weekly: null, head_line: null, ...extra,
});

test("高→中→低、同じ重さは場所の順", () => {
  const f = (id, severity, location) => ({ id, category: "認可", severity, location });
  const out = sortFindings([f("a", "low", "x"), f("b", "high", "z"), f("c", "high", "a"), f("d", "mid", "m")]);
  assert.deepEqual(out.map((x) => x.id), ["c", "b", "d", "a"]);
});

test("結果が無い・失敗の回は指摘0件と書かない", () => {
  assert.match(countsText(row({ status: "failed" })), /指摘0件ではありません/);
  assert.match(countsText(row({ findings_total: null, high: null })), /指摘0件ではありません/);
  assert.equal(countsText(row()), "指摘 2件（高 1／中 1／低 0）");
  assert.match(countsText(row({ kind: "light", weekly: null })), /0件ではありません/);
});

test("見られなかった所", () => {
  assert.equal(unconfirmedText(row({ unconfirmed: ["Vercel の設定"] })), "未確認（入口なし）: Vercel の設定");
  assert.equal(unconfirmedText(row()), "");
});

test("最新の軽い点検の1行", () => {
  const light = row({ kind: "light", status: "partial", weekly: { counts_app: { 要対応: 0, 注意: 2 } }, unconfirmed: ["a", "b"] });
  assert.equal(lightSummaryText(light), "要対応 0・注意 2・未確認 2");
  assert.match(lightSummaryText(row({ kind: "light", weekly: null })), /0件ではありません/);
});
