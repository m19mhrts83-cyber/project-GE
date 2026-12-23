import { test } from 'node:test';
import assert from 'node:assert/strict';
import { FUEL_EMPTY, FUEL_LOW, fuelGauges, fuelResetText, viewRows } from '../lib/aiUsage.ts';

const NOW = Date.parse('2026-12-24T10:00:00+09:00');
const row = (agent, window, used, o = {}) => ({ agent, agent_label: agent.toUpperCase(), window, label: window.startsWith('five') || window === 'session' ? '5時間枠' : window.startsWith('monthly') ? '月枠' : '週枠', used_percent: used, resets_at: '2026-12-24T15:20:00+09:00', observed_at: '2026-12-24T09:50:00+09:00', ...o });
const gauges = (rows) => fuelGauges(viewRows({ generated_at: '', rows, verdicts: [], history: {} }, NOW));
const of = (gs, agent) => gs.find((g) => g.agent === agent);

test('残りは 100 から使用率を引く。5時間枠と週枠は別に出す', () => {
  const g = of(gauges([row('claude', 'five_hour', 30), row('claude', 'weekly', 62)]), 'claude');
  assert.deepEqual([g.short.remain, g.long.remain], [70, 38]);
  assert.deepEqual([g.short.label, g.long.label], ['5時間枠', '週枠']);
  assert.equal(g.state, 'ok');
  assert.match(g.verdict, /使える: きつい方で残り 38%/);
  assert.equal(g.short.resetsAt, '2026-12-24T15:20:00+09:00');
  assert.equal(fuelResetText(g.short.resetsAt), '12/24 15:20');
  assert.equal(fuelResetText(null), null);
});

test('5時間枠に余裕があっても、週枠が尽きていれば「使えない」と見分けられる', () => {
  const g = of(gauges([row('claude', 'five_hour', 10), row('claude', 'weekly', 100)]), 'claude');
  assert.equal(g.short.remain, 90);
  assert.equal(g.short.state, 'ok');
  assert.equal(g.long.remain, 0);
  assert.equal(g.long.state, 'empty');
  assert.equal(g.state, 'empty');
  assert.match(g.verdict, /使えない: 週枠が尽きている/);
  assert.match(g.verdict, /5時間枠は残り 90%でも使えない/);
  // 逆（週枠に余裕・5時間枠が尽きた）も、どの枠かを名指しする
  const r = of(gauges([row('codex', 'five_hour', 99), row('codex', 'weekly', 20)]), 'codex');
  assert.match(r.verdict, /使えない: 5時間枠が尽きている（週枠は残り 80%でも使えない）/);
});

test('取れない時は「不明」（値なし・古い・回復時刻を過ぎた）。0% や 100% と偽らない', () => {
  const gs = gauges([
    row('a', 'five_hour', null), row('a', 'weekly', null),
    row('b', 'five_hour', 40, { observed_at: '2026-12-23T10:00:00+09:00' }), // 古い
    row('c', 'five_hour', 95, { resets_at: '2026-12-24T09:00:00+09:00' }), row('c', 'weekly', 50), // 回復時刻を過ぎた
    row('d', 'error', null),
  ]);
  assert.deepEqual([of(gs, 'a').state, of(gs, 'a').short.remain, of(gs, 'a').long.remain], ['unknown', null, null]);
  assert.match(of(gs, 'a').verdict, /不明/);
  assert.equal(of(gs, 'b').short.why, '値が古い');
  assert.equal(of(gs, 'b').long, null); // その AI に無い枠は null（勝手に作らない）
  assert.equal(of(gs, 'c').short.remain, null);
  assert.match(of(gs, 'c').short.why, /回復時刻を過ぎた/);
  assert.equal(of(gs, 'c').state, 'ok'); // 週枠は取れている
  assert.match(of(gs, 'c').verdict, /5時間枠は不明/);
  assert.deepEqual([of(gs, 'd').state, of(gs, 'd').short, of(gs, 'd').long], ['unknown', null, null]);
});

test('少ない・尽きたの線、月枠は長い枠、同じ枠に複数あれば一番きつい物', () => {
  assert.deepEqual([FUEL_EMPTY, FUEL_LOW], [5, 30]);
  const gs = gauges([row('cursor', 'monthly', 75), row('x', 'weekly:opus', 40), row('x', 'weekly:sonnet', 96), row('x', 'session', 20)]);
  assert.deepEqual([of(gs, 'cursor').long.label, of(gs, 'cursor').long.remain, of(gs, 'cursor').state], ['月枠', 25, 'low']);
  assert.match(of(gs, 'cursor').verdict, /残り少ない: 月枠 25%/);
  assert.deepEqual([of(gs, 'x').long.remain, of(gs, 'x').short.remain, of(gs, 'x').state], [4, 80, 'empty']);
});

test('並び: 使える（きつい方の残りが多い順）→ 少ない → 尽きた → 不明', () => {
  const gs = gauges([row('empty', 'weekly', 100), row('unknown', 'weekly', null), row('ok50', 'weekly', 50), row('low', 'weekly', 80), row('ok90', 'weekly', 10)]);
  assert.deepEqual(gs.map((g) => g.agent), ['ok90', 'ok50', 'low', 'empty', 'unknown']);
});
