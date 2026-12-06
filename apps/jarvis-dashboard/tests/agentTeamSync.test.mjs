/**
 * /agent-team の投影（agentTeam.json）が registry 同期の約束を守っているか。
 * - 状態は5段階に寄せる（「停止（…統合）」なども停止として数える）
 * - 隊長・スペシャリスト（Orca ボット）が載り、隊長は担当する室とつながる
 * - 最終更新日の古さ判定
 * Run: node --experimental-strip-types --test tests/agentTeamSync.test.mjs
 */
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";
import { daysSince, STALE_DAYS } from "../lib/agentTeamFreshness.ts";

const team = JSON.parse(readFileSync(new URL("../data/agentTeam.json", import.meta.url), "utf8"));
// 6段階（2026-12-06 製作中を新設）。正の表 config/agent_stages.json と同じ並び
const STATUSES = JSON.parse(readFileSync(new URL("../config/agent_stages.json", import.meta.url), "utf8")).stages.map((s) => s.key);

test("状態は6段階だけで、件数の合計が社員数と一致", () => {
  assert.deepEqual(STATUSES, ["候補", "設計中", "製作中", "運用確認", "運用", "停止"]);
  for (const a of team.agents) assert.ok(STATUSES.includes(a.status), `${a.id}: ${a.status}`);
  assert.deepEqual(Object.keys(team.counts).sort(), [...STATUSES].sort());
  const sum = Object.values(team.counts).reduce((x, y) => x + y, 0);
  assert.equal(sum, team.agents.length);
});

test("理由付きの停止は status_detail に残る", () => {
  const withDetail = team.agents.filter((a) => a.status_detail);
  for (const a of withDetail) assert.equal(a.status, "停止", a.id);
});

test("隊長・スペシャリストが載り、隊長は室の lead とつながる", () => {
  const bots = team.orca_bots?.bots || [];
  assert.ok(bots.some((b) => b.kind === "team_lead" && b.code === "000"));
  const rooms = new Map(team.departments.map((d) => [d.id, d]));
  for (const b of bots.filter((x) => x.kind === "captain" && !x.paused)) {
    const d = rooms.get(b.room);
    assert.ok(d, `室 ${b.room} が無い`);
    assert.equal(d.lead?.bot_name, b.name);
    assert.equal(d.lead?.kind, "orca_bot");
  }
  for (const id of team.orca_bots.rooms_without_lead || []) {
    assert.ok(!bots.some((b) => b.kind === "captain" && b.room === id), id);
  }
});

test("最終更新日の古さ（JST の暦日で数える）", () => {
  const now = new Date("2026-12-13T09:00:00+09:00");
  assert.equal(daysSince("2026-12-13T00:10:00+09:00", now), 0);
  assert.equal(daysSince("2026-12-05T23:59:00+09:00", now), 8);
  assert.ok(daysSince("2026-12-05T23:59:00+09:00", now) >= STALE_DAYS);
  assert.ok(daysSince("2026-12-06T10:00:00+09:00", now) < STALE_DAYS);
  assert.equal(daysSince("", now), null);
  assert.equal(daysSince("not-a-date", now), null);
});
