import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { buildOrgView, scatterOf } from "../lib/agentOrg.ts";

const read = (name) => JSON.parse(readFileSync(new URL(`../data/${name}.json`, import.meta.url), "utf8"));
const org = read("agentOrg");
const team = read("agentTeam");

test("組織図: 骨組みの全員に段階が付き、数が合う（層を落とさない）", () => {
  const v = buildOrgView(org, team.agents, team.departments, team.orca_bots?.bots || []);
  const members = v.rooms.flatMap((r) => r.members);
  assert.equal(members.length, org.counts.members);
  assert.equal(Object.values(v.stageCounts).reduce((a, b) => a + b, 0), members.length);
  assert.ok(v.lead && v.lead.name, "大佐がいる");
  assert.ok(v.advisors.length >= 3, "相談役（番頭・ホーク・ジュゲム）");
  assert.ok(v.specialists.length >= 1, "スペシャリスト");
  assert.ok(v.rooms.some((r) => r.captain), "隊長のいる室");
  assert.ok(v.rooms.some((r) => !r.captain), "隊長これからの室も落とさない");
});

test("組織図: 段階は registry の状態から。骨組みにだけ居る社員は「登録がまだ」", () => {
  const sk = {
    ...org,
    rooms: [{ id: "100", name: "室", has_folder: true, captain: { code: "100", name: "隊長" }, members: [
      { id: "111", name: "A", registered: true },
      { id: "112", name: "B", registered: true },
      { id: "113", name: "D", registered: true },
      { id: "119", name: "C", registered: false },
    ] }],
    changes: [{ date: "2026-12-12", line: "組織図の増減: 社員 +1（119 C）" }],
  };
  const v = buildOrgView(sk, [{ id: "111", status: "運用確認" }, { id: "112", status: "停止" }, { id: "113", status: "製作中" }], [{ id: "100", status: "停止", moved_to: "000" }], [{ code: "100", paused: true }], { "111": 12 });
  assert.deepEqual(v.rooms[0].members.map((m) => m.stage), ["trial", "stop", "make", "unk"]);
  // 段階名を主に（6段階・2026-12-06）
  assert.equal(v.rooms[0].members[0].word, "運用確認");
  assert.equal(v.rooms[0].members[2].word, "製作中");
  assert.equal(v.stageCounts.make, 1);
  assert.equal(v.rooms[0].members[0].flowNodes, 12);
  assert.equal(v.rooms[0].stopped, true);
  assert.equal(v.rooms[0].movedTo, "000");
  assert.equal(v.rooms[0].captain.paused, true);
  assert.equal(v.lastChange.line, "組織図の増減: 社員 +1（119 C）");
});

test("組織図: 散らばる位置は番号から決まり、毎回同じ", () => {
  assert.deepEqual(scatterOf(2, 3), scatterOf(2, 3));
  const s = scatterOf(1, 4);
  assert.ok(Math.abs(s.dx) <= 110 && s.dy >= 36 && Math.abs(s.rot) <= 12);
});
