import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import {
  sortCards, weekStartJst, lastWeeks, deltaText, decisionWho, decisionWeekly, promotedCount, paceWeekly,
  scheduleHealth, monthlyCf, rentalAverages, parseZaimKpi, zaimState, zaimSnapshotOld, kpiSignal as signalOf, weeklyLast, valueDaysAgo, splitGraduated, diaryDays, projectEta,
  judgeChange, worseningStreak, achievement, deltaInfo, kpiSignal, sortBySignal,
  deltaLine, diaryScore, diaryAverage, parsePortabilityKpi, splitLowered, GRADUATED,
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
  assert.equal(decisionWho({ decided_at: '', source: 'script', sd: 'owner' }), 'owner'); // Orca アイテム等での松野さんの答え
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

test('月 CF: 賃貸だけ（家賃 − 賃貸の経費）を法人＋個人で足す・今月は外す', () => {
  const r = (recorded_at, entity, metric, value) => ({ recorded_at, entity, metric, value });
  const m = monthlyCf([
    r('2026-11-01', 'corporate', 'rent_income', 10),
    r('2026-11-01', 'corporate', 'rental_expense', 4),
    r('2026-11-01', 'personal', 'rent_income', 5),
    r('2026-11-01', 'personal', 'rental_expense', 7),
    r('2026-12-01', 'corporate', 'rent_income', 99),
    r('2026-10-01', 'corporate', 'rent_income', 7),
  ], NOW);
  assert.deepEqual(m, [
    { ym: '2026-10', sum: 7, corporate: 7, personal: null, complete: false },
    { ym: '2026-11', sum: 4, corporate: 6, personal: -2, complete: true },
  ]);
});

test('月 CF: 家計込みの手残り・賃貸以外の修繕・自宅の行は足さない', () => {
  const base = [
    { recorded_at: '2026-11-01', entity: 'personal', metric: 'rent_income', value: 5 },
    { recorded_at: '2026-11-01', entity: 'personal', metric: 'rental_expense', value: 2 },
  ];
  const noise = ['cashflow', 'income_total', 'expense_total', 'repair_expense'].map((metric) => ({ recorded_at: '2026-11-01', entity: 'personal', metric, value: 1000 }));
  const home = { recorded_at: '2026-11-01', entity: 'home', metric: 'rent_income', value: 1000 };
  assert.deepEqual(monthlyCf([...base, ...noise, home], NOW), monthlyCf(base, NOW));
  assert.equal(monthlyCf(noise, NOW).length, 0);
});

test('月 CF の平均: 済んだ月の最大12か月・記録がそろわない月は入れない・単月を添える', () => {
  const month = (ym, net) => ['corporate', 'personal'].flatMap((entity) => [
    { recorded_at: `${ym}-01`, entity, metric: 'rent_income', value: 100 + net / 2 },
    { recorded_at: `${ym}-01`, entity, metric: 'rental_expense', value: 100 },
  ]);
  const yms = Array.from({ length: 13 }, (_, i) => new Date(Date.UTC(2025, 10 + i, 1)).toISOString().slice(0, 7)); // 2025-11〜2026-11
  const rows = yms.flatMap((ym, i) => month(ym, i === 0 ? 1200 : i === 8 ? -240 : 24));
  const a = rentalAverages([...rows, ...month('2026-12', 9999)], NOW);
  assert.deepEqual(a.at(-1), { ym: '2026-11', from: '2025-12', months: 12, avg: 2, single: 24 });
  assert.equal(a.at(-2).months, 12);
  const onlyRent = { recorded_at: '2026-10-01', entity: 'personal', metric: 'rent_income', value: 900 };
  assert.deepEqual(rentalAverages([onlyRent, ...month('2026-11', 24)], NOW).map((x) => [x.ym, x.avg, x.months]), [['2026-11', 24, 1]]);
  assert.deepEqual(rentalAverages([], NOW), []);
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

test('デイリーログ: 既知の欠け（known）は欠けに数えない', () => {
  const d = diaryDays([{ check_date: '2026-12-08', check_name: 'diary:2026-12-05:mac', status: 'known' }], NOW, 4);
  assert.equal(d[1].mac, null);
});

test('プロジェクトの完了見込み', () => {
  assert.match(projectEta({ remaining: 0, done_14d: 0, anchor_status: 'in_progress' }, NOW), /項目がまだ無い/);
  assert.match(projectEta({ remaining: 4, done_14d: 0, anchor_status: 'in_progress' }, NOW), /見込みなし/);
  assert.equal(projectEta({ remaining: 2, done_14d: 2, anchor_status: 'in_progress' }, NOW), '12/22 ごろ（ここ14日のペース）');
  assert.equal(projectEta({ remaining: 2, done_14d: 2, anchor_status: 'done' }, NOW), '完了');
});

/* ---- アイテム376: 一目で分かる表示 ---- */

test('良し悪しの向き: 減るのが良い物は減ると良くなった', () => {
  assert.equal(judgeChange(5, 3, 'up'), 1);
  assert.equal(judgeChange(5, 3, 'down'), -1);
  assert.equal(judgeChange(3, 3, 'down'), 0);
  assert.equal(judgeChange(3, null, 'up'), null);
  assert.equal(judgeChange(3, 2, undefined), null);
});

test('悪化の連続は直近から数え、欠けは飛ばす', () => {
  assert.equal(worseningStreak([90, 80, null, 70], 'up'), 2);
  assert.equal(worseningStreak([60, 80, 70], 'up'), 1);
  assert.equal(worseningStreak([3, 2, 1], 'down'), 0);
  assert.equal(worseningStreak([58], 'up'), 0);
});

test('達成度: 増える物は今÷目標、減る物は目標÷今、目標0の減る物は割合にしない', () => {
  assert.equal(achievement(58, 80, 'up'), 73);
  assert.equal(achievement(120, 100, 'up'), 120);
  assert.equal(achievement(4, 2, 'down'), 50);
  assert.equal(achievement(3, 0, 'down'), null);
  assert.equal(achievement(0, 0, 'down'), 100);
  assert.equal(achievement(null, 80, 'up'), null);
});

test('前回比: % は pt、向きの矢印と良し悪し', () => {
  assert.deepEqual(deltaInfo({ num: 61, prev: 58, unit: '%', better: 'up' }), { text: '+3pt', arrow: '↑', judge: 1 });
  assert.deepEqual(deltaInfo({ num: 2, prev: 5, unit: '件', better: 'down' }), { text: '−3件', arrow: '↓', judge: 1 });
  assert.deepEqual(deltaInfo({ num: 5, prev: 5, unit: '点', better: 'up' }), { text: '±0点', arrow: '→', judge: 0 });
  assert.equal(deltaInfo({ num: 5, prev: null, unit: '点' }), null);
});

test('印: 未接続は⚪、判断待ちは🔴、目標割れは🟡、悪化続きの目標割れは🔴、達成は🟢', () => {
  const base = { ...card('x', 'ok'), better: 'up', goal: 80 };
  assert.equal(kpiSignal({ ...base, state: 'unconnected' }), 'none');
  assert.equal(kpiSignal({ ...base, state: 'preparing' }), 'none');
  assert.equal(kpiSignal({ ...base, state: 'behind', num: 58, spark: [58], needsOwner: '要判断 1件' }), 'red');
  assert.equal(kpiSignal({ ...base, state: 'behind', num: 58, spark: [58] }), 'yellow');
  assert.equal(kpiSignal({ ...base, state: 'behind', num: 50, spark: [70, 60, 50] }), 'red');
  assert.equal(kpiSignal({ ...base, state: 'behind', num: 30, spark: [30] }), 'red');
  assert.equal(kpiSignal({ ...base, state: 'ok', num: 85, spark: [80, 85] }), 'green');
  assert.equal(kpiSignal({ ...base, state: 'ok', num: 85, spark: [95, 90, 85] }), 'yellow');
  // 数字は目標どおりでも、あわせて見る条件が崩れていれば 🟡（目標割れとは書かない）
  assert.equal(kpiSignal({ ...base, state: 'ok', num: 100, goal: 100, spark: [100], issue: '0件の入口 3つ' }), 'yellow');
  assert.equal(kpiSignal({ ...base, state: 'draft', goal: null, num: 40, spark: [40] }), 'none');
  assert.equal(kpiSignal({ ...base, state: 'draft', goal: null, num: 40, spark: [60, 50, 40] }), 'yellow');
});

test('並びは 🔴→🟡→🟢→⚪、同じ印の中は元の順', () => {
  const out = sortBySignal([
    card('a', 'ok'),
    card('b', 'unconnected'),
    { ...card('c', 'behind'), num: 70, goal: 80, better: 'up' },
    { ...card('d', 'behind'), num: 10, goal: 80, better: 'up' },
    { ...card('e', 'behind'), num: 75, goal: 80, better: 'up' },
  ]);
  assert.deepEqual(out.map((c) => [c.id, c.signal]), [['d', 'red'], ['c', 'yellow'], ['e', 'yellow'], ['a', 'green'], ['b', 'none']]);
});

test('仕事の流れ: 週にそろえ、無い週は null・アウト≧インで判定', async () => {
  const { flowSeries, flowOut, flowMet, flowJudgeWeek } = await import('../lib/kpi.ts');
  const rows = [
    { recorded_at: '2026-11-30', payload: { in: 5, out_done: 3, out_canceled: 1, open_end: 10, partial: false, open_method: 'reconstructed' } },
    { recorded_at: '2026-12-07', payload: { in: 2, out_done: 4, out_canceled: null, open_end: 8, partial: true, open_method: 'observed' } },
    { recorded_at: '2026-11-23', payload: { broken: true } },
  ];
  const s = flowSeries(rows, ['2026-11-23', '2026-11-30', '2026-12-07']);
  assert.equal(s[0], null);
  assert.equal(flowOut(s[1]), 4);
  assert.equal(flowOut(s[2]), 4);
  assert.equal(flowMet(s[1]), false);
  assert.equal(flowMet(s[2]), true);
  assert.equal(flowMet(null), null);
  assert.equal(flowJudgeWeek(s).week_start, '2026-11-30');
});

/* ---- 12/10 見せ方の直し ---- */

test('前の値が無いカードは前週比の行を出さない。値がたまれば出る', () => {
  assert.equal(deltaLine({ num: 4, unit: '件', better: 'down' }), null);
  assert.equal(deltaLine({ num: 4, prev: null, unit: '件' }), null);
  assert.deepEqual(deltaLine({ num: 4, prev: 6, unit: '件', better: 'down' }), { text: '（前週比 −2件 ↓）', judge: 1 });
  assert.equal(deltaLine({ num: 81, prev: 69, unit: '点', better: 'up', deltaLabel: '前回比' }).text, '（前回比 +12点 ↑）');
});

test('画面に「前の値なし」の文字を置かない', () => {
  const src = readFileSync(new URL('../app/kpi/all/page.tsx', import.meta.url), 'utf8');
  assert.doesNotMatch(src, /の値なし）|前の値なし|前週の値なし/);
});

test('デイリーログ: 大きな数字は推移の線（日ごとの点）の平均', () => {
  const days = [
    { day: '1', mac: 'ok', drive: 'ok' },
    { day: '2', mac: 'ok', drive: 'miss' },
    { day: '3', mac: 'miss', drive: 'miss' },
    { day: '4', mac: 'ok', drive: null }, // 既知の欠けは欠けに数えない
    { day: '5', mac: null, drive: null }, // ログ無しの日は平均に入れない
  ];
  assert.deepEqual(days.map(diaryScore), [100, 50, 0, 100, null]);
  assert.equal(diaryAverage(days), 63);
  assert.equal(diaryAverage([days[4]]), null);
});

test('人に渡せる作りの写しを読む（値は無く、足りない所は既定値）', () => {
  assert.equal(parsePortabilityKpi(null), null);
  assert.equal(parsePortabilityKpi('{"x":1}'), null);
  const p = parsePortabilityKpi(JSON.stringify({ generated_at: '2026-12-12T07:00:00+09:00', score: 54.3, A_hardcoded: 10, files_total: 3 }));
  assert.equal(p.score, 54.3);
  assert.deepEqual(p.top_files, []);
  assert.deepEqual(p.unmeasured, []);
  assert.equal(p.C.used, 0);
});

test('下の段へ下げた KPI は上の並びから外れ、取りこぼし率は卒業', () => {
  const { upper, lowered } = splitLowered([card('a', 'ok'), card('b', 'ok')], { b: '理由' });
  assert.deepEqual(upper.map((c) => c.id), ['a']);
  assert.equal(lowered[0].loweredWhy, '理由');
  assert.ok(GRADUATED.decision_capture);
});

test('Zaim: 写しが5日より古い・無い時は一言を返す', () => {
  const now = Date.parse('2026-12-26T11:00:00+09:00');
  assert.equal(zaimSnapshotOld('2026-12-22T09:00:00+0900', now), null);
  assert.match(zaimSnapshotOld('2026-12-18T09:01:39+0900', now), /写しが古い（12\/18・8日前）/);
  assert.match(zaimSnapshotOld(null, now), /写しが無い/);
});

test('動きを良し悪しに使えないカードは、悪化が続いても色を付けない', () => {
  const c = { state: 'draft', better: 'up', spark: [25, 20, 0], num: 0 };
  assert.equal(signalOf(c), 'yellow');
  assert.equal(signalOf({ ...c, noTrend: true }), 'none');
  const z = { state: 'behind', better: 'up', spark: [91.4, 88.6, 73.5], num: 73.5, goal: 100 };
  assert.equal(signalOf(z), 'red');
  assert.equal(signalOf({ ...z, noTrend: true }), 'yellow');
});
