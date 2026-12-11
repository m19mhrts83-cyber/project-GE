import { test } from "node:test";
import assert from "node:assert/strict";
import {
  NO_ROOM,
  ago,
  countStates,
  dailyGreenRate,
  greenRate,
  groupByRoom,
  intervalLabel,
  isStale,
  latestRows,
  parseMeta,
  summaryLine,
  viewRow,
} from "../lib/scheduleWatch.ts";

const row = (o) => ({ job_id: "orca:a", day: "2026-12-11", room: "300", label: "朝の定時", state: "green", streak_days: 5, note: "異常なし", ...o });
const NOW = Date.parse("2026-12-11T12:00:00+09:00");

test("いちばん新しい日の行だけを出す", () => {
  const r = latestRows([row({ day: "2026-12-10" }), row({ job_id: "orca:b" }), row({})]);
  assert.deepEqual(r.map((x) => x.job_id), ["orca:b", "orca:a"]);
});

test("🟢は連続日数、ほかは理由を出す", () => {
  assert.equal(viewRow(row({}), false).why, "異常なし 5日連続");
  assert.equal(viewRow(row({ note: "常駐・動いている" }), false).why, "常駐・動いている");
  assert.equal(viewRow(row({ state: "black", note: "予定を過ぎても走っていない" }), false).why, "予定を過ぎても走っていない");
});

test("収集が止まっている間は⚫にする（⚪はそのまま）", () => {
  assert.equal(isStale("2026-12-11T09:00:00+09:00", NOW), true);
  assert.equal(isStale("2026-12-11T11:00:00+09:00", NOW), false);
  assert.equal(isStale(undefined, NOW), true);
  const v = viewRow(row({}), true);
  assert.equal(v.shown, "black");
  assert.match(v.why, /収集が止まっている.*🟢/);
  assert.equal(viewRow(row({ state: "white" }), true).shown, "white");
});

test("室ごと・悪い順。持ち主未定は最後", () => {
  const rows = [
    row({ job_id: "a", room: null }),
    row({ job_id: "b", room: "300", state: "red", note: "途中で失敗" }),
    row({ job_id: "c", room: "300" }),
    row({ job_id: "d", room: "100" }),
  ].map((r) => viewRow(r, false));
  const g = groupByRoom(rows, { 300: "品質・タスク" });
  assert.deepEqual(g.map((x) => x.room), ["100", "300", NO_ROOM]);
  assert.equal(g[1].name, "品質・タスク");
  assert.equal(g[1].worst, "red");
  assert.deepEqual(g[1].rows.map((x) => x.job_id), ["b", "c"]);
  assert.equal(summaryLine(countStates(rows)), "全4本中 🟢3 🟡0 🔴1 ⚫0 ⚪0");
});

test("🟢の割合は⚪を分母に入れない", () => {
  assert.equal(greenRate({ green: 9, yellow: 0, red: 1, black: 0, white: 5 }), 90);
  assert.equal(greenRate({ green: 0, yellow: 0, red: 0, black: 0, white: 2 }), null);
  const d = dailyGreenRate({ "2026-12-11": { green: 2 }, "2026-12-10": { green: 1, black: 1 } });
  assert.deepEqual(d.map((x) => [x.day, x.rate]), [["2026-12-10", 50], ["2026-12-11", 100]]);
  assert.equal(d[0].counts.white, 0);
  assert.deepEqual(dailyGreenRate(undefined), []);
});

test("時刻と間隔の言い方", () => {
  assert.equal(ago("2026-12-11T11:30:00+09:00", NOW), "30分前");
  assert.equal(ago("2026-12-11T03:00:00+09:00", NOW), "9時間前");
  assert.equal(ago("2026-12-08T12:00:00+09:00", NOW), "3日前");
  assert.equal(ago(null, NOW), "—");
  assert.equal(intervalLabel(5), "5分ごと");
  assert.equal(intervalLabel(1440), "毎日");
  assert.equal(intervalLabel(10080), "週1回");
  assert.equal(intervalLabel(null), "");
});

test("meta が壊れていても落ちない", () => {
  assert.deepEqual(parseMeta("{oops"), {});
  assert.equal(parseMeta('{"collected_at":"x"}').collected_at, "x");
});
