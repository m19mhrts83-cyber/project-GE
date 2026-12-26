import { test } from 'node:test';
import assert from 'node:assert/strict';
import { askBans, askConclusion, askHolder, askItems } from '../lib/kpiAsk.ts';
import { NO_SOURCE } from '../lib/kpiBoards.ts';

const NOW = Date.parse('2030-01-10T12:00:00+09:00');
const at = (h) => new Date(NOW + h * 3600e3).toISOString();
const row = (id, o = {}) => ({ id, theme: 't', target: 'g', qtype: 'q', status: 'asked', holder: 'banto', question_summary: `質問の要旨${id}`, asked_at: at(-3), answer_due_at: at(48), last_followup_at: null, next_followup_at: at(20), hold_until: null, is_test: false, updated_at: at(-1), ...o });
const input = (rows) => ({ rows, labels: { 'theme:t': 'テーマ', 'target:g': '全体', 'qtype:q': '進めてよいか' }, lastMoved: at(-1) });

test('誰が・何を・いつまでに・次にいつ聞くか を1行に出す', () => {
  const [i] = askItems(input([row(1)]), NOW, false);
  assert.deepEqual([i.who, i.title, i.next, i.due.text, i.due.over, i.sig], ['番頭', '質問の要旨1', '次に聞く 1/11 08:00', '回答 1/12 12:00', false, 'green']);
  assert.match(i.detail, /テーマ・全体・進めてよいか・聞いた 1\/10 09:00/);
  assert.equal(askHolder('captain_300'), '300 隊長');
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
