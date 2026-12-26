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
  assert.deepEqual(c.lines[2].routes, ['x']);
  assert.deepEqual(c.unread, [{ route: '台帳', why: ['③ 連絡: x'] }, { route: '#ai-hub', why: ['③ 連絡: y'] }]);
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

test('合図で見つかった重複と未計測は別の欄。未計測を 0 と書かない', () => {
  const sig = (w, route, n, un) => [row(w, 'dup_signal', route, { state: 'partial', numerator: n, denominator: null, value: null, note: '合図の分だけ' }),
    typeof un === 'string' ? none(w, 'dup_signal_unlogged', route, un) : row(w, 'dup_signal_unlogged', route, { state: 'partial', numerator: un, denominator: n, value: null, note: '合図の分だけ' })];
  const dm = [none(W1, 'dup_signal', 'watch_dm', '権限なし'), none(W1, 'dup_signal_unlogged', 'watch_dm', '権限なし')];
  const v = weekView([...sig(W0, 'all', 1, 1), ...sig(W1, 'all', 3, 2), ...sig(W1, 'slack_channel', 3, 2), ...dm, none(W1, 'dup_delivered', 'direct_chat', '口が無い')]);
  assert.equal(v.signal.value, '3件');
  assert.equal(v.signal.compare, '前週 1件（うち台帳に記録なし 1件）');
  assert.equal(v.signal.sig, 'yellow');
  assert.deepEqual(v.signal.routes, ['うち台帳に記録なし（決まりの漏れ） 2件', '合図の分だけ', 'Slack の公開チャンネル 3件（うち台帳に記録なし 2件）']);
  assert.deepEqual(v.unread, [{ route: '判断を聞くDM', why: ['合図: 権限なし'] }, { route: '各AIとの直接の会話', why: ['① 重複: 口が無い'] }]);
  assert.ok(!JSON.stringify(v.lines).includes('口が無い'));
  // 台帳が試しの間は「記録なし」を数えない。0件でも緑にしない
  const z = weekView(sig(W1, 'all', 0, '本番の質問がまだ無い')).signal;
  assert.deepEqual([z.value, z.sig], ['0件', 'none']);
  assert.equal(z.routes[0], 'うち台帳に記録なし（決まりの漏れ） 未計測（本番の質問がまだ無い）');
  assert.equal(weekView([row(W1, 'dup_delivered', 'ledger')]).signal.value, UNMEASURED);
});

test('聞く前の照会: 候補が取れない種類は未計測、候補0は対象なし、事後登録は別', () => {
  const p = (m, route, n, d = null, v = null) => row(W1, m, route, { state: 'partial', numerator: n, denominator: d, value: v, note: '断り' });
  const runs = weekView([
    p('run_candidates', 'morning_brief', 4), p('run_looked', 'morning_brief', 3, 4, 0.75), p('run_sent', 'morning_brief', 1), p('run_matched', 'morning_brief', 1, 1, 1), p('run_late', 'morning_brief', 0),
    p('run_candidates', 'scheduled', 0), p('run_looked', 'scheduled', 0, 0),
    none(W1, 'run_candidates', 'patrol', '一覧なし'), p('run_looked', 'patrol', 2), none(W1, 'run_sent', 'patrol', '台帳なし'), p('run_late', 'patrol', 1),
  ]).runs;
  assert.deepEqual(runs.map((r) => [r.id, r.value]), [['morning_brief', '75%'], ['patrol', UNMEASURED], ['scheduled', '対象なし']]);
  assert.equal(runs[0].detail, '候補 4件・送信前の照会 3件・実際の送信 1件・台帳の送信記録と一致 1件');
  assert.equal(runs[1].detail, '候補 未計測・送信前の照会 2件・実際の送信 未計測・台帳の送信記録と一致 未計測');
  assert.equal(runs[1].late, '急ぎの事後登録 1件');
  assert.deepEqual(runs[1].notes, ['一覧なし', '断り', '台帳なし']);
  assert.match(runs[2].detail, /候補 対象なし/);
  assert.deepEqual(weekView([row(W1, 'dup_delivered', 'ledger')]).runs, []);
});
