// ミッションの結論の一覧（アイテム865）。行は全部架空
import test from "node:test";
import assert from "node:assert/strict";
import { buildMissions, filterMissions, parseMissionIndex } from "../lib/missions.ts";

const NOW = Date.parse("2027-01-05T12:00:00+09:00");
const index = (over = {}) => ({
  v: 1,
  missions: [
    { no: "902", title: "題だけの件", thread: "1700000002.000002", items: [12], state: "open", restricted: true, open_note: "出さない文", docs: [{ label: "出さない資料" }], aliases: ["出さない別名"] },
    { no: "901", title: "付せんの色", thread: "1700000001.000001", items: [11], state: "concluded", docs: [{ label: "まとめ" }, { label: "資料", url: "https://example.test/a" }, { label: "変な先", url: "javascript:alert(1)" }] },
    { no: "903", title: "会議の時間", thread: "1700000003.000003", state: "open", open_note: "相談中" },
  ],
  issues: { "1700000001.000001:11:p1": { no: "901-1", label: "試行中", review_on: "2027-01-12", note: "補足", sort: 2 }, "1700000001.000001:11:p2": { sort: 1 } },
  ...over,
});
const row = (id, key, over = {}) => ({
  id, decided_at: "2027-01-01T00:00:00+00:00", action: "decide", employee: "001", target_id: key, subject: "ミッション901 結論：色", final_text: `文${id}`,
  payload: { scope: "standing", origin: "決めた人=松野さん／伝えた人=なし／元=判断1" }, ...over,
});
const K1 = "1700000001.000001:11:p1";
const K2 = "1700000001.000001:11:p2";
const build = (rows, now = NOW) => buildMissions(parseMissionIndex(index()), rows, now);
const only = (rows, now) => build(rows, now).missions.find((m) => m.no === "901").issues[0];

test("新しい版を今の決定にし、前の版をつなぐ。対応表の番号・補足・見直し日・並びを使う", () => {
  const { missions, unlinked } = build([
    row(1, K1), row(2, K1, { decided_at: "2027-01-02T00:00:00+00:00", payload: { scope: "once", origin: "決めた人=松野さん／伝えた人=寿限無／元=x" } }),
    row(3, K2), row(4, "1799999999.000000:1:p1"),
  ]);
  assert.equal(unlinked, 1);
  assert.deepEqual(missions.map((m) => m.no), ["901", "902", "903"]);
  const [b, a] = missions[0].issues;
  assert.deepEqual([b.key, a.key], [K2, K1]);
  assert.deepEqual([a.text, a.no, a.title, a.label, a.scope, a.relayedBy, a.reviewOn, a.note, a.decidedOn, a.prev], ["文2", "901-1", "色", "試行中", "once", "寿限無", "2027-01-12", "補足", "2027-01-02", { id: 1, text: "文1", decidedOn: "2027-01-01" }]);
  assert.deepEqual([b.relayedBy, b.prev, b.state], ["", null, "active"]);
  assert.equal(missions[0].threadUrl, "https://aiwsnetwork.slack.com/archives/C0D0XMH3E6M/p1700000001000001");
  assert.deepEqual(missions[0].docs.map((d) => d.url), ["", "https://example.test/a", ""]);
});

test("期限はその日の終わりまで。開始前・期限切れ・読めない期限・取り消しを有効と出さない", () => {
  const p = (x) => [row(1, K1, { payload: { scope: "once", ...x } })];
  const at = (s) => Date.parse(s);
  const until = p({ valid_until: "2027-01-10T23:59:59+09:00" });
  assert.deepEqual([only(until, at("2027-01-10T23:59:00+09:00")).state, only(until, at("2027-01-11T00:00:00+09:00")).state, only(until).validUntil], ["active", "expired", "2027-01-10"]);
  assert.deepEqual([only(p({ valid_until: "2027-01-10" }), at("2027-01-10T23:59:59+09:00")).state, only(p({ valid_until: "2027-01-10" })).validUntil], ["active", "2027-01-10"]);
  assert.deepEqual([only(p({ valid_from: "2027-01-06" })).state, only(p({ valid_from: "2027-01-05" })).state], ["not_started", "active"]);
  assert.equal(only(p({ valid_until: "来月まで" })).state, "unreadable");
  const revoke = row(2, K1, { action: "revoke", decided_at: "2027-01-03T00:00:00+00:00", final_text: "やめる", payload: { revokes: 1 } });
  assert.deepEqual([only([row(1, K1), revoke]).state, only([row(1, K1), revoke]).text], ["revoked", "文1"]);
});

test("題と状態だけの件は、結論・元スレッド・アイテム・資料・別名・補足を画面へ渡さない", () => {
  const { missions } = build([row(1, "1700000002.000002:12:p1", { final_text: "出さない決定" })]);
  const m = missions.find((x) => x.no === "902");
  assert.deepEqual(m, { no: "902", title: "題だけの件", state: "open", restricted: true, aliases: [], openNote: "", threadUrl: "", items: [], docs: [], issues: [] });
  assert.ok(!JSON.stringify(missions).includes("出さない"));
});

test("絞り込み: ふつうは有効な決定と協議中。範囲で絞ると合う決定だけ。期限切れは「すべて」だけに出る", () => {
  const { missions } = build([row(1, K1), row(2, K2, { payload: { scope: "once", valid_until: "2027-01-02" } })]);
  const view = (s, c) => filterMissions(missions, s, c).map((m) => [m.no, m.issues.map((i) => i.decisionId)]);
  assert.deepEqual(view("active", "all"), [["901", [1]], ["902", []], ["903", []]]);
  assert.deepEqual(view("active", "standing"), [["901", [1]]]);
  assert.deepEqual(view("active", "once"), []);
  assert.deepEqual(view("all", "once"), [["901", [2]]]);
  assert.deepEqual(view("open", "all"), [["902", []], ["903", []]]);
});

test("対応表の形が違う時は null（欠けた一覧を出さない）", () => {
  assert.ok(parseMissionIndex(JSON.stringify(index())));
  const bad = (f) => { const i = index(); f(i); return parseMissionIndex(i); };
  for (const v of [null, "", "{", [], { v: 1, missions: [] }, bad((i) => { i.v = 2; }), bad((i) => { i.missions[0].state = "done"; }), bad((i) => { i.missions[1].no = "902"; }), bad((i) => { delete i.missions[0].title; })]) assert.equal(parseMissionIndex(v), null);
});
