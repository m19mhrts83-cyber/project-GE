import { test } from 'node:test';
import assert from 'node:assert/strict';
import { presenceNow, dutyToday, weeklyCounts, weekLabel, parseHandoffWeekly } from '../lib/agentHandoffs.ts';

const NOW = Date.parse('2026-12-06T03:00:00Z'); // 日 12:00 JST
const iso = (msAgo) => new Date(NOW - msAgo).toISOString();
const H = 3600_000;
const DAY6 = 6 * 24 * H;
const row = (o) => ({ id: 1, kind: 'handoff', task: 'S1', from_agent: 'ホーク', to_agent: 'Orca', model: null,
  reason: null, result: 'done', until_at: null, is_test: false, happened_at: iso(H), ...o });

test('記録が無ければ全員在・ふだんの当番', () => {
  const p = presenceNow([], {}, NOW);
  assert.ok(p.every((x) => !x.absent));
  const d = dutyToday(p, {}, NOW);
  assert.match(d.headline, /ふだん/);
});

test('ホーク在: S1 はホーク、S2・S9 は番頭のまま', () => {
  const d = dutyToday(presenceNow([], {}, NOW), {}, NOW);
  assert.deepEqual(d.lines.slice(0, 2).map((l) => [l.task, l.who]), [['S1', 'ホーク'], ['S2・S9', '番頭']]);
});

test('ホーク不在: S1 は Orca、S2・S9 は番頭', () => {
  const p = presenceNow([row({ kind: 'presence', result: 'absent', reason: '週枠切れ', task: null, to_agent: null })], {}, NOW);
  assert.equal(p.find((x) => x.agent === 'ホーク').absent, true);
  const d = dutyToday(p, {}, NOW);
  assert.deepEqual(d.lines.slice(0, 2).map((l) => [l.task, l.who]), [['S1', 'Orca'], ['S2・S9', '番頭']]);
});

test('不在の記録は24時間で切れる・試しの行は効かない', () => {
  const old = row({ kind: 'presence', result: 'absent', happened_at: iso(25 * H) });
  assert.equal(presenceNow([old], {}, NOW).find((x) => x.agent === 'ホーク').absent, false);
  const t = row({ kind: 'presence', result: 'absent', is_test: true });
  assert.equal(presenceNow([t], {}, NOW).find((x) => x.agent === 'ホーク').absent, false);
});

test('ジュゲム不在: 別の目線はホーク（残り20%以上）→ 無ければ大佐', () => {
  const ab = row({ kind: 'presence', from_agent: 'ジュゲム', result: 'absent' });
  const hawk = (pct) => ({ ホーク: { pct, observed_at: iso(H), resets_at: null, label: 'Grok' } });
  let d = dutyToday(presenceNow([ab], hawk(50), NOW), hawk(50), NOW);
  assert.equal(d.lines.find((l) => l.task === '別の目線').who, 'ホーク');
  d = dutyToday(presenceNow([ab], hawk(85), NOW), hawk(85), NOW);
  assert.equal(d.lines.find((l) => l.task === '別の目線').who, '大佐');
  d = dutyToday(presenceNow([ab], {}, NOW), {}, NOW);
  assert.equal(d.lines.find((l) => l.task === '別の目線').who, '大佐'); // 残量が読めない時は呼ばない
  assert.equal(d.lines.find((l) => l.task === '食い違いチェック').who, '番頭');
});

test('2人とも不在 → 大佐＋番頭、割れたら大佐', () => {
  const rows = ['ホーク', 'ジュゲム'].map((a) => row({ kind: 'presence', from_agent: a, result: 'absent' }));
  assert.match(dutyToday(presenceNow(rows, {}, NOW), {}, NOW).headline, /割れたら大佐/);
});

test('残量100%は不在、古い値・読めない値は不在にしない', () => {
  const u = { ホーク: { pct: 100, observed_at: iso(H), resets_at: null, label: 'Grok' } };
  assert.equal(presenceNow([], u, NOW).find((x) => x.agent === 'ホーク').absent, true);
  const stale = { ホーク: { pct: 100, observed_at: iso(72 * H), resets_at: null, label: 'Grok' } };
  assert.equal(presenceNow([], stale, NOW).find((x) => x.agent === 'ホーク').absent, false);
});

test('Codex 使用90%以上なら ChatGPT 枠はジュゲム専用と出す', () => {
  const u = { ジュゲム: { pct: 92, observed_at: iso(H), resets_at: null, label: 'Codex' } };
  const d = dutyToday(presenceNow([], u, NOW), u, NOW);
  assert.ok(d.notes.some((n) => n.includes('ジュゲム専用')));
});

test('週ごとの回数（試しと在・不在は数えない）', () => {
  assert.equal(weekLabel(NOW), '2026-W49');
  const rows = [row({}), row({ happened_at: iso(8 * 24 * H) }), row({ is_test: true }), row({ kind: 'presence' })];
  const c = weeklyCounts(rows, NOW);
  assert.equal(c.length, 8);
  assert.deepEqual(c.slice(-2), [{ week: '2026-W48', count: 1 }, { week: '2026-W49', count: 1 }]);
});

test('週次の写しを読む', () => {
  assert.equal(parseHandoffWeekly('x'), null);
  assert.equal(parseHandoffWeekly(JSON.stringify({ suggestions: ['a'] })).suggestions[0], 'a');
});

import { s1ArrivalsByDay, s1SwitchCandidate } from '../lib/agentHandoffs.ts';

test('S1 取込の到着: 日ごとの初件・最終件・件数、無い日は不明のまま', () => {
  const at = ['2026-12-06T02:08:00Z', '2026-12-06T03:24:00Z', '2026-11-30T02:07:00Z', '2026-11-29T02:40:00Z'];
  const d = s1ArrivalsByDay(at, NOW, 28);
  assert.equal(d.length, 28);
  assert.deepEqual(d[0], { date: '2026-12-06', weekday: '日', count: 2, first: '11:08', last: '12:24' });
  const none = d.find((x) => x.date === '2026-12-05');
  assert.deepEqual([none.count, none.first, none.last], [0, null, null]);
  const c = s1SwitchCandidate(d);
  assert.deepEqual(c, { latestFirst: '11:40', latestDate: '2026-11-29', candidate: '12:10' });
  assert.equal(s1SwitchCandidate(s1ArrivalsByDay([], NOW)), null);
});

test('古い値: 7日より前・期限切れ・リセット後・時刻不明（推測で埋めない）', async () => {
  const { staleReasons } = await import('../lib/agentHandoffs.ts');
  assert.deepEqual(staleReasons({ observed_at: iso(H), resets_at: iso(-DAY6), expires_at: iso(-H) }, NOW), []);
  assert.deepEqual(staleReasons({ observed_at: iso(25 * H), resets_at: null, expires_at: iso(H) }, NOW), ['アプリの期限切れ']);
  assert.deepEqual(staleReasons({ observed_at: iso(15 * 24 * H), resets_at: iso(14 * 24 * H) }, NOW),
    ['7日より前に測った値', '週のリセット後（前の週の値）']);
  assert.deepEqual(staleReasons({ observed_at: null }, NOW), ['測った時刻が不明']);
  assert.deepEqual(staleReasons(undefined, NOW), ['値なし']);
});

test('古い値のホークは当番の判断に使わない（100%でも不在にしない・別の目線は大佐）', () => {
  const u = { ホーク: { pct: 100, observed_at: iso(H), resets_at: iso(2 * H), label: 'Grok' } };
  assert.equal(presenceNow([], u, NOW).find((x) => x.agent === 'ホーク').absent, false);
  const room = { ホーク: { pct: 0, observed_at: iso(25 * H), resets_at: null, expires_at: iso(H), label: 'Grok' } };
  const p = presenceNow([row({ from_agent: 'ジュゲム', kind: 'presence', result: 'absent', task: null, to_agent: null })], room, NOW);
  const d = dutyToday(p, room, NOW);
  const second = d.lines.find((l) => l.task === '別の目線');
  assert.deepEqual([second.who, second.note], ['大佐', 'ホークの残量が古い値']);
});
