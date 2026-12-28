import { test } from 'node:test';
import assert from 'node:assert/strict';
import { todoistSeries, sumTodoist, closedRemaining, netLine, sumWho, parseTodoistMeta, latestOverdue, latestRemaining, overdueWeekly, alignOpenNow } from '../lib/kpiTodoist.ts';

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

test('戻し（完了から開き直した物）も増えた数に入れる', () => {
  const s = sumTodoist([{ ...day('a', 19, w(16)), uncompleted: 3 }]);
  assert.equal(s.reopened, 3);
  assert.equal(s.net, 6);
  assert.match(netLine(s, '7日'), /新規 19 ＋ 戻し 3 − 処置 16 ＝ \+6.*6件 増えた/);
});

test('推移の残りは1日が終わった日だけ（朝の時点の今日・途中のままの行は入れない）', () => {
  const s = [day('a', 0, w(), w(), 178), day('b', 0, w(), w(), 184), null, { ...day('c', 0, w(), w(), 184), partial: true }, { ...day('d', 0, w(), w(), 185), partial: true }];
  assert.deepEqual(closedRemaining(s), [178, 184, null, null]);
  assert.deepEqual(closedRemaining([]), []);
});

test('meta は壊れた文字列でも落ちない', () => {
  assert.equal(parseTodoistMeta('x{'), null);
  assert.equal(parseTodoistMeta(null), null);
  assert.equal(parseTodoistMeta('{"ok":true}').ok, true);
});

/* ---- 数字を1つの元にそろえる（アイテム592）: 期日切れ・残りは kpi_todoist_day が正 ---- */
const od = (d, overdue, remaining = 100) => ({ ...day(d, 0, w(), w(), remaining), overdue });

test('期日切れ・残りは、値が入っている一番新しい日を使う', () => {
  const s = [od('2026-12-21', 30, 170), null, { ...od('2026-12-23', 32, 177), overdue: null }];
  assert.deepEqual(latestOverdue(s), { day: '2026-12-21', value: 30 });
  assert.deepEqual(latestRemaining(s), { day: '2026-12-23', value: 177 });
  assert.equal(latestOverdue([null]), null);
  assert.equal(latestRemaining([]), null);
});

test('週ごとの期日切れ: その週の最後の日の値・無い週は null（0 と偽らない）', () => {
  const s = [od('2026-12-14', 20), od('2026-12-18', 25), od('2026-12-21', 30), od('2026-12-23', 32)];
  assert.deepEqual(overdueWeekly(s, ['2026-12-07', '2026-12-14', '2026-12-21']), [null, 25, 32]);
});

test('仕事の流れの今の残数を日ごとの残りに合わせる（今週に実数がある時だけ）', () => {
  const wk = (week_start, open_end) => ({ week_start, open_end, in: 1 });
  const s = [wk('2026-12-14', 90), wk('2026-12-21', 85)];
  const a = alignOpenNow(s, { day: '2026-12-23', value: 177 });
  assert.equal(a[1].open_end, 177);
  assert.equal(a[0].open_end, 90);
  assert.equal(s[1].open_end, 85);
  assert.equal(alignOpenNow(s, { day: '2026-12-20', value: 177 })[1].open_end, 85);
  assert.equal(alignOpenNow(s, null)[1].open_end, 85);
  assert.deepEqual(alignOpenNow([wk('2026-12-14', 90), null], { day: '2026-12-23', value: 1 }), [wk('2026-12-14', 90), null]);
});
