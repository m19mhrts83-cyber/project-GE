import { test } from "node:test";
import assert from "node:assert/strict";
import { indexForDate, markerPositions } from "../lib/quietEdgeMarkers.ts";

// 日付はすべて架空
const dates = ["2030-01-01", "2030-01-02", "2030-01-03", "2030-01-04", "2030-01-05"];
const xAt = (i) => 100 + i * 100;

test("マーカー: 日付が一致する点はその添字、間は補間、範囲外は null", () => {
  assert.equal(indexForDate(dates, "2030-01-03"), 2);
  assert.equal(indexForDate(["2030-01-01", "2030-01-03"], "2030-01-02"), 0.5);
  assert.equal(indexForDate(dates, "2029-12-31"), null);
  assert.equal(indexForDate(dates, "2030-02-01"), null);
  assert.equal(indexForDate(dates, "bad"), null);
});

test("マーカー: 空・未指定なら何も描かない（従来どおり）", () => {
  assert.deepEqual(markerPositions(dates, [], xAt), []);
  assert.deepEqual(markerPositions(dates, undefined, xAt), []);
  assert.deepEqual(markerPositions([], ["2030-01-01"], xAt), []);
});

test("マーカー: 重複は1本、範囲外は除外、x は xAt に従う", () => {
  const r = markerPositions(dates, ["2030-01-03", "2030-01-03", "2031-01-01"], xAt);
  assert.equal(r.length, 1);
  assert.equal(r[0].x, 300);
});

test("マーカー: 近い縦線はラベル段を交互にして重ならない", () => {
  const near = markerPositions(dates, ["2030-01-02", "2030-01-03"], (i) => i * 20);
  assert.deepEqual(near.map((m) => m.row), [0, 1]);
  const far = markerPositions(dates, ["2030-01-02", "2030-01-05"], xAt);
  assert.deepEqual(far.map((m) => m.row), [0, 0]);
});

import { doneTreatmentDates } from "../lib/quietEdgeContext.ts";

test("治療日: done だけを JST の暦日で引く。予定・未定・日付なしは引かない", () => {
  const r = doneTreatmentDates([
    { scheduled_at: "2030-01-02T15:00:00+00:00", status: "done" }, // JST 1/3 0:00
    { scheduled_at: "2030-01-02T15:00:00+00:00", status: "done" }, // 重複
    { scheduled_at: "2030-01-10T06:00:00+00:00", status: "done" },
    { scheduled_at: "2030-02-01T06:00:00+00:00", status: "scheduled" },
    { scheduled_at: null, status: "planned" },
    { scheduled_at: "2030-03-01T06:00:00+00:00", status: "cancelled" },
  ]);
  assert.deepEqual(r, ["2030-01-03", "2030-01-10"]);
});
