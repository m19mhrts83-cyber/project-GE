import { test } from "node:test";
import assert from "node:assert/strict";
import { summarizeRecordHealth, statusLabel } from "../lib/recordHealth.ts";

const rows = [
  { check_date: "2026-12-07", check_name: "owner_decisions:orca_chat", status: "miss", owner_bot: "大佐" },
  { check_date: "2026-12-08", check_name: "owner_decisions:summary", status: "ok",
    metrics: { target: "2026-12-07", day: { triage: 11, orca_item: 13 }, week: { triage: 200 }, zero: ["orca_chat"] } },
  { check_date: "2026-12-08", check_name: "owner_decisions:orca_chat", status: "escalated", owner_bot: "大佐", detail: "0 件" },
  { check_date: "2026-12-08", check_name: "owner_decisions:slack*", status: "miss", detail: "0 件" },
  { check_date: "2026-12-08", check_name: "orca_item:unrecorded", status: "ok", auto_fixed: true, metrics: { unrecorded: 3, auto_inserted: 3 } },
  { check_date: "2026-12-08", check_name: "diary:2026-12-07:mac", status: "ok" },
  { check_date: "2026-12-08", check_name: "diary:2026-12-07:drive", status: "miss" },
  { check_date: "2026-12-08", check_group: "usage", check_name: "usage:claude", status: "miss" },
];

test("記録の健康: 最新の朝だけで、2日続きを先頭に", () => {
  const h = summarizeRecordHealth(rows);
  assert.equal(h.checkDate, "2026-12-08");
  assert.equal(h.target, "2026-12-07");
  assert.deepEqual(h.day, [["orca_item", 13], ["triage", 11]]);
  assert.deepEqual(h.zero, ["orca_chat"]);
  assert.deepEqual(h.problems.map((r) => r.check_name), ["owner_decisions:orca_chat", "diary:2026-12-07:drive", "owner_decisions:slack*"]);
  assert.equal(h.escalated, 1);
  assert.equal(h.unrecorded, 3);
  assert.equal(h.autoInserted, 3);
  assert.deepEqual(h.diary, [{ date: "2026-12-07", mac: "ok", drive: "miss" }]);
});

test("記録の健康: 空なら checkDate は null。ほかの group は数えない", () => {
  assert.equal(summarizeRecordHealth([]).checkDate, null);
  assert.equal(summarizeRecordHealth([rows[7]]).checkDate, null);
  assert.equal(statusLabel("escalated"), "2日続き");
});

test("記録の健康: 既知の欠け（known）は欠けに数えず、灰色の別枠に", () => {
  const h = summarizeRecordHealth([
    { check_date: "2026-12-09", check_name: "diary:2026-11-30:mac", status: "known", detail: "既知の欠け" },
    { check_date: "2026-12-09", check_name: "diary:2026-11-30:drive", status: "known" },
    { check_date: "2026-12-09", check_name: "diary:2026-12-08:mac", status: "ok" },
  ]);
  assert.equal(h.problems.length, 0);
  assert.equal(h.escalated, 0);
  assert.deepEqual(h.known.map((r) => r.check_name), ["diary:2026-11-30:drive", "diary:2026-11-30:mac"]);
  assert.equal(statusLabel("known"), "既知");
});

test("記録の健康: 日記の中身の一致と7日の届き方を出す。行が無い朝は null", () => {
  const h = summarizeRecordHealth([
    { check_date: "2027-01-08", check_name: "diary_match:30d", status: "ok", detail: "30日の日記 21 件のうち Mac と Drive が一致 21 件" },
    { check_date: "2027-01-08", check_name: "diary_week:7d", status: "ok", detail: "7日のうち 6 日届いた（届いていない日 1/3）" },
  ]);
  assert.match(h.diaryMatch, /一致 21 件/);
  assert.match(h.diaryWeek, /1\/3/);
  assert.equal(h.problems.length, 0);
  assert.equal(summarizeRecordHealth(rows).diaryMatch, null);
});
