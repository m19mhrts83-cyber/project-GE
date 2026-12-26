import { test } from 'node:test';
import assert from 'node:assert/strict';
import { coverageViews, fmtTok, pctByContract, perDayChange, tiedShare, tokensBans, tokensConclusion, unitViews, weekSeries } from '../lib/kpiTokens.ts';

import { NO_SOURCE } from '../lib/kpiBoards.ts';

const wk = (week_start, o = {}) => ({ week_start, provider: 'claude_code', contract: 'claude_max', model: 'claude-opus-5-5', lane: 'worker', requests: 10, sub_requests: 0, input_new: 1, cache_write: 10, cache_read: 100, output: 5, days: 7, weight: 700, ...o });
const unit = (unit_id, weight, o = {}) => ({ contract: 'claude_max', provider: 'claude_code', unit_kind: 'item', unit_id, unit_label: `アイテム${unit_id}`, bot: '000', lane: 'worker', top_model: 'claude-opus-5-5', models: 1, requests: 3, sub_requests: 0, input_new: 1, cache_write: 2, cache_read: 3, output: 4, weight, ...o });
const COV = [
  { agent: '番頭さん（Muse）', contract: 'muse', measure: 'unavailable', link: '取れない', note: '' },
  { agent: 'Cursor（ジャービス）', contract: 'cursor', measure: 'pct_only', link: '不可', note: '' },
  { agent: 'Claude Code（ボット）', contract: 'claude_max', measure: 'measured', link: '作業場所', note: '' },
];
const input = (o = {}) => ({
  weekly: [wk('2026-12-14'), wk('2026-12-14', { lane: 'bot_chat', weight: 700 }), wk('2026-12-21', { days: 3, weight: 900 }), wk('2026-12-21', { lane: 'automation', days: 3, weight: 300 }), wk('2026-12-21', { lane: 'bot_chat', days: 3, weight: 300 }), wk('2026-12-21', { provider: 'codex', contract: 'chatgpt_plus', days: 2, weight: 50 })],
  top: { claude_code: [unit('570', 900)], codex: [] },
  topWeek: { claude_code: [unit('000', 950, { unit_kind: 'bot', unit_label: '000 大佐（ふだんの会話）' }), unit('570', 900)], codex: [] },
  meta: { generated_at: '2026-12-26T09:00:00+09:00', since: '2026-12-13', until: '2026-12-26', coverage: COV, notes: [] },
  pct: { claude_max: '週枠 33%', cursor: '月枠 84%' },
  ...o,
});

test('数の縮め方: 億・万・そのまま。値が無いのは —', () => {
  assert.equal(fmtTok(717_900_000), '7.2億');
  assert.equal(fmtTok(2_223_000), '222万');
  assert.equal(fmtTok(12_345), '1.2万');
  assert.equal(fmtTok(980), '980');
  assert.equal(fmtTok(null), '—');
});

test('週次は契約ごと（Codex は Claude と混ぜない）。前週比は1日あたりで比べる', () => {
  const s = weekSeries(input().weekly, 'claude_code');
  assert.deepEqual(s.map((w) => [w.week, w.weight, w.days]), [['2026-12-14', 1400, 7], ['2026-12-21', 1500, 3]]);
  assert.equal(s[1].lanes[0].lane, 'worker');
  assert.equal(Math.round(perDayChange(s) * 100), 150); // 200/日 → 500/日
  assert.deepEqual(weekSeries(input().weekly, 'codex').map((w) => w.weight), [50]);
  assert.equal(Math.round(tiedShare(input().weekly, 'claude_code') * 100), 80);
});

test('札3つ。良し悪しの線は決めていないので色は付けない', () => {
  const b = tokensBans(input());
  assert.deepEqual(b.map((x) => x.value), ['1,500', '50', '80']);
  assert.ok(b.every((x) => x.sig === 'none'));
  assert.match(b[0].note, /12\/21の週・3日分・1日あたり前週比 \+150%/);
});

test('読めない時・記録が無い時は 0 と言わない', () => {
  assert.ok(tokensBans(null).every((x) => x.value === NO_SOURCE));
  assert.match(tokensConclusion(null), /0 ではありません/);
  const empty = tokensBans(input({ weekly: [] }));
  assert.ok(empty.every((x) => x.value === NO_SOURCE));
});

test('タスク別: 多い順、結びついていない物（ボットの会話）は印で分かる。結論の「仕事では」は結びついた物の1位', () => {
  const v = unitViews(input().topWeek.claude_code);
  assert.deepEqual(v.map((u) => [u.title, u.tied]), [['000 大佐（ふだんの会話）', false], ['アイテム570', true]]);
  assert.match(v[1].detail, /新規 1・書込 2・読 3・出力 4/);
  assert.match(tokensConclusion(input()), /仕事（アイテム・定時）では「アイテム570」/);
  assert.match(tokensConclusion(input()), /Cursor・番頭さんは実測できない/);
});

test('区分の表: 実測 → 枠%だけ → 取れない。枠%は読めた契約だけ（取れない物は null で 0% にしない）', () => {
  const c = coverageViews(input());
  assert.deepEqual(c.map((x) => [x.label, x.pct]), [['実測', '週枠 33%'], ['枠%だけ', '月枠 84%'], ['取れない', null]]);
});

test('枠のいま: ai_usage_now の行を契約に寄せる。古い値は「古い」', () => {
  const now = Date.parse('2026-12-26T09:00:00Z');
  const raw = JSON.stringify({ generated_at: '', verdicts: [], history: {}, rows: [
    { agent: 'claude', agent_label: 'Claude', window: 'weekly', label: '週枠', used_percent: 33.4, resets_at: null, observed_at: '2026-12-26T08:58:00Z' },
    { agent: 'codex', agent_label: 'Codex', window: 'weekly', label: '週枠', used_percent: 12, resets_at: null, observed_at: '2026-12-25T00:00:00Z' },
    { agent: 'cursor', agent_label: 'Cursor', window: 'monthly', label: '月枠', used_percent: null, resets_at: null, observed_at: null },
  ] });
  const p = pctByContract(raw, now, { value: 41, recorded_at: '2026-12-26' });
  assert.deepEqual(p, { claude_max: '週枠 33%', chatgpt: '週枠 12%（古い）', grok: '週枠 41%（12/26）' });
  assert.deepEqual(pctByContract(null, now, null), {});
});
