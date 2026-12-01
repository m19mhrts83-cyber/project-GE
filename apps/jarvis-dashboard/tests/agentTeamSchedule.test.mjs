import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";
import { buildTimeline, daysLabel, dayOfWeekJst, runsOn } from "../lib/agentTeamSchedule.ts";

const load = (name) => JSON.parse(readFileSync(new URL(`../data/${name}`, import.meta.url), "utf8"));
const schedule = load("agentTeamSchedule.json");
const team = load("agentTeam.json");
const faces = load("slackCaptainFaces.json");

test("実データの参照がすべて引ける", () => {
  const t = buildTimeline(schedule, team, faces);
  assert.deepEqual(t.problems, []);
  assert.ok(t.events.every((e) => e.min >= t.startMin && e.min <= t.endMin), "線路の範囲外の時刻がある");
  for (const key of ["000", "100", "300", "500", "600", "grok"]) {
    assert.ok(t.blocks.find((b) => b.key === key)?.icon, `${key} の顔が無い`);
  }
  assert.equal(t.blocks.find((b) => b.key === "banto")?.mark, "番");
  assert.equal(t.blocks.find((b) => b.key === "001")?.mark, "J");
});

const base = {
  ...schedule,
  blocks: [{ key: "100", tone: "orca", lead: "100", dept: "100", how: "x" }],
  events: [],
  always: [],
  monthly: [],
};
const roster = {
  departments: [{ id: "100", name: "テスト室", lead: { name: "テスト隊長" } }],
  agents: [
    { id: "111", name: "甲係", status: "運用確認" },
    { id: "112", name: "乙係", status: "停止（移管）" },
  ],
};

test("社員の名前と状態は名簿から。停止の社員は出さない", () => {
  const t = buildTimeline(
    {
      ...base,
      events: [
        { time: "09:00", block: "100", agent: "111", status: "cand", what: "a" },
        { time: "10:00", block: "100", agent: "112", what: "b" },
        { time: "08:00", block: "100", lead: "100", status: "run", what: "c" },
      ],
    },
    roster,
    { captains: {} },
  );
  assert.deepEqual(
    t.events.map((e) => [e.time, e.who, e.status]),
    [
      ["08:00", "テスト隊長", "run"],
      ["09:00", "111 甲係", "run"],
    ],
  );
  assert.deepEqual(t.problems, []);
  assert.equal(t.blocks[0].role, "100 テスト室");
});

test("名簿に無い社員は出さずに記録する", () => {
  const t = buildTimeline({ ...base, events: [{ time: "09:00", block: "100", agent: "999", what: "a" }] }, roster, faces);
  assert.equal(t.events.length, 0);
  assert.equal(t.problems.length, 1);
});

test("曜日の絞り込みと表の並び", () => {
  const t = buildTimeline(
    {
      ...base,
      events: [
        { time: "07:00", block: "100", agent: "111", what: "毎日" },
        { time: "10:00", block: "100", agent: "111", days: [6], month_week: 1, what: "月1" },
        { time: "09:00", block: "100", agent: "111", days: [1, 4], what: "月木" },
        { time: "08:00", block: "100", agent: "111", days: "weekdays", what: "平日" },
      ],
    },
    roster,
    faces,
  );
  assert.deepEqual(t.events.filter((e) => runsOn(e, 0)).map((e) => e.what), ["毎日"]);
  assert.deepEqual(t.events.filter((e) => runsOn(e, 4)).map((e) => e.what), ["毎日", "平日", "月木"]);
  assert.deepEqual(t.regular.map((r) => r.when), ["平日 08:00", "月・木 09:00", "第1土曜 10:00"]);
  assert.equal(daysLabel(null), "毎日");
});

test("曜日は日本時間で数える", () => {
  // UTC の月曜 20:00 は日本の火曜 05:00
  assert.equal(dayOfWeekJst(new Date("2026-11-30T20:00:00Z")), 2);
});
