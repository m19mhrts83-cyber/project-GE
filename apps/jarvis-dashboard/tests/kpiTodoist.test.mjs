import { test } from 'node:test';
import assert from 'node:assert/strict';
import { todoistSeries, sumTodoist, netLine, sumWho, parseTodoistMeta } from '../lib/kpiTodoist.ts';

const w = (o = 0, a = 0, j = 0) => ({ owner: o, ai_owner: a, ai_jarvis: j });
const day = (d, added, comp, del = w(), remaining = 100) => ({ day: d, remaining, added, completed: comp, deleted: del, overdue: null, stale30: null });

test('届いていない日は null のまま（0 と偽らない）', () => {
  const s = todoistSeries([{ recorded_at: '2026-12-22T00:00:00+00:00', payload: day('2026-12-22', 1, w(1)) }], ['2026-12-21', '2026-12-22']);
  assert.equal(s[0], null);
  assert.equal(s[1].added, 1);
});

test('完了と削除を分け、誰が閉じたかを足す', () => {
  const s = sumTodoist([day('a', 3, w(2, 1, 0), w(0, 1, 1)), day('b', 1, w(0, 0, 2)), null]);
  assert.equal(s.days, 2);
  assert.equal(s.added, 4);
  assert.equal(s.completed, 5);
  assert.equal(s.deleted, 2);
  assert.equal(s.closed, 7);
  assert.deepEqual(s.byWho, { owner: 2, ai_owner: 2, ai_jarvis: 3 });
  assert.equal(s.net, -3);
  assert.equal(sumWho(w(1, 2, 3)), 6);
});

test('届いた日が無ければ null・1行の文', () => {
  assert.equal(sumTodoist([null, null]), null);
  assert.match(netLine(null, '7日'), /記録なし/);
  assert.match(netLine(sumTodoist([day('a', 2, w(5))]), '7日'), /3件 減った/);
  assert.match(netLine(sumTodoist([day('a', 5, w(2))]), '7日'), /\+3.*3件 増えた/);
  assert.match(netLine(sumTodoist([day('a', 2, w(2))]), '7日'), /増減なし/);
});

test('meta は壊れた文字列でも落ちない', () => {
  assert.equal(parseTodoistMeta('x{'), null);
  assert.equal(parseTodoistMeta(null), null);
  assert.equal(parseTodoistMeta('{"ok":true}').ok, true);
});
