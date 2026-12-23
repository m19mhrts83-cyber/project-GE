import test from "node:test";
import assert from "node:assert/strict";
import { KEYS_PER_PAGE, KEY_MARK, STALL_DAYS, filterKeys, keyBoardFresh, keyCounts, keyGuide, keyMark, keyViews, moveKey, orcaUrl, pageCount, pageKeys, parseKeyBoard } from "../lib/kpiKeyBoard.ts";

const DAY = 86_400_000;
const NOW = Date.parse("2026-12-24T10:00:00+09:00");
const BOT = "00000000-0000-4000-8000-000000000001";
const it = (n, s, daysAgo = 0, more = {}) => ({ n, t: `見本の依頼 ${n}`, s, c: "000", b: BOT, at: NOW - daysAgo * DAY, z: false, ...more });
const payload = (items) => ({ generated_at_ms: NOW - 60_000, items });

test("止まっている＝待ちでも松野さんの番でもなく、最後の動きから3日を越えた物", () => {
  assert.equal(STALL_DAYS, 3);
  assert.equal(keyMark(it(1, "working", 3.1), NOW), "stalled");
  assert.equal(keyMark(it(1, "planned", 10), NOW), "stalled");
  assert.equal(keyMark(it(1, "working", 2.9), NOW), "working");
  assert.equal(keyMark(it(1, "planned", 1), NOW), "planned");
  // 待ちは起こす仕組みが付いている。松野さんの番は松野さんの番。どちらも何日たっても「止まっている」にしない
  assert.equal(keyMark(it(1, "waiting", 30), NOW), "waiting");
  assert.equal(keyMark(it(1, "needs_you", 30), NOW), "owner");
  assert.equal(keyMark(it(1, "needs_you", 0, { z: true }), NOW), "snoozed");
  // 動きの時刻が無い物を、止まっていると決めつけない
  assert.equal(keyMark({ s: "working", at: 0, z: false }, NOW), "working");
});

test("状態は色と短い文字の両方（要対応・注意・良好・未定）", () => {
  assert.deepEqual([KEY_MARK.owner.word, KEY_MARK.stalled.word, KEY_MARK.working.word, KEY_MARK.planned.word], ["要対応", "注意", "良好", "未定"]);
  assert.deepEqual([KEY_MARK.owner.tone, KEY_MARK.stalled.tone, KEY_MARK.working.tone, KEY_MARK.planned.tone], ["red", "yellow", "green", "gray"]);
  const v = keyViews(payload([it(5, "working", 6)]), NOW)[0];
  assert.equal(v.word, "注意");
  assert.equal(v.label, "止まっている 6日");
  assert.equal(keyViews(payload([it(6, "working", 0)]), NOW)[0].label, "工兵が動いている");
  assert.equal(keyViews(payload([it(7, "needs_you", 0)]), NOW)[0].label, "松野さんの番");
});

test("1依頼＝1キー: 同じ番号は1つにまとめ、印はそのキーの属性で持つ", () => {
  const v = keyViews(payload([it(9, "working", 5), it(9, "working", 5), it(10, "needs_you")]), NOW);
  assert.deepEqual(v.map((k) => k.n), [10, 9]);
  assert.equal(v[1].mark, "stalled");
});

test("2ページ目の33件目だけが止まっていても、全ページ共通の数と絞り込みで拾える", () => {
  // 松野さんの番が32件（1ページ目が埋まる）＋止まっている1件（33件目＝2ページ目）＋動いている7件
  const items = [...Array.from({ length: 32 }, (_, i) => it(100 + i, "needs_you", 0)), it(500, "planned", 9), ...Array.from({ length: 7 }, (_, i) => it(600 + i, "working", 0))];
  const all = keyViews(payload(items), NOW);
  assert.equal(all.length, 40);
  assert.equal(pageCount(all.length), 2);
  assert.equal(all.indexOf(all.find((k) => k.n === 500)), 32);
  assert.ok(!pageKeys(all, 0).some((k) => k.mark === "stalled"));
  assert.deepEqual(pageKeys(all, 1)[0].n, 500);
  // 数はどのページにいても同じ（全体から数える）
  assert.deepEqual(keyCounts(all), { all: 40, owner: 32, stalled: 1, working: 7 });
  // 絞ると1ページ目の先頭に出る
  const only = filterKeys(all, "stalled");
  assert.deepEqual(pageKeys(only, 0).map((k) => k.n), [500]);
  assert.equal(pageCount(only.length), 1);
});

test("並び: 松野さんの番 → 止まっている（古い順）→ ほか", () => {
  const v = keyViews(payload([it(1, "waiting", 1), it(2, "working", 4), it(3, "needs_you", 0), it(4, "planned", 8), it(5, "working", 0)]), NOW);
  assert.deepEqual(v.map((k) => k.n), [3, 4, 2, 5, 1]);
});

test("開く先は決まった形だけ。写しの中の文字をそのままリンクにしない", () => {
  assert.equal(orcaUrl(BOT, 592), `orca://bot/${BOT}?botItem=592`);
  assert.equal(orcaUrl("javascript:alert(1)", 592), null);
  assert.equal(orcaUrl(null, 592), null);
  assert.equal(orcaUrl(BOT, 0), null);
  assert.equal(keyViews(payload([it(1, "working", 0, { b: "x" })]), NOW)[0].url, null);
});

test("写しの形が違う時は未取得（null）。おかしい行は捨てる", () => {
  assert.equal(parseKeyBoard(null), null);
  assert.equal(parseKeyBoard("{こわれた"), null);
  assert.equal(parseKeyBoard({ items: [] }), null);
  const p = parseKeyBoard(JSON.stringify({ generated_at_ms: NOW, items: [it(1, "working"), { n: "x", s: "working" }, it(2, "closed"), null, it(3, "planned", 0, { c: "<b>" })] }));
  assert.deepEqual(p.items.map((k) => k.n), [1, 3]);
  assert.equal(p.items[1].c, null);
});

test("盤の中の矢印: 左右は並びの順（端で前後のページへ）・上下は同じページの中だけ", () => {
  assert.equal(moveKey(-1, 40, "right"), 0);
  assert.equal(moveKey(0, 40, "left"), 0);
  assert.equal(moveKey(31, 40, "right"), 32); // 1ページ目の最後 → 2ページ目の先頭
  assert.equal(moveKey(32, 40, "left"), 31);
  assert.equal(moveKey(39, 40, "right"), 39);
  assert.equal(moveKey(0, 40, "down"), 8);
  assert.equal(moveKey(8, 40, "up"), 0);
  assert.equal(moveKey(0, 40, "up"), 0);
  assert.equal(moveKey(24, 40, "down"), 24); // 下の端で止まる（次のページへ飛ばない）
  assert.equal(moveKey(33, 40, "down"), 33); // 2ページ目は1段しか無い
  assert.equal(moveKey(2, 40, "down", 4), 6); // 幅が狭くて4列の時
  assert.equal(moveKey(0, 0, "down"), -1);
  assert.equal(KEYS_PER_PAGE, 32);
});

test("写しが30分より古ければ「古い」", () => {
  assert.equal(keyBoardFresh(NOW - 10 * 60_000, NOW).stale, false);
  assert.equal(keyBoardFresh(NOW - 31 * 60_000, NOW).stale, true);
  assert.match(keyBoardFresh(NOW, NOW).text, /12\/24 10:00 時点/);
});

test("案内帯は今使える操作だけ。キーに書き込みの操作は無い", () => {
  const base = { keys: 40, selected: false, canOpen: false, pages: 2, other: null, filtered: false };
  const labels = (c) => keyGuide(c).map((g) => `${g.keys} ${g.label}`);
  assert.deepEqual(labels(base), ["← → ↑ ↓ キーを選び始める", "Tab 絞り込み・枚を替えるボタンへ"]);
  assert.ok(labels({ ...base, selected: true, canOpen: true }).includes("Enter Orca で依頼を開く"));
  // 開けない時（iPhone・開く先が無い）は Enter を出さない
  assert.ok(!labels({ ...base, selected: true }).some((l) => l.startsWith("Enter")));
  assert.deepEqual(labels({ ...base, other: "「止まっている」だけに絞る" }), ["Enter 「止まっている」だけに絞る", "↓ 盤へ戻る"]);
  assert.ok(labels({ ...base, filtered: true }).includes("Esc 絞り込みをやめる"));
  for (const c of [base, { ...base, selected: true, canOpen: true }, { ...base, filtered: true }])
    for (const l of labels(c)) assert.doesNotMatch(l, /済み|渡す|消す|送る|取り消/);
});
