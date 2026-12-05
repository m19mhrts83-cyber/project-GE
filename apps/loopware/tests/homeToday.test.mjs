import { test } from 'node:test';
import assert from 'node:assert/strict';
import { loadLib } from './load.mjs';

const h = loadLib('homeToday');

test('粒: 返信・採る・見送る・迷う。自動で閉じた分とメモは出さない', () => {
  const rows = [
    { action: 'sent', payload: { outcome: 'take' } },
    { action: 'todoist', payload: { outcome: 'take' } },
    { action: 'skipped', payload: { outcome: 'ng' } },
    { action: 'hesitated', payload: { outcome: 'hesitate' } },
    { action: 'done', payload: { outcome: 'take', source_detail: 'auto_policy' } },
    { action: 'comment', payload: { outcome: 'note' } },
    { action: 'done', payload: null },
  ];
  assert.deepEqual([...h.todayBeads(rows)], ['reply', 'take', 'skip', 'hold', 'take']);
});

test('中央値は実測が5件以上のときだけ', () => {
  const r = (ms) => ({ payload: { decide_ms: ms } });
  assert.equal(h.medianDecideMs([r(1000), r(2000), r(3000), r(4000)]), null);
  assert.equal(h.medianDecideMs([r(1000), r(2000), r(3000), r(4000), r(90000)]), 3000);
  assert.equal(h.medianDecideMs([r(1000), r(2000), r(3000), r(5000), r(6000), r(7000)]), 4000);
  assert.equal(h.medianDecideMs([{ payload: {} }, { payload: null }]), null);
});

test('目安の分: 出せないときは null・1分未満は1分', () => {
  assert.equal(h.etaMinutes(12, 30000), 6);
  assert.equal(h.etaMinutes(1, 3000), 1);
  assert.equal(h.etaMinutes(0, 30000), null);
  assert.equal(h.etaMinutes(5, null), null);
  assert.equal(h.etaMinutes(null, 3000), null);
});

test('JST の今日 0 時', () => {
  assert.equal(h.jstDayStartIso(new Date('2026-12-05T01:00:00Z')), '2026-12-04T15:00:00.000Z');
  assert.equal(h.jstDayStartIso(new Date('2026-12-05T16:00:00Z')), '2026-12-05T15:00:00.000Z');
});
