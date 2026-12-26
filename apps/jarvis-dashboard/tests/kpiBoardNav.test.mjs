import { test } from 'node:test';
import assert from 'node:assert/strict';
import { guideItems, keyAllowed, moveBoard, moveIndex, navKey } from '../lib/kpiBoardNav.ts';

const where = (o = {}) => ({ tag: 'A', editable: false, inBoard: true, onBody: false, composing: false, keyCode: 40, mods: false, ...o });
const ctx = (o = {}) => ({ rows: 3, rowSelected: false, rowAction: null, rowButtons: [], onButton: null, boardIndex: 0, boards: 5, overlay: null, ...o });
const keys = (c) => guideItems(c).map((g) => g.keys);

test('キーはボードにフォーカスがある時だけ効く（入力欄・変換中・修飾キーでは効かない）', () => {
  assert.equal(keyAllowed(where()), true);
  assert.equal(keyAllowed(where({ tag: 'BODY', inBoard: false, onBody: true })), true);
  assert.equal(keyAllowed(where({ inBoard: false })), false); // 横のメニューなど、ボードの外
  for (const tag of ['INPUT', 'TEXTAREA', 'SELECT']) assert.equal(keyAllowed(where({ tag })), false, tag);
  assert.equal(keyAllowed(where({ editable: true })), false);
  assert.equal(keyAllowed(where({ composing: true })), false); // 日本語の変換中
  assert.equal(keyAllowed(where({ keyCode: 229 })), false); // 変換中のキー
  assert.equal(keyAllowed(where({ mods: true })), false);
});

test('使うキーは 矢印・Esc と J／K だけ（D・L・H・Z・Q・V は足さない）', () => {
  assert.deepEqual(['ArrowDown', 'ArrowUp', 'ArrowLeft', 'ArrowRight', 'Escape', 'j', 'K'].map(navKey), ['down', 'up', 'left', 'right', 'esc', 'down', 'up']);
  for (const k of ['d', 'l', 'h', 'z', 'q', 'v', 'D', 'Enter', 'Tab', ' ']) assert.equal(navKey(k), null, k);
});

test('行と枚の動き: 端で止まる・選んでいない時は先頭か末尾から', () => {
  assert.deepEqual([moveIndex(-1, 3, 1), moveIndex(-1, 3, -1), moveIndex(0, 3, -1), moveIndex(2, 3, 1), moveIndex(1, 3, 1), moveIndex(0, 0, 1)], [0, 2, 0, 2, 2, -1]);
  assert.deepEqual([moveBoard(0, 5, -1), moveBoard(0, 5, 1), moveBoard(4, 5, 1)], [0, 1, 4]);
});

test('案内帯: 今使える操作だけを出す', () => {
  // 開いた直後（何も選んでいない・1枚目）: 行を選び始める と 右の枚だけ
  assert.deepEqual(guideItems(ctx()), [{ keys: '↑ ↓', label: '行を選び始める' }, { keys: '→', label: '枚を替える' }]);
  // 行を選んだ: Enter は行の呼び名・Tab はその行のボタン
  const sel = guideItems(ctx({ rowSelected: true, rowAction: '古い順に開く', rowButtons: ['済み', 'あとで', '担当に渡す'] }));
  assert.deepEqual(sel.map((g) => `${g.keys}=${g.label}`), ['↑ ↓=行を選ぶ', 'Enter=古い順に開く', 'Tab=済み・あとで・担当に渡す', '→=枚を替える']);
  // 開く先もボタンも無い行: Enter・Tab は出さない
  assert.deepEqual(keys(ctx({ rowSelected: true })), ['↑ ↓', '→']);
  // ボタンにいる: 押す・ボタンを選ぶ・行へ戻る だけ
  assert.deepEqual(guideItems(ctx({ rowSelected: true, rowButtons: ['済み', 'あとで'], onButton: '済み' })).map((g) => `${g.keys}=${g.label}`), ['Enter=「済み」を押す', '← →=ボタンを選ぶ', 'Esc=行へ戻る']);
  assert.deepEqual(keys(ctx({ rowSelected: true, rowButtons: ['済み'], onButton: '済み' })), ['Enter', 'Esc']);
  // 行が無い枚: 上下は出さない。途中の枚は左右・最後の枚は左だけ・1枚目でなければ Esc で戻れる
  assert.deepEqual(keys(ctx({ rows: 0, boardIndex: 2 })), ['← →']);
  assert.deepEqual(keys(ctx({ rowSelected: true, boardIndex: 4 })), ['↑ ↓', '←', 'Esc']);
  // 引き出しが開いている間は、閉じる操作だけ
  assert.deepEqual(guideItems(ctx({ overlay: '全部の数字' }))[0], { keys: 'Esc', label: '全部の数字を閉じる' });
  // 行の外の押せる物（引き出しを開くボタンなど）の上: Enter はその物に効く。行の操作は出さない
  assert.deepEqual(guideItems(ctx({ rowSelected: true, rowAction: 'Zaimの操作手順を見る', rowButtons: ['済み'], other: '全部の数字を開く' })).map((g) => `${g.keys}=${g.label}`), ['Enter=全部の数字を開く', '↑ ↓=行へ戻る']);
  // 足さないと決めたキーは案内に出ない
  const all = [ctx(), ctx({ rowSelected: true, rowAction: 'x', rowButtons: ['済み'] }), ctx({ onButton: '済み', rowButtons: ['済み', 'あとで'] }), ctx({ overlay: 'x' })].flatMap(keys).join(' ');
  assert.doesNotMatch(all, /[DLHZQV]/);
});
