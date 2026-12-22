import test from 'node:test';
import assert from 'node:assert/strict';
import { backupStatus, backupHealth, backupWeekly, median, waitStats, waitDays, ageSnapshotDays, buyFunnelFromCounts, weekRangesJst, waitPrev, WAIT_NO_PREV_NOTE, limitHitsWeekly } from '../lib/kpiExtra.ts';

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
  // 朝の写しの日数に、写した時刻から今までを足す（アイテム589）
  assert.deepEqual(ageSnapshotDays([0.2, 3], '2026-12-12T00:00:00+09:00', NOW), [0.7, 3.5]);
  assert.deepEqual(ageSnapshotDays([1], '壊れた', NOW), [1]);
});

test('買い進め: 週の範囲は月曜0時（日本時間）から次の月曜まで、最後の週は今まで', () => {
  const r = weekRangesJst(['2026-12-07', '2026-12-14']);
  assert.deepEqual(r[0], { week: '2026-12-07', from: '2026-12-06T15:00:00.000Z', to: '2026-12-13T15:00:00.000Z' });
  assert.deepEqual(r[1], { week: '2026-12-14', from: '2026-12-13T15:00:00.000Z', to: null });
});

test('買い進め: 週ごとの件数。1つでも読めなければ failed（0 と偽らない）', () => {
  const ok = buyFunnelFromCounts([{ all: 1200, kept: 700, inq: 3 }, { all: 300, kept: 90, inq: 0 }]);
  assert.equal(ok.failed, false);
  assert.deepEqual([ok.all, ok.kept, ok.inq], [[1200, 300], [700, 90], [3, 0]]);
  assert.equal(buyFunnelFromCounts([{ all: 1, kept: null, inq: 0 }]).failed, true);
});

test('判断待ち: 基準が違う間は前週比を出さない', () => {
  assert.deepEqual(waitPrev([null, 2.5, 3], true), { prev: 2.5, note: null });
  assert.deepEqual(waitPrev([null, null, 3], true), { prev: null, note: WAIT_NO_PREV_NOTE });
  assert.deepEqual(waitPrev([null, 2.5, 3], false), { prev: null, note: WAIT_NO_PREV_NOTE });
  assert.equal(WAIT_NO_PREV_NOTE, '前週比なし（集計の元を増やしたため）');
});

test('使用量の上限: 週の最後の値、行が無い週は null', () => {
  const v = limitHitsWeekly([{ recorded_at: '2026-12-05', value: 0 }, { recorded_at: '2026-12-06', value: 1 }], ['2026-11-30', '2026-12-07']);
  assert.deepEqual(v, [1, null]);
});

import { cfSlope, cfPath, checkinShares, spaceStepStreak } from '../lib/kpiExtra.ts';

test('月CFの道筋: 傾き・届く見込み・あと何件', () => {
  assert.equal(cfSlope([1, 2]), null);
  assert.equal(cfSlope([100, 200, 300]), 100);
  const p = cfPath([100000, 150000, 200000], '2026-11', 500000, 50000);
  assert.deepEqual([p.kind, p.gap, p.deals, p.eta], ['eta', 300000, 6, '2027年5月']);
  assert.equal(cfPath([300000, 250000, 200000], '2026-11', 500000, null).kind, 'flat');
  assert.equal(cfPath([300000, 250000, 200000], '2026-11', 500000, null).deals, null); // 設定が無ければ出さない
  assert.equal(cfPath([100000, 200000], '2026-11', 500000, null).kind, 'unknown');
  assert.equal(cfPath([], null, 500000, null).kind, 'unknown');
  assert.equal(cfPath([600000, 600000, 600000], '2026-11', 500000, null).kind, 'reached');
});

test('週1の1問: 割合と宇宙の一歩の連続', () => {
  const rows = [
    { week_start: '2026-11-30', alloc: { space: 5, ai_team: 15 }, space_step: true },
    { week_start: '2026-12-07', alloc: { space: 10, ai_team: 10 }, space_step: true },
  ];
  const w = ['2026-11-23', '2026-11-30', '2026-12-07', '2026-12-14'];
  assert.deepEqual(checkinShares(rows, w, 'space'), [null, 25, 50, null]);
  assert.equal(spaceStepStreak(rows, w), 2); // 今週が空でも先週から
  assert.equal(spaceStepStreak([{ week_start: '2026-12-07', alloc: {}, space_step: false }], w), 0);
  assert.equal(spaceStepStreak([], w), 0);
});
