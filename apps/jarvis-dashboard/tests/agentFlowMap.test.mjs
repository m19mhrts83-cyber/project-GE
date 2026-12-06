import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync, readdirSync } from "node:fs";
import { aiPageData, aiPageMarkdown, buildFlowMap, pageStats, stripMarks } from "../lib/agentFlowMap.ts";

const dir = new URL("../data/agentFlows/", import.meta.url);
const load = (id) => JSON.parse(readFileSync(new URL(`${id}.json`, dir), "utf8"));
const steps = (lanes) => lanes.flatMap((l) => l.steps);

test("縦の工程図: 番号の順に並び、すぐ下へ進むだけの線は札にしない", () => {
  const p = load("311");
  const all = steps(buildFlowMap(p.flow, p.node_channels));
  assert.deepEqual(all.map((s) => s.node.number), [...all.map((s) => s.node.number)].sort((a, b) => a - b));
  const s4 = all.find((s) => s.node.number === 4);
  assert.equal(s4.nexts.length, 0);
  assert.equal(all.find((s) => s.node.number === 5).linkedFromPrev, true);
});

test("縦の工程図: 分かれ道は条件つきの札で全部出し、報告先は工程に付く", () => {
  const p = load("311");
  const all = steps(buildFlowMap(p.flow, p.node_channels));
  const s8 = all.find((s) => s.node.number === 8);
  assert.deepEqual(s8.nexts.map((j) => [j.toNumber, j.condition]), [[9, "OK"], [11, "NG／要確認"]]);
  assert.deepEqual(all.find((s) => s.node.number === 11).channels, ["consult"]);
  assert.ok(all.find((s) => s.node.number === 12).isStart);
  assert.ok(all.find((s) => s.node.number === 10).isEnd);
});

test("縦の工程図: まとまりが飛び飛びなら区切らず1本、一続きならまとまりで区切る", () => {
  const a = load("311");
  assert.equal(buildFlowMap(a.flow, a.node_channels).length, 1);
  const b = load("613");
  const lanes = buildFlowMap(b.flow, b.node_channels);
  assert.equal(lanes.length, b.flow.lanes.length);
  assert.equal(steps(lanes).length, b.flow.nodes.length);
});

test("縦の工程図: 戻り（retry・next_run）はふつうの流れと分け、人の工程は判断点", () => {
  const p = load("613");
  const all = steps(buildFlowMap(p.flow, p.node_channels));
  const returns = all.flatMap((s) => s.returns);
  assert.equal(returns.length, p.flow.counts.by_kind.retry + p.flow.counts.by_kind.next_run);
  assert.ok(returns.every((j) => j.kind === "retry" || j.kind === "next_run"));
  assert.equal(all.filter((s) => s.isDecision).length, p.flow.nodes.filter((n) => n.actor === "人").length);
});

test("全社員の写しで工程図が作れる（工程の数が合う）", () => {
  for (const f of readdirSync(dir).filter((x) => /^\d.*\.json$/.test(x))) {
    const p = JSON.parse(readFileSync(new URL(f, dir), "utf8"));
    assert.equal(steps(buildFlowMap(p.flow, p.node_channels || {})).length, p.flow.nodes.length, f);
    const st = pageStats(p.flow);
    assert.equal(st.impl.reduce((n, x) => n + x.n, 0), st.nodes, f);
  }
});

test("AI に渡すデータ: 欄の名前は flow.json のまま・未記入は消さない・表は工程ごとに1行", () => {
  const p = load("311");
  const agent = { id: "311", name: "送信前品質係", status: "運用確認", path: "x/311" };
  const routes = [{ what: "通過", tool: "Slack", channel: "#report", note: "" }];
  const d = aiPageData(agent, p, routes);
  assert.equal(d.nodes.length, p.flow.nodes.length);
  assert.equal(d.edges.length, p.flow.edges.length);
  const n9 = d.nodes.find((n) => n.id === "n09");
  assert.equal(n9.input, "未記入");
  assert.deepEqual(n9.report_channels, ["report"]);
  assert.equal(n9.source_id, p.flow.nodes.find((n) => n.id === "n09").source_id);
  const md = aiPageMarkdown(agent, p, routes);
  assert.equal(md.split("\n").filter((l) => /^\| \d+ \| n\d+ /.test(l)).length, p.flow.nodes.length);
});

test("人向けの文は記法の印だけ落とす", () => {
  assert.equal(stripMarks("開いたとき `/zaim` が **整って** いる"), "開いたとき /zaim が 整って いる");
});

test("人向けの条件: 言い換えがあればそれ・技術の名前が入る条件は上の層に出さない", async () => {
  const { plainCondition } = await import("../lib/agentFlowMap.ts");
  assert.equal(plainCondition({ condition: "run を集約", plain_condition: "1回ぶんをまとめる" }), "1回ぶんをまとめる");
  assert.equal(plainCondition({ condition: "【次回基準】取消（rule_revert）を反映" }), "");
  assert.equal(plainCondition({ condition: "--force 付きで再実行" }), "");
  assert.equal(plainCondition({ condition: "NG の時は Slack #consult へ" }), "NG の時は Slack #consult へ");
  assert.equal(plainCondition({ condition: "" }), "");
});

test("要点だけ: 始まり・人が決める所・知らせる所・終わりを残し、間は1行にまとめる", async () => {
  const { buildFlowMap, summarize, isKeyStep } = await import("../lib/agentFlowMap.ts");
  const node = (i, actor = "プログラム") => ({ id: `n${i}`, number: i, lane: "main", title: `工程${i}`, actor });
  const flow = {
    lanes: [{ id: "main", title: "本線", count: 6 }],
    nodes: [node(1), node(2), node(3), node(4, "人"), node(5), node(6)],
    edges: [1, 2, 3, 4, 5].map((i) => ({ from: `n${i}`, to: `n${i + 1}`, condition: "", kind: "normal", status: "" })),
  };
  const lanes = buildFlowMap(flow, { n5: ["report"] });
  const rows = summarize(lanes);
  assert.deepEqual(
    rows.map((r) => (r.kind === "step" ? r.step.node.number : `gap${r.steps.length}`)),
    [1, "gap2", 4, 5, 6]
  );
  assert.equal(lanes[0].steps.filter(isKeyStep).length, 4);
});
