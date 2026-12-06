import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { actorLead, buildStory, captionText, sceneIndexOfNode, storySeconds } from "../lib/agentFlowStory.ts";

const dir = new URL("../data/agentFlows/", import.meta.url);
const load = (id) => JSON.parse(readFileSync(new URL(`${id}.json`, dir), "utf8"));
const story = (id, extra = {}) => {
  const p = load(id);
  return { p, scenes: buildStory({ flow: p.flow, nodeChannels: p.node_channels, ownerLabel: "松野さん", ...extra }) };
};

test("再生: きっかけ → 工程（番号の順）→ 最後に知らせる先 の並びになる", () => {
  const { p, scenes } = story("311", { startLines: p311When(), endLines: ["OK なら件数だけを Slack #report へ"] });
  assert.equal(scenes[0].kind, "trigger");
  assert.equal(scenes[0].title, p311When()[0]);
  assert.equal(scenes.at(-1).kind, "end");
  const steps = scenes.filter((s) => s.kind === "step");
  assert.equal(steps.length, p.flow.nodes.length);
  assert.deepEqual(steps.map((s) => s.number), [...steps.map((s) => s.number)].sort((a, b) => a - b));
});
function p311When() {
  return load("311").flow.plain.when;
}

test("再生: 主体ごとに言い方が決まり、未確認は「未確認」と出す", () => {
  assert.match(actorLead({ actor: "未確認", runtime_ai: null }, "松野さん"), /^未確認/);
  assert.match(actorLead({ actor: "プログラム", runtime_ai: false }, "松野さん"), /AI は呼ばない/);
  assert.match(actorLead({ actor: "プログラム", runtime_ai: null }, "松野さん"), /未確認/);
  assert.match(actorLead({ actor: "人", runtime_ai: false }, "松野さん"), /松野さんが決める/);
  assert.equal(actorLead({ actor: "AI", runtime_ai: true }, "松野さん"), "ここは AI がやる");
  const { p, scenes } = story("311");
  for (const n of p.flow.nodes.filter((x) => x.actor === "未確認")) {
    const s = scenes[sceneIndexOfNode(scenes, n.id)];
    assert.match(s.lead, /未確認/);
  }
});

test("再生: 字幕に「未記入」と技術の名前（スクリプト名・ID）を出さない", () => {
  assert.equal(captionText("未記入"), "");
  assert.equal(captionText("jarvis_send_gate_311.py を起動する"), "");
  assert.equal(captionText("【v2将来設計案・未実装】月水金はホーク。火木はほか"), "月水金はホーク");
  assert.equal(captionText("下書き本文（読み取りのみ）"), "下書き本文（読み取りのみ）");
  for (const id of ["311", "117", "613"]) {
    const { scenes } = story(id);
    for (const s of scenes) {
      for (const l of s.lines) {
        assert.notEqual(l.text, "未記入");
        assert.doesNotMatch(l.text, /\.py|\.json|_[a-z]+_/);
      }
    }
  }
});

test("再生: 知らせる先は工程のチャンネルから、分かれ道は条件つきで出す", () => {
  const { p, scenes } = story("311");
  const n11 = p.flow.nodes.find((n) => n.number === 11);
  const s11 = scenes[sceneIndexOfNode(scenes, n11.id)];
  assert.deepEqual(s11.channels, ["consult"]);
  assert.ok(s11.lines.some((l) => l.tone === "report" && l.text.includes("#consult")));
  const n8 = p.flow.nodes.find((n) => n.number === 8);
  const s8 = scenes[sceneIndexOfNode(scenes, n8.id)];
  assert.equal(s8.lines.find((l) => l.tone === "next").text, "OK → 9／NG／要確認 → 11");
});

const node = (number, extra = {}) => ({
  id: `n${String(number).padStart(2, "0")}`, source_id: "", number, lane: "a", title: `工程${number}`, actor: "プログラム", executor: "", runtime_ai: false,
  implementation: "未実装", implementation_raw: "", confirmed: "", run_state: "", trigger: "未記入", input: "未記入", process: "未記入", output: "未記入",
  screen: "未記入", report: "未記入", success: "未記入", partial: "未記入", failure: "未記入", decision: "未記入", evidence: "", artifacts: [], uses: [], ...extra,
});

test("再生: 説明欄の「■…」から、出す物・知らせる先を拾う（行は4つまで）", () => {
  const flow = { nodes: [node(1, { process: "【案】担当を決める。\n■入力: 予定\n■保存先: 担当表\n■成功・失敗条件: 決定／保留\n■報告先: 異常の時だけ\n■成果物: 週の担当表" })], edges: [] };
  const s = buildStory({ flow })[1];
  assert.deepEqual(s.lines.map((l) => [l.label, l.text]), [["やる事", "担当を決める"], ["出す物", "週の担当表"], ["知らせる", "異常の時だけ"], ["成功／失敗", "決定／保留"]]);
});

test("再生: 矢印は種類のまま描く（分かれ道・戻り・次回へ・知らない種類も落とさない）", () => {
  const flow = {
    nodes: [node(1), node(2), node(3), node(4)],
    edges: [
      { from: "n01", to: "n02", kind: "normal", condition: "", status: "" },
      { from: "n02", to: "n03", kind: "branch", condition: "合格", status: "" },
      { from: "n02", to: "n04", kind: "async", condition: "待たずに並行", status: "" },
      { from: "n03", to: "n02", kind: "retry", condition: "不備の時", status: "", max_retry: 1 },
      { from: "n04", to: "n01", kind: "next_run", condition: "採用した時だけ", status: "" },
    ],
  };
  const scenes = buildStory({ flow });
  assert.deepEqual(scenes.map((s) => s.kind), ["trigger", "step", "step", "step", "return", "step", "return"]);
  assert.equal(scenes[2].lines.find((l) => l.tone === "next").text, "合格 → 3／待たずに並行 → 4");
  assert.equal(scenes[1].lines.length, 0, "すぐ下へ進むだけなら「次」は言わない");
  assert.deepEqual([scenes[4].returnKind, scenes[4].toNumber, scenes[6].returnKind, scenes[6].toNumber], ["retry", 2, "next_run", 1]);
  assert.ok(scenes[4].lines.some((l) => l.text === "最大 1 回まで"));
});

test("再生: 戻りは元の工程のすぐ後に、条件・回数つきの場面で出る", () => {
  const { p, scenes } = story("118");
  const rets = scenes.filter((s) => s.kind === "return");
  const edges = p.flow.edges.filter((e) => e.kind === "retry" || e.kind === "next_run");
  assert.equal(rets.length, edges.length);
  const r = rets.find((s) => s.returnKind === "retry");
  const i = scenes.indexOf(r);
  assert.equal(scenes[i - 1].nodeId, r.nodeId);
  assert.match(r.title, /に戻る$/);
  assert.ok(r.lines.some((l) => l.label === "回数" && l.text.includes("2")));
  assert.ok(r.toNumber < r.number);
  assert.match(rets.find((s) => s.returnKind === "next_run").title, /^次回から/);
});

test("再生: 場面の長さは字の量で決まり、範囲に収まる", () => {
  const { scenes } = story("613");
  for (const s of scenes) assert.ok(s.ms >= 2600 && s.ms <= 7000);
  assert.ok(storySeconds(scenes) > 30);
});
