import { test } from 'node:test';
import assert from 'node:assert/strict';
import { confirmPage, parsePick, pickLinkOk, receivedPage } from '../lib/watchAskPick.ts';

// scripts/watch_ask_lib.py button_url と同じ値（tests/test_watch_ask.py の VECTOR_URL）
const NOW = 1795910400 * 1000;
const env = { WATCH_ASK_ACTION_TOKEN: 'wa-key' };
const URL_ =
  'https://jarvis-dashboard-amber.vercel.app/api/g/wa/wa-0123456789abcdef?b=001&i=test&c=1&l=%E6%8A%BC%E3%81%9B%E3%81%9F&s=612d1f90ec.1796515200';

function fromUrl(u) {
  const url = new URL(u);
  const id = url.pathname.split('/').pop();
  return { id, sp: url.searchParams };
}

test('Python が作ったボタンの URL を照合できる', () => {
  const { id, sp } = fromUrl(URL_);
  const p = parsePick(id, (k) => sp.get(k));
  assert.deepEqual(p, { askId: 'wa-0123456789abcdef', bot: '001', item: 'test', choice: 1, label: '押せた' });
  assert.equal(pickLinkOk(p, sp.get('s'), NOW, env), 'ok');
});

test('選択や言葉を書き換えると拒否・期限切れは expired', () => {
  const { id, sp } = fromUrl(URL_);
  const p = parsePick(id, (k) => sp.get(k));
  assert.equal(pickLinkOk({ ...p, choice: 2 }, sp.get('s'), NOW, env), 'bad');
  assert.equal(pickLinkOk({ ...p, label: '押せない' }, sp.get('s'), NOW, env), 'bad');
  assert.equal(pickLinkOk({ ...p, item: '392' }, sp.get('s'), NOW, env), 'bad');
  assert.equal(pickLinkOk(p, sp.get('s'), NOW + 8 * 86400 * 1000, env), 'expired');
  assert.equal(pickLinkOk(p, sp.get('s').split('.')[0], NOW, env), 'bad'); // 期限なしは受けない
  assert.equal(pickLinkOk(p, sp.get('s'), NOW, {}), 'bad'); // 鍵が無ければ拒否
});

test('形の合わない値は null', () => {
  const ok = { b: '001', i: 'test', c: '1', l: 'x' };
  const g = (o) => (k) => o[k];
  assert.ok(parsePick('wa-0123456789abcdef', g(ok)));
  assert.equal(parsePick('rl-0123456789abcdef', g(ok)), null);
  assert.equal(parsePick('wa-0123456789abcdef', g({ ...ok, c: '5' })), null);
  assert.equal(parsePick('wa-0123456789abcdef', g({ ...ok, b: '大佐' })), null);
  assert.equal(parsePick('wa-0123456789abcdef', g({ ...ok, l: '' })), null);
  assert.equal(parsePick('wa-0123456789abcdef', g({ ...ok, l: 'あ'.repeat(41) })), null);
});

test('ページは言葉をエスケープし、GET は POST を送るだけ', () => {
  const p = { askId: 'wa-0123456789abcdef', bot: '001', item: 'test', choice: 1, label: '<b>x</b>' };
  const html = confirmPage(p, '/api/g/wa/wa-0123456789abcdef', 'tok');
  assert.ok(html.includes('method="post"'));
  assert.ok(!html.includes('<b>x</b>'));
  assert.ok(receivedPage('1 押せた', false).includes('受けました：1 押せた'));
  assert.ok(receivedPage('1 押せた', true).includes('もう受けています'));
});
