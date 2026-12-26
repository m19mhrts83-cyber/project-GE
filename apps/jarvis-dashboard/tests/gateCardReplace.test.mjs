import { test } from 'node:test';
import assert from 'node:assert/strict';
import { gateReplaceBlocks } from '../lib/gateCardReplace.ts';

const card = [
  { type: 'section', text: { type: 'mrkdwn', text: '*【物件進行ゲート】保留リマインド（3件）*' } },
  { type: 'section', text: { type: 'mrkdwn', text: '*1) A*' } },
  { type: 'actions', block_id: 'gate_rm_a_1', elements: [] },
  { type: 'section', text: { type: 'mrkdwn', text: '*2) B*' } },
  { type: 'actions', block_id: 'gate_rm_b_2', elements: [] },
  { type: 'section', text: { type: 'mrkdwn', text: '*3) C*' } },
  { type: 'actions', block_id: 'gate_rm_c_3', elements: [] },
];
const base = { icon: '✅', title: '問合せ送信を受け付けました', message: 'A を受付' };

test('複数件のカードでは押した行だけ差し替え、他のボタンは残る', () => {
  const out = gateReplaceBlocks({ ...base, messageBlocks: card, blockId: 'gate_rm_b_2' });
  assert.equal(out.length, card.length);
  assert.equal(out[4].type, 'context');
  assert.match(out[4].elements[0].text, /問合せ送信を受け付けました/);
  assert.equal(out[2].type, 'actions');
  assert.equal(out[6].type, 'actions');
  assert.equal(card[4].type, 'actions'); // 元は書き換えない
});

test('最後の1件を押したら従来どおり結果1件のカード', () => {
  const one = [card[0], card[1], card[2]];
  const out = gateReplaceBlocks({ ...base, messageBlocks: one, blockId: 'gate_rm_a_1' });
  assert.equal(out.length, 1);
  assert.equal(out[0].type, 'section');
});

test('block_id が見つからない・blocks が無い時は従来の1件カード', () => {
  assert.equal(gateReplaceBlocks({ ...base, messageBlocks: card, blockId: 'zzz' }).length, 1);
  assert.equal(gateReplaceBlocks({ ...base, messageBlocks: undefined, blockId: '' }).length, 1);
});

test('job_id は1件カードに付く', () => {
  const out = gateReplaceBlocks({ ...base, jobId: 'j1', messageBlocks: [], blockId: '' });
  assert.match(out[0].text.text, /job_id=`j1`/);
});
