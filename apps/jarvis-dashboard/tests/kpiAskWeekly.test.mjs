import { test } from 'node:test';
import assert from 'node:assert/strict';
import { UNMEASURED, weekValue, weekView, worse } from '../lib/kpiAskWeekly.ts';

const row = (week_start, metric, route, o = {}) => ({ week_start, metric, route, is_test: false, state: 'measured', numerator: 1, denominator: 10, value: 0.1, note: null, ...o });
const none = (w, m, r, note) => row(w, m, r, { state: 'unmeasured', numerator: null, denominator: null, value: null, note });
const W0 = '2029-12-29', W1 = '2030-01-05';

test('未計測は 0 と書かない', () => {
  assert.equal(weekValue(undefined), UNMEASURED);
  assert.equal(weekValue(none(W1, 'dup_delivered', 'ledger')), UNMEASURED);
  assert.equal(weekValue(row(W1, 'dup_delivered', 'ledger', { numerator: 0, denominator: 0, value: null })), '0件／0件');
  const v = weekView([none(W1, 'dup_delivered', 'ledger', '台帳に本番の質問がまだ無い')]);
  assert.ok([...v.lines, ...v.guards].every((l) => l.value === UNMEASURED && l.sig === 'none'));
  assert.match(v.lines[0].compare, /前週 未計測・基準値 まだ無い/);
  assert.deepEqual(v.lines[0].routes, ['台帳に本番の質問がまだ無い']);
  assert.equal(weekView([]), null);
  const c = weekView([none(W1, 'ai_msgs_per_question', 'all', 'x'), none(W1, 'ai_msgs_per_question', 'ledger', 'x'), none(W1, 'ai_msgs_per_question', 'ai_hub', 'y')]);
  assert.deepEqual(c.lines[2].routes, ['x', '#ai-hub 未計測（y）']);
});

test('前週比と基準値。増えた物だけ黄', () => {
  const v = weekView([
    row(W0, 'dup_delivered', 'ledger'), row(W1, 'dup_delivered', 'ledger', { numerator: 2, value: 0.2 }),
    row(W0, 'followup_overdue', 'ledger', { numerator: 2, value: 30 }), row(W1, 'followup_overdue', 'ledger', { numerator: 1, value: 40 }),
    row(W1, 'ai_msgs_total', 'orca_mail', { numerator: 700, denominator: null, value: null }),
  ]);
  assert.equal(v.span, '1/5〜1/11');
  assert.deepEqual(v.lines.map((l) => l.sig), ['yellow', 'none', 'none']); // 減っただけでは良好にしない
  assert.equal(weekView([row(W0, 'dup_delivered', 'ledger'), row(W1, 'dup_delivered', 'ledger', { numerator: 0, value: 0 })]).lines[0].sig, 'green');
  assert.match(v.lines[0].compare, /前週 1件／10件（10%）・基準値 1件／10件（10%）（12\/29 の週）/);
  assert.equal(v.lines[1].value, '1件／待ち10件・最長40時間');
  assert.deepEqual(v.lines[2].routes, ['Orca の連絡の全体 700件']);
  assert.equal(worse(row(W1, 'guard_answer_hours', 'ledger', { value: 5 }), row(W0, 'guard_answer_hours', 'ledger', { value: 5 })), false);
});

test('1週空いたら前週と比べない・試しの行は分ける', () => {
  const v = weekView([row('2029-12-22', 'dup_delivered', 'ledger'), row(W1, 'dup_delivered', 'ledger', { numerator: 2, value: 0.2 }), row(W1, 'dup_delivered', 'ledger', { is_test: true, numerator: 9 })]);
  assert.equal(v.lines[0].sig, 'none');
  assert.equal(v.lines[0].value, '2件／10件（20%）');
  assert.deepEqual(v.trial, ['① 本人に届いた重複質問／台帳 9件／10件（10%）']);
});
