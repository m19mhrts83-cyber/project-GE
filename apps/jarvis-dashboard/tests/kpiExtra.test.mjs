import test from 'node:test';
import assert from 'node:assert/strict';
import { backupStatus, backupHealth, backupWeekly, median, waitStats, waitDays, buyFunnelWeekly, limitHitsWeekly } from '../lib/kpiExtra.ts';

const NOW = Date.parse('2026-12-12T12:00:00+09:00');
const row = (job_id, o = {}) => ({ job_id, day: '2026-12-12', state: 'green', last_result: 'ok', last_run_at: '2026-12-12T03:00:00+09:00', ...o });

test('バックアップ: 24時間以内の成功だけ ok。記録なしは 0 にしない', () => {
  assert.equal(backupStatus(row('a'), NOW), 'ok');
  assert.equal(backupStatus(row('a', { last_run_at: '2026-12-10T03:00:00+09:00' }), NOW), 'ng');
  assert.equal(backupStatus(row('a', { last_result: 'error' }), NOW), 'ng');
  assert.equal(backupStatus(row('a', { last_run_at: null }), NOW), 'unknown');
  assert.equal(backupStatus(undefined, NOW), 'unknown');
  const h = backupHealth([row('launchd:jarvis.repo-mirror'), row('launchd:jarvis.private-backup', { last_run_at: null })], '2026-12-12', NOW);
  assert.deepEqual([h.ok, h.ng, h.unknown, h.rate], [1, 0, 2, 100]);
  const none = backupHealth([], '2026-12-12', NOW);
  assert.equal(none.rate, null);
});

test('バックアップ: 週ごとは週の最後の日', () => {
  const rows = [row('launchd:jarvis.repo-mirror', { day: '2026-12-08' }), row('launchd:jarvis.repo-mirror', { day: '2026-12-10', last_run_at: '2026-12-10T08:00:00+09:00' })];
  assert.deepEqual(backupWeekly(rows, ['2026-11-30', '2026-12-07'], NOW), [null, 100]);
});

test('判断待ち: 中央値と3日超', () => {
  assert.equal(median([]), null);
  assert.equal(median([1, 5, 3]), 3);
  assert.equal(median([1, 2]), 1.5);
  assert.deepEqual(waitStats([0.5, 4, 9]), { n: 3, median: 4, over3: 2 });
  assert.equal(waitDays('2026-12-10T12:00:00+09:00', NOW), 2);
  assert.equal(waitDays('壊れた', NOW), null);
});

test('買い進め: 候補と問合せの週ごと', () => {
  const f = buyFunnelWeekly(
    [{ created_at: '2026-12-08T10:00:00+09:00', inquiry_sent_at: '2026-12-09T10:00:00+09:00' }, { created_at: '2026-12-01T10:00:00+09:00' }],
    ['2026-11-30', '2026-12-07'],
  );
  assert.deepEqual(f.cand, [1, 1]);
  assert.deepEqual(f.inq, [0, 1]);
});

test('使用量の上限: 週の最後の値、行が無い週は null', () => {
  const v = limitHitsWeekly([{ recorded_at: '2026-12-05', value: 0 }, { recorded_at: '2026-12-06', value: 1 }], ['2026-11-30', '2026-12-07']);
  assert.deepEqual(v, [1, null]);
});
