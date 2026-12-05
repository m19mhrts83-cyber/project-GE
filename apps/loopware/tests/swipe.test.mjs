import { test } from 'node:test';
import assert from 'node:assert/strict';
import { loadLib } from './load.mjs';

const s = loadLib('swipe');

test('横にはっきり動いたときだけスワイプ', () => {
  assert.equal(s.isHorizontalDrag(5, 0), false); // ぶれ
  assert.equal(s.isHorizontalDrag(40, 35), false); // 斜め＝縦スクロール優先
  assert.equal(s.isHorizontalDrag(40, 10), true);
});

test('375px 幅: 96px 以上で決まり、足りなければ戻る', () => {
  assert.equal(s.swipeDecision(120, 10, 375), 'right');
  assert.equal(s.swipeDecision(-120, 10, 375), 'left');
  assert.equal(s.swipeDecision(80, 0, 375), null);
  assert.equal(s.swipeDecision(150, 140, 375), null); // 縦に動いている
});

test('ボタン・入力欄・下書きの行からはスワイプしない', () => {
  const el = (hit) => ({ closest: (sel) => (sel.includes(hit) ? {} : null) });
  assert.equal(s.isSwipeBlocked(el('button')), true);
  assert.equal(s.isSwipeBlocked(el('.desk-draft li')), true);
  assert.equal(s.isSwipeBlocked({ closest: () => null }), false);
  assert.equal(s.isSwipeBlocked(null), false);
});

test('元に戻すは数秒出す', () => {
  assert.ok(s.UNDO_MS >= 3000 && s.UNDO_MS <= 6000);
});
