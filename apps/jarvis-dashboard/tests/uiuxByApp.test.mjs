import { test } from 'node:test';
import assert from 'node:assert/strict';
import { appRows, appRegionLine, totalOf } from '../lib/uiuxByApp.ts';
import scorecard from '../config/uiux_scorecard.json' with { type: 'json' };

const axes = [{ key: 'a', label: 'A' }, { key: 'b', label: 'B' }];
const apps = [{ key: 'x', label: 'X' }, { key: 'y', label: 'Y' }, { key: 'z', label: 'Z' }];
const evals = [
  { date: '2026-12-02', scores: { x: { japan: { a: 8, b: 8 }, world: { a: 6, b: 6 } }, y: { japan: { a: 5, b: 5 }, world: { a: 4, b: 4 } }, z: { japan: { a: 8, b: 9 }, world: { a: 7, b: 7 } } } },
  { date: '2026-12-01', scores: { x: { japan: { a: 7, b: 7 }, world: { a: 5, b: 5 } } } },
];

test('3アプリすべてが日本・世界の両方で並ぶ', () => {
  const rows = appRows(apps, axes, evals);
  assert.deepEqual(rows.map((r) => r.key), ['x', 'y', 'z']);
  assert.equal(rows[2].regions.japan.now, 85);
  assert.equal(rows[2].regions.world.now, 70);
});

test('推移は古い順・前回値は最新の一つ前、採点のない日は飛ばす', () => {
  const x = appRows(apps, axes, evals)[0];
  assert.deepEqual(x.regions.japan.trend.map((p) => p.date), ['2026-12-01', '2026-12-02']);
  assert.equal(x.regions.japan.prev, 70);
  assert.equal(appRows(apps, axes, evals)[1].regions.japan.prev, null);
});

test('軸別は最新採点の点、未採点は null', () => {
  const z = appRows(apps, axes, evals)[2];
  assert.deepEqual(z.regions.japan.axes.map((a) => a.score), [8, 9]);
  assert.equal(totalOf(undefined, axes), null);
});

test('補足の1行に3アプリの日本・世界が入る', () => {
  const line = appRegionLine(appRows(apps, axes, evals));
  assert.match(line, /X 日本80点・世界60点／Y 日本50点・世界40点／Z 日本85点・世界70点/);
});

test('本物の採点表: ループウェアが最新で日本・世界とも採点されている', () => {
  const rows = appRows(scorecard.apps, scorecard.axes, scorecard.evaluations);
  const lw = rows.find((r) => r.key === 'loopware');
  assert.ok(lw, 'apps にループウェアがある');
  assert.equal(typeof lw.regions.japan.now, 'number');
  assert.equal(typeof lw.regions.world.now, 'number');
  assert.ok(lw.regions.japan.trend.length >= 2);
  assert.equal(rows.length, scorecard.apps.length);
});
