import { test } from 'node:test';
import assert from 'node:assert/strict';
import {
  sortCards, weekStartJst, lastWeeks, deltaText, decisionWho, decisionWeekly, promotedCount, paceWeekly,
  scheduleHealth, monthlyCf, parseZaimKpi, zaimState, weeklyLast, valueDaysAgo, splitGraduated, diaryDays, projectEta,
} from '../lib/kpi.ts';

const NOW = Date.parse('2026-12-08T12:00:00+09:00'); // 火曜

const card = (id, state) => ({ id, name: id, value: '', target: '', state, delta: null, spark: [], freshness: '', source: '', definition: '' });

test('目標未達を上に、未接続は下に', () => {
  const out = sortCards([card('a', 'ok'), card('b', 'unconnected'), card('c', 'behind'), card('d', 'draft'), card('e', 'behind')]);
  assert.deepEqual(out.map((c) => c.id), ['c', 'e', 'a', 'd', 'b']);
});

test('週は JST の月曜始まり', () => {
  assert.equal(weekStartJst(NOW), '2026-12-07');
  assert.equal(weekStartJst(Date.parse('2026-12-06T23:30:00+09:00')), '2026-11-30');
  assert.deepEqual(lastWeeks(NOW, 3), ['2026-11-23', '2026-11-30', '2026-12-07']);
});

test('前週比の文字', () => {
  assert.equal(deltaText(5, 3), '+2');
  assert.equal(deltaText(3, 5, 'pt'), '−2pt');
  assert.equal(deltaText(1, 1), '±0');
  assert.equal(deltaText(null, 1), null);
});

test('判断ログの松野さん／ボットの分け方', () => {
  assert.equal(decisionWho({ decided_at: '', by: 'bot' }), 'bot');
  assert.equal(decisionWho({ decided_at: '', sd: 'script_todoist_cleanup' }), 'bot');
  assert.equal(decisionWho({ decided_at: '', psrc: 'owner', source: 'script' }), 'owner');
  assert.equal(decisionWho({ decided_at: '', source: 'slack' }), 'owner');
  assert.equal(decisionWho({ decided_at: '', source: 'script' }), 'other');
  const w = decisionWeekly(
    [
      { decided_at: '2026-12-01T10:00:00+09:00', psrc: 'owner' },
      { decided_at: '2026-12-02T10:00:00+09:00', by: 'bot' },
      { decided_at: '2026-12-03T10:00:00+09:00', by: 'bot' },
      { decided_at: '2026-12-08T10:00:00+09:00', psrc: 'owner' },
    ],
    ['2026-11-30', '2026-12-07'],
  );
  assert.deepEqual(w.owner, [1, 1]);
  assert.deepEqual(w.bot, [2, 0]);
  assert.deepEqual(w.share, [67, 0]);
});

test('社員づくり: 格上げは運用確認・運用へ上がった物だけ', () => {
  const w = { week_start: '2026-11-30', week_end: '2026-12-06', counts: { created: 2 }, changes: [
    { kind: 'up', to: '運用確認' }, { kind: 'up', to: '製作中' }, { kind: 'up', to: '運用' }, { kind: 'created', to: '設計中' },
  ] };
  assert.equal(promotedCount(w), 2);
  const p = paceWeekly([w, { ...w, week_start: '2026-11-23', counts: { created: 0 }, changes: [] }]);
  assert.deepEqual(p.map((x) => x.week), ['2026-11-23', '2026-11-30']);
});

test('定時実行: 予定がある社員だけ・走りすぎは予定で頭打ち', () => {
  const h = scheduleHealth([
    { recorded_at: '2026-12-05', entity: '1', payload: { expected: 7, runs: 10, fail: 1 } },
    { recorded_at: '2026-12-05', entity: '2', payload: { expected: 3, runs: 0, fail: 0 } },
    { recorded_at: '2026-12-05', entity: '3', payload: { runs: 5 } },
  ]);
  assert.equal(h.length, 1);
  assert.deepEqual({ exp: h[0].exp, ran: h[0].ran, fail: h[0].fail, missed: h[0].missed, rate: h[0].rate }, { exp: 10, ran: 7, fail: 1, missed: 1, rate: 70 });
});

test('月 CF: 今月は外し、法人＋個人を足す', () => {
  const m = monthlyCf([
    { recorded_at: '2026-11-01', entity: 'corporate', value: 10 },
    { recorded_at: '2026-11-01', entity: 'personal', value: 5 },
    { recorded_at: '2026-12-01', entity: 'corporate', value: 99 },
    { recorded_at: '2026-10-01', entity: 'corporate', value: 7 },
  ], NOW);
  assert.deepEqual(m, [{ ym: '2026-10', sum: 7, complete: false }, { ym: '2026-11', sum: 15, complete: true }]);
});

test('Zaim KPI の読み取りと推移', () => {
  assert.equal(parseZaimKpi('xx'), null);
  assert.equal(parseZaimKpi('{}'), null);
  const z = parseZaimKpi(JSON.stringify({ generated_at: 'x', kpi: { ok_ratio: 100 } }));
  assert.deepEqual(z.accounts, []);
  assert.deepEqual(z.top_stopped, []);
  assert.equal(zaimState(null), 'unconnected');
  assert.equal(zaimState({ ok_ratio: 100, stopped: 0, needs_decision: 0 }), 'ok');
  assert.equal(zaimState({ ok_ratio: 100, stopped: 0, needs_decision: 2 }), 'behind');
  assert.equal(zaimState({ ok_ratio: 62.5, stopped: 6, needs_decision: 9 }), 'behind');
  const pts = [{ day: '2026-11-25', value: 90 }, { day: '2026-12-01', value: 95 }, { day: '2026-12-02', value: 100 }, { day: '2026-12-08', value: 100 }];
  assert.deepEqual(weeklyLast(pts, ['2026-11-23', '2026-11-30', '2026-12-07']), [90, 100, 100]);
  assert.equal(valueDaysAgo(pts, NOW, 7), 95);
});

test('卒業した KPI は上の並びから外れる', () => {
  const { active, graduated } = splitGraduated([card('a', 'ok'), card('b', 'ok')], { b: '2026-12-31' });
  assert.deepEqual(active.map((c) => c.id), ['a']);
  assert.equal(graduated[0].graduatedOn, '2026-12-31');
});

test('デイリーログ: 日ごとの最新の点検、行が無い日は null', () => {
  const d = diaryDays([
    { check_date: '2026-12-07', check_name: 'diary:2026-12-05:mac', status: 'miss', created_at: '1' },
    { check_date: '2026-12-08', check_name: 'diary:2026-12-05:mac', status: 'ok', created_at: '2' },
    { check_date: '2026-12-08', check_name: 'diary:2026-12-05:drive', status: 'escalated' },
    { check_date: '2026-12-08', check_name: 'owner_decisions:summary', status: 'ok' },
  ], NOW, 4);
  assert.deepEqual(d, [
    { day: '2026-12-04', mac: null, drive: null },
    { day: '2026-12-05', mac: 'ok', drive: 'miss' },
    { day: '2026-12-06', mac: null, drive: null },
    { day: '2026-12-07', mac: null, drive: null },
  ]);
});

test('プロジェクトの完了見込み', () => {
  assert.match(projectEta({ remaining: 0, done_14d: 0, anchor_status: 'in_progress' }, NOW), /項目がまだ無い/);
  assert.match(projectEta({ remaining: 4, done_14d: 0, anchor_status: 'in_progress' }, NOW), /見込みなし/);
  assert.equal(projectEta({ remaining: 2, done_14d: 2, anchor_status: 'in_progress' }, NOW), '12/22 ごろ（ここ14日のペース）');
  assert.equal(projectEta({ remaining: 2, done_14d: 2, anchor_status: 'done' }, NOW), '完了');
});
