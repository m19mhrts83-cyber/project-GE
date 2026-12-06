import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { assembleIketomoPrompt, fillSlots, parseIketomoTemplate } from "../lib/iketomoPrompt.ts";

// 原文は公開リポに置かないので、ここは架空の型で組み立てだけを確かめる
const DUMMY = {
  head: "# 見本の見出し",
  flow_header: "## 業務\n\n# {{flow_title}}\n\n{{purpose}}",
  trigger: "## 始まり：{{trigger_title}}\n・種類：{{trigger_kind}}",
  node: "## {{number}}. {{actor_label}}：{{title}}\n{{lines}}",
  report: "## 終わり：{{report_title}}\n・先：{{report_to}}",
  separator: "\n\n---\n\n",
  actor_labels: { 人: "ひと", AI: "えーあい" },
  tail: "## 見本の末尾",
};

test("型の欄が欠けていたら使わない（自作の文に戻る）", () => {
  assert.equal(parseIketomoTemplate(null), null);
  assert.equal(parseIketomoTemplate({ ...DUMMY, tail: "" }), null);
  assert.equal(parseIketomoTemplate({ ...DUMMY, actor_labels: undefined }), null);
  assert.ok(parseIketomoTemplate(DUMMY));
});

test("差し込み口は値で置き換え、無い口はそのまま残す", () => {
  assert.equal(fillSlots("{{a}}-{{ b }}-{{c}}", { a: "1", b: "2" }), "1-2-{{c}}");
});

test("型の文はそのまま、社員の値を差し込み、最後に「この家の追加」", () => {
  const p = JSON.parse(readFileSync(new URL("../data/agentFlows/311.json", import.meta.url), "utf8"));
  const parts = p.prompts.iketomo;
  const out = assembleIketomoPrompt(DUMMY, parts);
  assert.ok(out.startsWith("# 見本の見出し\n\n---\n\n## 業務"));
  assert.ok(out.includes(`# ${parts.vars.flow_title}`));
  const n1 = parts.nodes[0];
  assert.ok(out.includes(`## ${n1.number}. ${DUMMY.actor_labels[n1.actor] || n1.actor}：${n1.title}\n${n1.lines[0]}`));
  assert.ok(out.indexOf("## 見本の末尾") < out.indexOf("## この家の追加"));
  assert.ok(out.endsWith("\n"));
});
