import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { loadLib } from './load.mjs';

const nav = loadLib('nav');
const tone = loadLib('decideTone');

test('上部タブは4つ', () => {
  assert.equal(nav.NAV_TABS.length, 4);
});

test('今の場所: 画面ごとにタブと画面が1つに決まる', () => {
  const at = (p, q = '') => {
    const s = nav.navState(p, q);
    return `${s.tab}/${s.page?.key ?? '-'}`;
  };
  assert.equal(at('/'), 'home/hub');
  assert.equal(at('/desk', 'surface=triage'), 'desk/desk');
  assert.equal(at('/desk', 'surface=triage&view=left'), 'left/left');
  assert.equal(at('/312', 'tab=misses'), 'desk/312');
  assert.equal(at('/313/bulk'), 'left/313');
  assert.equal(at('/drafts/abc'), 'desk/drafts');
  assert.equal(at('/deals'), 'desk/deals');
  assert.equal(at('/week'), 'week/week');
  assert.equal(at('/rules'), 'week/rules');
  assert.equal(at('/review'), 'week/review');
  assert.equal(at('/zaim'), 'home/zaim');
  // 知らない画面でもタブは1つ光る
  assert.equal(at('/unknown'), 'home/-');
});

test('全部の画面がどこかのタブに載っている（app/ の page と突き合わせ）', () => {
  const pages = ['/', '/all', '/deals', '/desk', '/drafts', '/misses', '/review', '/rules', '/slides', '/uiux', '/week', '/zaim', '/312', '/313'];
  for (const p of pages) assert.ok(nav.navState(p, '').page, p);
  assert.equal(nav.navHidden('/login'), true);
  assert.equal(nav.navHidden('/'), false);
});

test('判断の色: 名前が違っても意味は同じ色', () => {
  for (const a of ['take', 'todo', 'done', 'close', 'good', 'accept', 'pick:2']) assert.equal(tone.decideTone(a), 'take', a);
  assert.equal(tone.decideTone('skip'), 'skip');
  for (const a of ['hold', 'hesitate', 'hesitated', 'later', 'keep', 'reschedule']) assert.equal(tone.decideTone(a), 'hold', a);
  for (const a of ['wrong', 'reject', 'drop']) assert.equal(tone.decideTone(a), 'wrong', a);
  assert.equal(tone.decideTone('once'), 'once');
  assert.equal(tone.decideTone('unknown'), null);
  assert.equal(tone.decideClass('todo'), 'd-take');
  assert.equal(tone.decideClass(''), '');
});

test('文字サイズは5段のトークンだけ（px の直書きを増やさない）', () => {
  const css = readFileSync(new URL('../app/globals.css', import.meta.url), 'utf8');
  const raw = css.match(/font-size:\s*[\d.]+px/g) || [];
  assert.deepEqual(raw, []);
  const used = new Set((css.match(/font-size:\s*var\(--fs-[a-z]+\)/g) || []).map((x) => x.replace(/\s/g, '')));
  assert.ok(used.size <= 5, [...used].join(','));
  // 判断の色はトークン経由（ボタンの旧い直書き色が戻っていない）
  assert.ok(!/\.vbtn\.skip \{ --c: #/.test(css));
});
