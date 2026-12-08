import { test } from 'node:test';
import assert from 'node:assert/strict';
import { urgentDeadline, deadlineLabel, todayJstYmd } from '../lib/homeDeadline.ts';

const TODAY = '2026-12-08';

test('締切まで3日以内は迫った扱い、4日以上先は違う', () => {
  assert.deepEqual(urgentDeadline({ report_deadline: '2026-12-11' }, TODAY), { date: '2026-12-11', daysLeft: 3 });
  assert.equal(urgentDeadline({ report_deadline: '2026-12-12' }, TODAY), null);
  assert.equal(urgentDeadline({ due_date: TODAY }, TODAY).daysLeft, 0);
});

test('超過は7日前まで。古い超過は居座らせない', () => {
  assert.equal(urgentDeadline({ due_date: '2026-12-01' }, TODAY).daysLeft, -7);
  assert.equal(urgentDeadline({ due_date: '2026-11-30' }, TODAY), null);
});

test('支払い済みの引落日は数えない', () => {
  assert.equal(urgentDeadline({ due_date: '2026-12-09', settled_due: '2026-12-09' }, TODAY), null);
});

test('解約期限の配列は一番近いもの、日数だけの項目も読む', () => {
  const cards = [{ cancel_deadline_to_skip_next: null }, { cancel_deadline_to_skip_next: '2026-12-10' }];
  assert.equal(urgentDeadline({ cards }, TODAY).daysLeft, 2);
  assert.deepEqual(urgentDeadline({ days_until: -1 }, TODAY), { date: null, daysLeft: -1 });
});

test('締切項目がなければ null', () => {
  assert.equal(urgentDeadline(null, TODAY), null);
  assert.equal(urgentDeadline({ days_left: 1, report_deadline: 'x' }, TODAY), null);
});

test('表示と JST の今日', () => {
  assert.equal(deadlineLabel({ date: '2026-12-10', daysLeft: 2 }), '締切 12/10（あと2日）');
  assert.equal(deadlineLabel({ date: null, daysLeft: -1 }), '締切 1日超過');
  assert.equal(todayJstYmd(new Date('2026-12-07T15:30:00Z')), '2026-12-08');
});
