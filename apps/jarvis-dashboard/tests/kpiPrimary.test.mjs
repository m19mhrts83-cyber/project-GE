import { test } from 'node:test';
import assert from 'node:assert/strict';
import { PRIMARY_KPIS, turnItems, BAN_MAX } from '../lib/kpiBoards.ts';
import { NO_GOAL, UNLINKED, UNLINKED_LABEL, filterByKpi, gapOf, goalText, kpiHref, kpiLabelOf, kpiOf, kpiParam, kpiTitle, missingGoals, otherChips, primaryTiles } from '../lib/kpiPrimary.ts';

// 架空の数字だけ（実際の記録は使わない）
const card = (id, o = {}) => ({ id, name: id, value: '1件', target: '', state: 'ok', delta: null, spark: [], freshness: '集計 1時間前', source: '', definition: '', num: 1, ...o });

test('主要 KPI＝テーマの枚の大きな数字のカード（枚の順・1枚3つまで・重なりなし）', () => {
  assert.deepEqual(PRIMARY_KPIS.map((p) => p.id), ['owner_wait', 'decision_review_due', 'decision_volume', 'red_streaks', 'schedule_health', 'backup_health', 'todoist_counts', 'overdue_backlog', 'flow', 'ai_usage', 'agent_pace']);
  assert.equal(new Set(PRIMARY_KPIS.map((p) => p.id)).size, PRIMARY_KPIS.length);
  for (const b of ['judge', 'stuck', 'work', 'ai']) assert.ok(PRIMARY_KPIS.filter((p) => p.board === b).length <= BAN_MAX);
});

test('期待値と差: 向きで外れを決める・% は pt・目標が無ければ出さない', () => {
  assert.equal(goalText({ goal: 95, unit: '%' }), '95%');
  assert.equal(goalText({ goal: null, unit: '件' }), null);
  assert.deepEqual(gapOf({ num: 90.5, goal: 95, unit: '%', better: 'up' }), { text: '−4.5pt', off: true });
  assert.deepEqual(gapOf({ num: 3, goal: 0, unit: '件', better: 'down' }), { text: '+3件', off: true });
  assert.deepEqual(gapOf({ num: 0, goal: 0, unit: '件', better: 'down' }), { text: '±0件', off: false });
  assert.deepEqual(gapOf({ num: 4, goal: 2, unit: '件', better: 'up' }), { text: '+2件', off: false });
  assert.equal(gapOf({ num: 4, goal: null, unit: '件' }), null);
  assert.equal(gapOf({ num: null, goal: 1 }), null);
});

test('札: 実績・期待値・差・値の日付・要。目標が無い物は「期待値 未設定」で要を付けない。元なしは 0 と偽らない', () => {
  const cards = [
    card('schedule_health', { value: '90%', num: 90, unit: '%', goal: 95, better: 'up', state: 'behind', freshness: '収集 2027/01/01 07:00' }),
    card('overdue_backlog', { value: '0件', num: 0, unit: '件', goal: 0, better: 'down', state: 'ok' }),
    card('todoist_counts', { value: '12件', num: 12, unit: '件', better: 'down', state: 'draft' }),
    card('flow', { value: '未接続', num: null, state: 'unconnected', freshness: '—' }),
  ];
  const tiles = primaryTiles(cards, []);
  const by = Object.fromEntries(tiles.map((t) => [t.id, t]));
  assert.equal(tiles.length, PRIMARY_KPIS.length);
  assert.deepEqual([by.schedule_health.value, by.schedule_health.unit, by.schedule_health.goal, by.schedule_health.gap, by.schedule_health.need, by.schedule_health.asOf], ['90', '%', '95%', '−5pt', true, '収集 2027/01/01 07:00']);
  assert.deepEqual([by.overdue_backlog.gap, by.overdue_backlog.need], ['±0件', false]);
  assert.deepEqual([by.todoist_counts.goal, by.todoist_counts.gap, by.todoist_counts.need], [null, null, false]);
  assert.deepEqual([by.flow.value, by.flow.missing, by.flow.need, by.flow.asOf], ['元なし', true, false, null]);
  // カードが無い主要 KPI も札は出す（元なし）
  assert.equal(by.agent_pace.value, '元なし');
  const noGoal = missingGoals(tiles).map((m) => m.id);
  assert.ok(noGoal.includes('todoist_counts') && noGoal.includes('flow'));
  assert.ok(!noGoal.includes('schedule_health') && !noGoal.includes('overdue_backlog'));
  assert.equal(NO_GOAL, '期待値 未設定');
});

test('要対応の行 → KPI: 元のカード。任せる候補・段を進める問いは紐付けなし', () => {
  assert.equal(kpiOf({ id: 'red:abc' }), 'red_streaks');
  assert.equal(kpiOf({ id: 'overdue_backlog:tantou' }), 'overdue_backlog');
  assert.equal(kpiOf({ id: 'delegate' }), null);
  assert.equal(kpiOf({ id: 'value:advance:R1' }), null);
  assert.equal(kpiLabelOf({ id: 'owner_wait' }, []), PRIMARY_KPIS[0].label);
  assert.equal(kpiLabelOf({ id: 'zaim_link' }, [card('zaim_link', { name: 'Zaim の連携（正常の割合）' })]), 'Zaim の連携');
  assert.equal(kpiLabelOf({ id: 'delegate' }, []), UNLINKED_LABEL);
});

test('絞り込み: ?k= で紐付く行だけ・知らない値はすべて・紐付けなしは none', () => {
  const cards = [
    card('owner_wait', { state: 'behind', num: 4, goal: 1, better: 'down' }),
    card('zaim_link', { needsOwner: '操作待ち 2件' }),
    card('overdue_backlog', { state: 'behind', num: 5, goal: 0, better: 'down', value: '5件' }),
  ];
  const items = turnItems(cards, { wait: { n: 9, over3: 2, oldest: 6 }, zaim: { needsDecision: 1, ownerActions: 1 }, delegate: { kinds: ['種類A'] } });
  assert.equal(kpiParam('owner_wait', items), 'owner_wait');
  assert.equal(kpiParam('zaim_link', items), 'zaim_link');
  assert.equal(kpiParam('nope', items), null);
  assert.equal(kpiParam(undefined, items), null);
  assert.equal(kpiParam(UNLINKED, items), UNLINKED);
  assert.deepEqual(filterByKpi(items, 'owner_wait').map((i) => i.id), ['owner_wait']);
  assert.deepEqual(filterByKpi(items, UNLINKED).map((i) => i.id), ['delegate']);
  assert.equal(filterByKpi(items, null).length, items.length);
  // 主要でない KPI と紐付けなしは小さな札。どの行もどれか1つの札で選べる
  const chips = otherChips(items, cards);
  assert.deepEqual(chips.map((c) => c.id), ['zaim_link', UNLINKED]);
  const tiles = primaryTiles(cards, items);
  const covered = tiles.reduce((a, t) => a + t.mine + t.tantou, 0) + chips.reduce((a, c) => a + c.mine + c.tantou, 0);
  assert.equal(covered, items.length);
  assert.equal(tiles.find((t) => t.id === 'overdue_backlog').tantou, 1);
  assert.equal(kpiTitle('owner_wait', cards), PRIMARY_KPIS[0].label);
  assert.equal(kpiTitle(UNLINKED, cards), UNLINKED_LABEL);
  assert.equal(kpiTitle(null, cards), null);
});

test('札のリンク: 押すと ?k=・選んでいる札をもう一度押すと戻る・audit は残す', () => {
  assert.equal(kpiHref('flow', null), '/kpi?k=flow');
  assert.equal(kpiHref('flow', 'flow'), '/kpi');
  assert.equal(kpiHref(null, 'flow'), '/kpi');
  assert.equal(kpiHref('flow', null, { audit: 'x' }), '/kpi?audit=x&k=flow');
  assert.equal(kpiHref('flow', 'flow', { audit: 'x' }), '/kpi?audit=x');
});
