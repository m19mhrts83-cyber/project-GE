import { test } from "node:test";
import assert from "node:assert/strict";
import { cardNumbers, parseLineDays, signalTitle, sortViews, viewSignal } from "../lib/redStreaks.ts";

const base = {
  id: "abc",
  signal_key: "516 業者開拓フォロー｜S2地場紹介",
  agent_no: "516",
  role_name: "業者開拓フォロー係",
  room: "500",
  captain: "ペド隊長",
  first_red_on: "2026-12-04",
  last_red_on: "2026-12-18",
  run_days: 15,
  red_days: 12,
  red_posts: 16,
  is_open: true,
  closed_on: null,
  closed_why: null,
  over_line: true,
  runs_total: 1,
  latest_line: "送信が止まっています",
  latest_permalink: null,
  latest_channel: "consult",
  updated_at: null,
};

test("parseLineDays: 既定は6日・変な値も6日", () => {
  assert.equal(parseLineDays(null), 6);
  assert.equal(parseLineDays("{"), 6);
  assert.equal(parseLineDays('{"line_days":0}'), 6);
  assert.equal(parseLineDays('{"line_days":5}'), 5);
});

test("signalTitle: 役割の名前を添える・同じなら添えない", () => {
  assert.equal(signalTitle(base), "516 業者開拓フォロー｜S2地場紹介（業者開拓フォロー係）");
  assert.equal(signalTitle({ signal_key: "116 メール要対応", role_name: "メール要対応係", agent_no: "116" }), "116 メール要対応");
  assert.equal(signalTitle({ signal_key: "Nody 週1レビュー", role_name: null, agent_no: null }), "Nody 週1レビュー");
});

test("viewSignal: 既定はラス隊長・人が書いた段階は今の続きの後だけ効く", () => {
  const v = viewSignal(base, undefined, "2026-12-18", 3);
  assert.equal(v.stage, "rasu");
  assert.equal(v.days, 15);
  assert.equal(v.overLine, true);
  assert.equal(v.nextLook, "2026-12-18");
  const old = { signal_id: "abc", stage: "resolved", next_look_on: "2026-12-01", updated_by: "ラス隊長", note: null, updated_at: "2026-12-01T00:00:00Z" };
  assert.equal(viewSignal(base, old, "2026-12-18", 3).stage, "rasu");
  const now = { ...old, stage: "owner", next_look_on: "2026-12-22", updated_at: "2026-12-18T01:00:00Z" };
  const v2 = viewSignal(base, now, "2026-12-18", 3);
  assert.equal(v2.stage, "owner");
  assert.equal(v2.nextLook, "2026-12-22");
  assert.equal(v2.nextByHand, true);
});

test("viewSignal: 閉じた続きは解消・線の手前は線を越える日を次に見る日に", () => {
  assert.equal(viewSignal({ ...base, is_open: false, closed_on: "2026-12-17", closed_why: "green", run_days: 3 }, undefined, "2026-12-18", 3).stage, "resolved");
  const fresh = viewSignal({ ...base, first_red_on: "2026-12-18" }, undefined, "2026-12-18", 3);
  assert.equal(fresh.days, 1);
  assert.equal(fresh.overLine, false);
  assert.equal(fresh.nextLook, "2026-12-20");
});

test("sortViews: 開いている物が先・長い順", () => {
  const a = viewSignal({ ...base, id: "a", first_red_on: "2026-12-16" }, undefined, "2026-12-18", 3);
  const b = viewSignal(base, undefined, "2026-12-18", 3);
  const c = viewSignal({ ...base, id: "c", is_open: false, run_days: 20 }, undefined, "2026-12-18", 3);
  assert.deepEqual(sortViews([c, a, b]).map((v) => v.id), ["abc", "a", "c"]);
});

test("cardNumbers: 7日前と比べる", () => {
  const v = [viewSignal(base, undefined, "2026-12-18", 3)];
  const m = [
    { recorded_at: "2026-12-10", value: 5, payload: { over_line: 2 } },
    { recorded_at: "2026-12-11", value: 6, payload: { over_line: 4 } },
    { recorded_at: "2026-12-18", value: 1, payload: { over_line: 1 } },
  ];
  const c = cardNumbers(v, m, "2026-12-18");
  assert.equal(c.open, 1);
  assert.equal(c.over, 1);
  assert.equal(c.prevOver, 4);
  assert.equal(c.prevOpen, 6);
  assert.deepEqual(c.spark, [2, 4, 1]);
});

test("viewSignal: 線6日（12/19 4者協議）では6日目から線越え", () => {
  const five = viewSignal({ ...base, first_red_on: "2026-12-14" }, undefined, "2026-12-18", 6);
  assert.equal(five.days, 5);
  assert.equal(five.overLine, false);
  assert.equal(five.nextLook, "2026-12-19");
  assert.equal(viewSignal({ ...base, first_red_on: "2026-12-13" }, undefined, "2026-12-18", 6).overLine, true);
});

test("viewSignal: 最後の赤より後の日に隊長が「解消」と書いたら閉じる（311 送信前品質ゲート・アイテム589）", () => {
  const row = { ...base, first_red_on: "2026-12-11", last_red_on: "2026-12-19", run_days: 9 };
  const resolved = { signal_id: "abc", stage: "resolved", next_look_on: "2026-12-23", updated_by: "ラス隊長", note: null, updated_at: "2026-12-22T23:24:54Z" };
  const v = viewSignal(row, resolved, "2026-12-23", 6);
  assert.equal(v.is_open, false);
  assert.equal(v.stage, "resolved");
  assert.equal(v.closed_why, "hand");
  assert.equal(v.closed_on, "2026-12-23");
  assert.equal(v.overLine, false);
  assert.equal(v.nextLook, null);
  assert.equal(v.days, 9);
  assert.equal(cardNumbers([v], [], "2026-12-23").open, 0);
  // 最後の赤と同じ日に書いた「解消」は閉じない（その後に赤が来たかもしれない）
  const same = viewSignal(row, { ...resolved, updated_at: "2026-12-19T09:00:00Z" }, "2026-12-23", 6);
  assert.equal(same.is_open, true);
  assert.equal(same.stage, "resolved");
  // 解消の後に赤が来た（収集が last_red_on を進めた）→ 開き直す
  const again = viewSignal({ ...row, last_red_on: "2026-12-24" }, resolved, "2026-12-24", 6);
  assert.equal(again.is_open, true);
  // 「解消」以外の段階は閉じない
  assert.equal(viewSignal(row, { ...resolved, stage: "owner" }, "2026-12-23", 6).is_open, true);
});

test("viewSignal: #consult のボスへの相談は既定が松野さんの判断待ち・人が書いた段階と解消は効く（アイテム589）", () => {
  const consult = {
    ...base,
    id: "c1",
    signal_key: "リソース経営部長｜ボスへの相談",
    agent_no: null,
    role_name: null,
    room: null,
    captain: "Grok・ホーク",
    first_red_on: "2027-01-01",
    last_red_on: "2027-01-01",
    run_days: 1,
    red_days: 1,
    red_posts: 1,
    over_line: false,
    latest_line: "種別: 要ボス判断",
  };
  const v = viewSignal(consult, undefined, "2027-01-02", 6);
  assert.equal(v.stage, "owner");
  assert.equal(v.stageByHand, false);
  assert.equal(v.days, 2);
  assert.equal(v.nextLook, "2027-01-06");
  // 見出しに「相談」が入っていても、分けた信号（｜ボスへの相談）でなければ既定はラス隊長のまま
  assert.equal(viewSignal({ ...consult, signal_key: "リソース経営部長" }, undefined, "2027-01-02", 6).stage, "rasu");
  // 人が書いた段階はそのまま効く
  const hand = { signal_id: "c1", stage: "rasu", next_look_on: "2027-01-03", updated_by: "大佐", note: null, updated_at: "2027-01-02T00:00:00Z" };
  assert.equal(viewSignal(consult, hand, "2027-01-02", 6).stage, "rasu");
  // 最後の赤より後の日に「解消」と書けば閉じる
  const done = { ...hand, stage: "resolved", updated_at: "2027-01-02T00:00:00Z" };
  assert.equal(viewSignal(consult, done, "2027-01-02", 6).stage, "resolved");
  // 閉じた続きは解消
  assert.equal(viewSignal({ ...consult, is_open: false, closed_on: "2027-01-09", closed_why: "quiet" }, undefined, "2027-01-10", 6).stage, "resolved");
});
