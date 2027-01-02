import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { groupHolds, groupNumbers, matches } from '../lib/propertyNumbers.ts';

const deals = [
  { id: 'd1', title: 'テスト No.1', status: 'passed', stage: 'passed' },
  { id: 'd2', title: 'テスト No.1 の写し', status: 'archived', stage: null },
  { id: 'd3', title: 'テスト No.2', status: 'viewing', stage: 'candidate' },
  { id: 'h1', title: '配信メール', status: 'viewing', stage: 'inquiry' },
];

test('番号ごとに、つながっている行をまとめる。番号は数字の順・元の行が先', () => {
  const g = groupNumbers(
    [{ property_no: 'KD-10000', property_id: 'p3', property_type: 'other', open_links: 0 },
     { property_no: 'KB-0002', property_id: 'p2', property_type: 'kodate', open_links: 1 },
     { property_no: 'KD-0001', property_id: 'p1', property_type: 'other', open_links: 2 }],
    [{ deal_id: 'd2', property_id: 'p1', link_kind: 'duplicate_mail' }, { deal_id: 'd1', property_id: 'p1', link_kind: 'source' }, { deal_id: 'd3', property_id: 'p2', link_kind: 'source' }],
    deals,
  );
  assert.deepEqual(g.map((x) => x.no), ['KD-0001', 'KB-0002', 'KD-10000']);
  assert.deepEqual(g[0].deals.map((d) => [d.id, d.kind]), [['d1', '元の行'], ['d2', '同じメールの写し']]);
  assert.equal(g[1].type, '戸建');
  assert.deepEqual(g[2].deals, []);
});

test('読めなかった行は id だけで残す（消さない）', () => {
  const g = groupNumbers([{ property_no: 'XX-0005', property_id: 'p', property_type: null, open_links: 1 }], [{ deal_id: 'zz', property_id: 'p', link_kind: 'source' }], []);
  assert.equal(g[0].deals[0].id, 'zz');
  assert.equal(g[0].deals[0].title, null);
});

test('保留は理由の順', () => {
  const h = groupHolds([{ deal_id: 'h1', reason: 'twin_unverified', resend_hold: false }, { deal_id: 'd3', reason: 'not_property', resend_hold: true }], deals);
  assert.deepEqual(h.map((x) => [x.id, x.reason, x.resend_hold]), [['d3', 'not_property', true], ['h1', 'twin_unverified', false]]);
});

test('探す：番号は桁や小文字でも同じ番号だけ。ほかは題名の一部', () => {
  assert.equal(matches('', 'KD-0076', 'kd76'), true);
  assert.equal(matches('', 'KD-0076', 'KD-0076'), true);
  assert.equal(matches('', 'KD-0760', 'KD-76'), false);
  assert.equal(matches('', 'KB-0076', 'KD-0076'), false);
  assert.equal(matches('', 'KD-10000', 'kd-10000'), true);
  assert.equal(matches('関西 No.336 垂水', 'KD-0076', 'No.336'), true);
  assert.equal(matches('関西 No.337', 'KD-0075', 'No.336'), false);
  assert.equal(matches('x', 'KD-0001', ''), true);
});

test('画面は読むだけ（書く呼び出しを持たない）', () => {
  const src = readFileSync(new URL('../app/property-numbers/page.tsx', import.meta.url), 'utf8') + readFileSync(new URL('../lib/propertyNumbers.ts', import.meta.url), 'utf8');
  for (const w of ['.insert(', '.update(', '.delete(', '.upsert(', '.rpc(']) assert.equal(src.includes(w), false, w);
});
