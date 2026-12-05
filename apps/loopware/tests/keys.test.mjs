import { test } from 'node:test';
import assert from 'node:assert/strict';
import { loadLib } from './load.mjs';

const k = loadLib('keys');
const MAP = { 1: 'take', 2: 'skip', 3: 'hold' };

test('1/2/3 で 採る・見送る・迷う', () => {
  assert.equal(k.keyChoice({ key: '1', target: { tagName: 'BODY' } }, MAP), 'take');
  assert.equal(k.keyChoice({ key: '2', target: { tagName: 'DIV' } }, MAP), 'skip');
  assert.equal(k.keyChoice({ key: '3' }, MAP), 'hold');
  assert.equal(k.keyChoice({ key: '4' }, MAP), null);
});

test('入力欄にフォーカス中は効かせない', () => {
  for (const tagName of ['INPUT', 'TEXTAREA', 'SELECT', 'input']) {
    assert.equal(k.keyChoice({ key: '1', target: { tagName } }, MAP), null, tagName);
  }
  assert.equal(k.keyChoice({ key: '1', target: { tagName: 'DIV', isContentEditable: true } }, MAP), null);
});

test('修飾キー・変換中・押しっぱなしでは効かせない', () => {
  for (const extra of [{ ctrlKey: true }, { metaKey: true }, { altKey: true }, { isComposing: true }, { repeat: true }]) {
    assert.equal(k.keyChoice({ key: '1', ...extra }, MAP), null, JSON.stringify(extra));
  }
});

test('Enter / Esc は奪わない（各画面の既存の動きのまま）', () => {
  assert.equal(k.keyChoice({ key: 'Enter' }, MAP), null);
  assert.equal(k.keyChoice({ key: 'Escape' }, MAP), null);
});
