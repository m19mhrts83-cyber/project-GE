import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { BOARDS, boardBans, phoneDigest, turnItems } from '../lib/kpiBoards.ts';

/* 4者協議の締めの分 C4（アイテム592）: iPhone 幅の2枚目からは、件数とリンクだけ。1枚目と Mac は変えない */

const row = (id, o = {}) => ({ id, board: 'judge', title: id, detail: '', value: null, sig: 'red', turn: 'owner', who: '松野さん', due: null, href: null, action: null, ...o });
const ban = (label, href) => ({ label, value: '1', unit: '', sig: 'none', note: null, spark: [], goal: null, href });

test('C4 1枚目（要対応）は今のまま: 件数だけの形にしない', () => {
  assert.deepEqual(phoneDigest('todo', [row('a')], [ban('x', '/mail')], 2), { counts: [], links: [] });
});

test('C4 2枚目から: その枚の松野さんの番と担当の数（赤・黄の内訳）。ほかの枚の行は数えない', () => {
  const items = [row('a'), row('b', { sig: 'yellow' }), row('c', { mark: { kind: 'done', text: '済み' } }), row('t', { turn: 'tantou', who: '大佐', sig: 'yellow' }), row('s', { board: 'stuck' })];
  const d = phoneDigest('judge', items, [], 0);
  assert.deepEqual(d.counts.map((c) => [c.id, c.n, c.sig, c.note]), [['mine', 2, 'red', '赤 1・黄 1'], ['tantou', 1, 'none', '赤 0・黄 1。見るだけでよい']]);
  assert.deepEqual(phoneDigest('stuck', items, [], 0).counts.map((c) => c.n), [1, 0]);
});

test('C4 0件の時は「対応なし」。あとでにして隠している数は、ある時だけ出す', () => {
  const d = phoneDigest('work', [row('a')], [], 0);
  assert.deepEqual(d.counts.map((c) => [c.id, c.n, c.sig, c.note]), [['mine', 0, 'green', '対応なし'], ['tantou', 0, 'none', '対応なし']]);
  assert.deepEqual(phoneDigest('work', [], [], 3).counts.at(-1), { id: 'later', label: 'あとでにした（全部の枚）', n: 3, sig: 'none', note: '明日の朝まで隠している' });
});

test('C4 リンク: 番があれば先頭は入口の判断カード（要対応）。続けて数字の元の画面と全部の数字。同じ先は1回', () => {
  const d = phoneDigest('judge', [row('a'), row('b')], [ban('判断待ちの日数', '/mail'), ban('見直し待ち', '/mail'), ban('判断の量', '/kpi/all#decision-volume'), ban('4つ目', '/x')], 0);
  assert.deepEqual(d.links, [
    { label: '要対応で答える（2件）', href: '/kpi', main: true },
    { label: '判断待ちの日数', href: '/mail', main: false },
    { label: '判断の量', href: '/kpi/all#decision-volume', main: false },
    { label: '全部の数字', href: '/kpi/all', main: false },
  ]);
  // 番が無い時は、主のボタンを出さず、最後に1枚目へ戻る道だけ
  const none = phoneDigest('ai', [], [ban('元なし', null)], 0).links;
  assert.deepEqual(none, [{ label: '全部の数字', href: '/kpi/all', main: false }, { label: '要対応（1枚目）へ戻る', href: '/kpi', main: false }]);
});

test('C4 リンクはアプリの中の道だけ（外の先・// で始まる先は出さない）', () => {
  const d = phoneDigest('stuck', [], [ban('a', 'https://example.com/x'), ban('b', '//evil.example'), ban('c', '/kpi/red')], 0);
  assert.deepEqual(d.links.map((l) => l.href), ['/kpi/red', '/kpi/all', '/kpi']);
});

test('C4 見落としを増やさない: 2枚目からの松野さんの番は、全部1枚目（要対応）にも出ている', () => {
  const cards = [
    { id: 'owner_wait', name: '判断待ち', value: '4日', num: 4, goal: 1, better: 'down', spark: [], state: 'behind', source: 's', definition: 'd' },
    { id: 'backup_health', name: 'バックアップ', value: '50%', num: 50, goal: 100, better: 'up', spark: [], state: 'behind', needsOwner: '未設定', source: 's', definition: 'd' },
  ];
  const items = turnItems(cards, { wait: { n: 5, over3: 2, oldest: 6 } });
  const first = new Set(items.filter((i) => i.turn === 'owner').map((i) => i.id));
  assert.equal(first.size, 2);
  let total = 0;
  // 大家業とお金（estate）は大きな数字だけ、質問（ask）は台帳を見るだけの枚で、松野さんの番の行を持たない
  for (const b of BOARDS.filter((x) => x.id !== 'todo' && x.id !== 'estate' && x.id !== 'ask' && x.id !== 'tokens')) {
    total += phoneDigest(b.id, items, boardBans(b.id, cards, items), 0).counts[0].n;
    for (const i of items.filter((x) => x.board === b.id && x.turn === 'owner')) assert.ok(first.has(i.id));
  }
  assert.equal(total, first.size);
});

test('C4 切り替えは幅だけ: 広い画面では件数の形を出さず、iPhone 幅でだけ中身をたたむ（Mac は変えない）', () => {
  const css = readFileSync(new URL('../app/globals.css', import.meta.url), 'utf8');
  const at = css.indexOf('/* 締めの分 C4');
  assert.ok(at > 0);
  const block = css.slice(at, css.indexOf('/* 直し v2 の 5段目', at));
  assert.match(block, /^\.kb-phone \{ display: none; \}$/m);
  const media = block.slice(block.indexOf('@media (max-width: 700px) {'));
  assert.ok(media.includes('.kb-wide { display: none; }') && media.includes('.kb-phone { display: grid;'));
  // 幅の外（広い画面）には .kb-wide の決まりを書かない。指で使う広い画面（iPad）も変えない
  assert.equal(block.slice(0, block.indexOf('@media')).includes('.kb-wide'), false);
  assert.equal(block.includes('pointer: coarse'), false);
  // ほかの場所にも .kb-wide を消す決まりは無い
  assert.equal(css.split('.kb-wide').length - 1, 1);
});

test('C4 1枚目（要対応）の側には、件数の形もたたむ枠も置かない', () => {
  const page = readFileSync(new URL('../app/kpi/page.tsx', import.meta.url), 'utf8');
  const todo = page.slice(page.indexOf('{board.id === "todo" ? ('), page.indexOf('{/* iPhone 幅では'));
  assert.ok(todo.length > 200);
  assert.equal(todo.includes('kb-wide') || todo.includes('PhoneDigestCard'), false);
});
