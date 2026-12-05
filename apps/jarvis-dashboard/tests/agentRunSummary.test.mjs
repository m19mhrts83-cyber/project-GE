import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { reportRoutes, scheduleRows } from "../lib/agentRunSummary.ts";

const team = JSON.parse(readFileSync(new URL("../data/agentTeam.json", import.meta.url), "utf8"));
const byId = (id) => team.agents.find((a) => a.id === id);

test("報告先はツールとチャンネルに分かれ、凡例・Webhook の行は出ない", () => {
  const r = reportRoutes(byId("311"));
  assert.deepEqual(
    r.map((x) => [x.tool, x.channel]),
    [
      ["Slack", "#report"],
      ["Slack", "#consult"],
    ]
  );
  assert.ok(r.every((x) => !/env|SLACK_WEBHOOK/.test(JSON.stringify(x))));
});

test("Slack 以外の出口（画面）はツールと置き場所に分ける・括弧は補足へ", () => {
  const r = reportRoutes(byId("613"));
  const ops = r.find((x) => x.channel === "#ops");
  assert.equal(ops.tool, "Slack");
  assert.match(ops.note, /失敗/);
  const screen = r.find((x) => x.channel === "/zaim");
  assert.ok(screen, JSON.stringify(r));
  assert.equal(screen.tool, "ダッシュボード");
});

test("経路の表が無ければ registry の report を Slack として出す", () => {
  const r = reportRoutes({ report: "report", ops: undefined });
  assert.deepEqual(r.map((x) => [x.tool, x.channel]), [["Slack", "#report"]]);
});

test("スケジュールはオンのきっかけだけ・時刻の詳細つき", () => {
  const rows = scheduleRows(byId("317"), team.ops_meta.trigger_kinds);
  assert.deepEqual(rows.map((x) => x.id), ["human", "schedule", "event"]);
  assert.match(rows.find((x) => x.id === "schedule").detail, /300秒/);
});
