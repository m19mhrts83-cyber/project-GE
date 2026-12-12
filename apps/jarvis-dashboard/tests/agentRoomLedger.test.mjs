import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { ledgerCountsByRoom, memberLedgerRows, roomOfMember, ledgerDate, prUrl } from "../lib/agentRoomLedger.ts";

const read = (name) => JSON.parse(readFileSync(new URL(`../data/${name}.json`, import.meta.url), "utf8"));
const ledger = read("agentRoomLedger");
const org = read("agentOrg");

test("室の台帳: 組織図の室が全部あり、数が行と合う", () => {
  assert.deepEqual(ledger.rooms.map((r) => r.id), org.rooms.map((r) => r.id));
  for (const r of ledger.rooms) {
    assert.equal(r.counts.rows, r.rows.length, r.id);
    assert.equal(r.counts.missing, r.missing.length, r.id);
  }
  assert.equal(ledger.counts.rows, ledger.rooms.reduce((s, r) => s + r.rows.length, 0));
});

test("室の台帳: 117 の 12/6 の設計 v3 反映が 100 室の行にある（PR #867）", () => {
  // 週次の同期で新しい行が上に積まれるので、先頭ではなく PR #867 の行を探す（2026-12-12）
  const r100 = ledger.rooms.find((r) => r.id === "100");
  const first = r100.rows.find((r) => r.pr === "867");
  assert.ok(first, "PR #867 の行");
  assert.equal(first.member, "117");
  assert.equal(first.kind, "review");
  assert.equal(first.date, "2026-12-06");
  assert.match(first.change, /チャッピーとの設計/);
  assert.equal(first.pr, "867");
  assert.equal(prUrl(ledger.repo_url, first.pr).endsWith("/pull/867"), true);
});

test("室の台帳: 止めている室（400）は点検の対象外、隊長がいない室は大佐が見る", () => {
  const r400 = ledger.rooms.find((r) => r.id === "400");
  assert.equal(r400.stopped, true);
  assert.equal(r400.counts.missing, 0);
  assert.match(r400.watcher, /対象外/);
  // 隊長がいない室を組織図から選ぶ（800 は 12/12 にポン隊長が着任）
  const noCaptain = ledger.rooms.filter((r) => !r.stopped && !r.watcher.startsWith("隊長"));
  assert.ok(noCaptain.length > 0);
  for (const r of noCaptain) assert.match(r.watcher, /大佐/);
  assert.match(ledger.rooms.find((r) => r.id === "800").watcher, /隊長/);
});

test("室の台帳: 社員ページから室へ・数の札・週の日付", () => {
  assert.equal(roomOfMember("117"), "100");
  assert.equal(roomOfMember("x"), "");
  assert.ok(memberLedgerRows(ledger, "117").every((r) => r.member === "117"));
  const c = ledgerCountsByRoom(ledger);
  assert.equal(c["100"].rows, ledger.rooms.find((r) => r.id === "100").counts.rows);
  assert.deepEqual(ledgerCountsByRoom(null), {});
  assert.equal(ledgerDate({ kind: "stage", date: "2026-12-06" }), "〜2026-12-06（週）");
  assert.equal(prUrl("", "1"), "");
});

import { chronicleMonths, chronicleStats, isRankUp } from "../lib/agentRoomLedger.ts";

test("年代記: 全行が古い順の月ごとに並び、台帳の行数と合う", () => {
  const months = chronicleMonths(ledger);
  assert.equal(months.reduce((s, m) => s + m.rows.length, 0), ledger.counts.rows);
  const keys = months.map((m) => m.month);
  assert.deepEqual(keys, [...keys].sort());
  const dates = months.flatMap((m) => m.rows.map((r) => r.date));
  assert.deepEqual(dates, [...dates].sort());
  assert.equal(months.reduce((s, m) => s + m.ups, 0), chronicleStats(ledger).ups);
});

test("年代記: 小さな数字は台帳の行から数えただけ", () => {
  const s = chronicleStats(ledger);
  const rows = ledger.rooms.flatMap((r) => r.rows);
  assert.equal(s.ups, rows.filter(isRankUp).length);
  assert.equal(s.reviews, ledger.counts.review);
  assert.equal(s.members, new Set(rows.map((r) => r.member)).size);
  assert.equal(s.first, "2026-10-18");
  assert.equal(chronicleStats({ rooms: [] }), null);
});
