import { test } from 'node:test';
import assert from 'node:assert/strict';
import { askBans, askConclusion, askHolder, askItems } from '../lib/kpiAsk.ts';
import { NO_SOURCE } from '../lib/kpiBoards.ts';

const NOW = Date.parse('2030-01-10T12:00:00+09:00');
const at = (h) => new Date(NOW + h * 3600e3).toISOString();
const row = (id, o = {}) => ({ id, theme: 't', target: 'g', qtype: 'q', status: 'asked', holder: 'banto', question_summary: `質問の要旨${id}`, asked_at: at(-3), answer_due_at: at(48), last_followup_at: null, next_followup_at: at(20), hold_until: null, send_open: false, is_test: false, updated_at: at(-1), ...o });
const input = (rows) => ({ rows, labels: { 'theme:t': 'テーマ', 'target:g': '全体', 'qtype:q': '進めてよいか' }, lastMoved: at(-1) });

test('誰が・何を・いつまでに・次にいつ聞くか を1行に出す', () => {
  const [i] = askItems(input([row(1)]), NOW, false);
  assert.deepEqual([i.who, i.title, i.next, i.due.text, i.due.over, i.sig], ['番頭', '質問の要旨1', '次に聞く 1/11 08:00', '回答 1/12 12:00', false, 'green']);
  assert.match(i.detail, /テーマ・全体・進めてよいか・聞いた 1\/10 09:00/);
  assert.equal(askHolder('captain_300'), '300 隊長');
  assert.equal(askHolder('specialist_004'), 'ワムウ');
});

test('期限を過ぎた物が先。フォロー済み・送信中は大佐が確かめる物', () => {
  const rows = [row(1), row(2, { status: 'waiting', next_followup_at: null, last_followup_at: at(-1) }), row(3, { answer_due_at: at(-1) }), row(4, { status: 'sending', asked_at: null, next_followup_at: null }),
    row(5, { status: 'on_hold', hold_until: at(30), answer_due_at: at(-1) }), row(6, { status: 'claimed', asked_at: null, answer_due_at: null })];
  const items = askItems(input(rows), NOW, false);
  assert.deepEqual(items.map((i) => i.id), [3, 2, 4, 1, 5, 6]);
  assert.deepEqual(items.map((i) => i.sig), ['red', 'yellow', 'yellow', 'green', 'none', 'none']);
  assert.equal(items.at(-1).due, null);
  assert.deepEqual(askBans(input(rows), NOW).map((b) => b.value), ['3', '1', '2']);
  assert.match(askConclusion(input(rows), NOW), /6件。うち 1件/);
});

test('保留: 期限の内は「まで」。過ぎた物は「まで」と出さず、結果不明が残る物は大佐が確かめる物に数える', () => {
  const hold = (id, h, send_open) => row(id, { status: 'on_hold', hold_until: at(h), send_open, next_followup_at: null });
  const i = input([hold(1, 30, true), hold(2, -1, true), hold(3, -1, false)]);
  const by = Object.fromEntries(askItems(i, NOW, false).map((x) => [x.id, [x.next, x.sig]]));
  assert.deepEqual(by, { 1: ['保留 1/11 18:00 まで', 'none'], 2: ['保留は終わり・届いたか確かめる', 'yellow'], 3: ['保留は終わり・また聞ける', 'none'] });
  assert.equal(askItems(i, NOW, false)[0].id, 2);
  assert.equal(askBans(i, NOW)[2].value, '1');
});

test('試しの行は数に入れず、分けて出す', () => {
  const i = input([row(1, { is_test: true, answer_due_at: at(-1) })]);
  assert.deepEqual(askBans(i, NOW).map((b) => b.value), ['0', '0', '0']);
  assert.equal(askItems(i, NOW, false).length, 0);
  assert.equal(askItems(i, NOW, true).length, 1);
  assert.match(askConclusion(i, NOW), /ありません。いまは試しの行/);
});

test('読めない時は 0件と言わない', () => {
  assert.ok(askBans(null, NOW).every((b) => b.value === NO_SOURCE && b.sig === 'none'));
  assert.match(askConclusion(null, NOW), /0件ではありません/);
});
