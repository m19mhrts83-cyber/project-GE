import test from 'node:test';
import assert from 'node:assert/strict';
import { commuteDays, commuteRate, commuteSum } from '../lib/kpiCommute.ts';

const d = (day, loaded, spoken, how = spoken == null ? 'none' : 'matched') => ({ payload: { day, loaded, spoken, how } });

test('通勤ブリーフ: まとめが無い日は率に入れず、日数だけ数える', () => {
  const days = commuteDays([d('2026-12-03', 8, null), d('2026-12-02', 10, 5), d('2026-12-01', 5, 1, 'stated'), { payload: null }]);
  assert.deepEqual(days.map((x) => x.day), ['2026-12-01', '2026-12-02', '2026-12-03']);
  assert.deepEqual(commuteSum(days, '2026-12-01', '2026-12-03'), { briefs: 3, counted: 2, estimated: 1, spoken: 6, loaded: 15, rate: 40 });
  assert.deepEqual(days.map(commuteRate), [20, 50, null]);
});

test('通勤ブリーフ: 期間の外は数えない。数えられる日が無ければ率は null（0% にしない）', () => {
  const days = commuteDays([d('2026-12-01', 5, 5), d('2026-12-03', 8, null)]);
  assert.equal(commuteSum(days, '2026-12-02', '2026-12-04').rate, null);
  assert.equal(commuteSum(days, '2026-12-02', '2026-12-04').briefs, 1);
});
