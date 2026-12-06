import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { STAGES, STAGE_PATH, IMPL_KEYS, baseStage, implKind, implProgressLine, stageOf } from "../lib/agentStages.ts";

const read = (p) => JSON.parse(readFileSync(new URL(p, import.meta.url), "utf8"));

test("正の表: 段階は6つ、印は被らず、進む順に製作中が入る", () => {
  assert.deepEqual(STAGES.map((s) => s.key), ["候補", "設計中", "製作中", "運用確認", "運用", "停止"]);
  assert.equal(new Set(STAGES.map((s) => s.icon)).size, 6);
  assert.deepEqual(STAGE_PATH.map((s) => s.key), ["候補", "設計中", "製作中", "運用確認", "運用"]);
  assert.equal(stageOf("製作中").marker, "00_🟠製作中.md");
  assert.equal(stageOf("製作中").next, "全工程が試運転できる");
});

test("理由つきの停止・廃止は停止に寄せる", () => {
  assert.equal(baseStage("停止（318へ統合 2026-12-05）"), "停止");
  assert.equal(baseStage("廃止（611へ統合）"), "停止");
  assert.equal(baseStage(""), "候補");
  assert.equal(baseStage("なにか"), null);
});

test("工程ごとの実装は6つ。古い書き方も寄せて読む", () => {
  assert.deepEqual(IMPL_KEYS, ["未着手", "器だけ", "試運転", "稼働", "手動", "未確認"]);
  assert.equal(implKind("実装済"), "稼働");
  assert.equal(implKind("実装済（PR-P1・本番未確認）"), "試運転");
  assert.equal(implKind("未実装(提案)"), "未着手");
  assert.equal(implKind("一部"), "器だけ");
  assert.equal(implKind("手動＋記録CLI実装済"), "手動");
  assert.equal(implKind("ほげ"), "未確認");
  assert.equal(implProgressLine({ 試運転: 5, 未着手: 8 }, 13), "13工程中 試運転5・未着手8");
});

test("写し（agentFlows）の implementation は6つのどれか", () => {
  const index = read("../data/agentTeam.json").agents.map((a) => a.id);
  let n = 0;
  for (const id of index) {
    let payload;
    try {
      payload = read(`../data/agentFlows/${id}.json`);
    } catch {
      continue;
    }
    for (const node of payload.flow.nodes) {
      assert.ok(IMPL_KEYS.includes(node.implementation), `${id} ${node.id}: ${node.implementation}`);
      n += 1;
    }
  }
  assert.ok(n > 100, `工程が読めた数 ${n}`);
});
