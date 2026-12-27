import { test } from 'node:test';
import assert from 'node:assert/strict';
import { appRows, appRegionLine, isAppEval, oldestAxisDate, totalOf } from '../lib/uiuxByApp.ts';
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

test('全軸の採点し直しの日: 1軸だけ磨いても、ページだけの採点でも新しくならない', () => {
  const one = apps.slice(0, 1);
  const s = { x: { japan: { a: 7, b: 7 }, world: { a: 6, b: 6 } } };
  const full = { date: '2026-12-01', scores: s };
  assert.equal(oldestAxisDate(one, axes, [full]), '2026-12-01');
  const oneAxis = { date: '2026-12-05', scores: s, rescored: [{ app: 'x', axis: 'a' }] };
  assert.equal(oldestAxisDate(one, axes, [full, oneAxis]), '2026-12-01');
  const pageOnly = { date: '2026-12-06', scores: s, rescored: [{ app: 'x', axis: 'b', page: '/p' }] };
  assert.equal(oldestAxisDate(one, axes, [full, oneAxis, pageOnly]), '2026-12-01');
  const sunday = { date: '2026-12-07', scores: s, rescored: [{ app: 'x', axis: 'a' }, { app: 'x', axis: 'b' }] };
  assert.equal(oldestAxisDate(one, axes, [sunday, full, oneAxis]), '2026-12-07');
});

test('全軸の採点し直しの日: 採点の記録が無い軸があれば null', () => {
  assert.equal(oldestAxisDate(apps, axes, [evals[1]]), null);
  assert.equal(oldestAxisDate(apps, axes, []), null);
});

test('実データ: 全軸の採点し直しの日が出て、最新の採点日より後にならない', () => {
  const d = oldestAxisDate(scorecard.apps, scorecard.axes, scorecard.evaluations);
  assert.match(d, /^\d{4}-\d{2}-\d{2}$/);
  assert.ok(d >= '2026-12-13');
  assert.ok(d <= scorecard.evaluations.map((e) => e.date).sort().at(-1));
});

test('ページの評価（scope がページ）は札・帯・推移・鮮度に混ざらない', () => {
  const page = { date: '2026-12-03', scope: '/mail', scores: { x: { japan: { a: 1, b: 1 }, world: { a: 1, b: 1 } } } };
  const withPage = [...evals, page];
  assert.equal(isAppEval({}), true);
  assert.equal(isAppEval({ scope: 'app' }), true);
  assert.equal(isAppEval(page), false);
  const x = appRows(apps, axes, withPage)[0];
  assert.deepEqual(x.regions.japan.trend.map((p) => p.date), ['2026-12-01', '2026-12-02']);
  assert.equal(x.regions.japan.now, 80);
  assert.deepEqual(x.regions.japan.axes.map((a) => a.score), [8, 8]);
  assert.equal(oldestAxisDate(apps, axes, withPage), oldestAxisDate(apps, axes, evals));
});
