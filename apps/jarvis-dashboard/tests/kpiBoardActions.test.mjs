import { test } from 'node:test';
import assert from 'node:assert/strict';
import { ACTION_LABEL, BOARD_ACTIONS, DECISION_ACTION, HANDOFF_KEEP_DAYS, applyActions, handoffText, hideUntil, idemKey, pressRow } from '../lib/kpiBoardActions.ts';
import { SURFACES, normalizeDecision, outcomeOf } from '../lib/decisionContract.ts';
import { tabCounts, isMine, conclusion } from '../lib/kpiBoards.ts';
import { ownerEntry } from '../lib/kpiDecisionVolume.ts';
import { decisionWho } from '../lib/kpi.ts';
import { readFileSync } from 'node:fs';

const at = (s) => Date.parse(s);
const item = (id, o = {}) => ({ id, board: 'judge', title: id, detail: '', value: '1件', sig: 'red', turn: 'owner', who: '松野さん', due: null, href: '/mail', action: '開く', ...o });
const act = (row_id, action, created_at, o = {}) => ({ row_id, action, created_at, hide_until: action === 'handoff' ? null : hideUntil(at(created_at)), handoff_state: action === 'handoff' ? 'pending' : null, handoff_at: null, ...o });

test('ボタンは3つ: 済み・あとで・担当に渡す', () => {
  assert.deepEqual(BOARD_ACTIONS.map((a) => ACTION_LABEL[a]), ['済み', 'あとで', '担当に渡す']);
});

test('隠すのは次の日の朝 7:00（日本時間）まで。夜中に押しても次の日の朝', () => {
  assert.equal(hideUntil(at('2026-12-23T21:00:00+09:00')), new Date('2026-12-24T07:00:00+09:00').toISOString());
  assert.equal(hideUntil(at('2026-12-24T02:00:00+09:00')), new Date('2026-12-25T07:00:00+09:00').toISOString());
  assert.equal(hideUntil(at('2026-12-31T23:59:00+09:00')), new Date('2027-01-01T07:00:00+09:00').toISOString());
});

test('同じ行・同じボタン・同じ日（日本時間）は1つの鍵', () => {
  assert.equal(idemKey('owner_wait', 'done', at('2026-12-23T08:00:00+09:00')), idemKey('owner_wait', 'done', at('2026-12-23T23:00:00+09:00')));
  assert.notEqual(idemKey('owner_wait', 'done', at('2026-12-23T23:00:00+09:00')), idemKey('owner_wait', 'done', at('2026-12-24T00:10:00+09:00')));
  assert.notEqual(idemKey('owner_wait', 'done', 0), idemKey('owner_wait', 'later', 0));
});

test('押下を表の形へ: おかしな値は弾く・開く先はアプリの中の道だけ', () => {
  const now = at('2026-12-23T21:00:00+09:00');
  const ok = pressRow({ rowId: 'red:abc-123', action: 'handoff', title: ' 題 ', value: '3件', href: '/kpi/red' }, now);
  assert.equal(ok.ok, true);
  assert.deepEqual([ok.row.title, ok.row.handoff_state, ok.row.hide_until, ok.row.href], ['題', 'pending', null, '/kpi/red']);
  const later = pressRow({ rowId: 'owner_wait', action: 'later', href: 'https://example.com/x' }, now);
  assert.equal(later.row.href, null);
  assert.equal(later.row.handoff_state, null);
  assert.ok(later.row.hide_until);
  assert.equal(pressRow({ rowId: 'owner_wait', action: 'later', href: '//evil.example' }, now).row.href, null);
  assert.equal(pressRow({ rowId: 'owner wait', action: 'done' }, now).ok, false);
  assert.equal(pressRow({ rowId: 'owner_wait', action: 'delete' }, now).ok, false);
  assert.equal(pressRow({ rowId: '', action: 'done' }, now).ok, false);
  assert.equal(pressRow({ rowId: 'x', action: 'done', title: 'あ'.repeat(500) }, now).row.title.length, 200);
});

test('あとで: 期限まで隠す。期限を過ぎたら戻る', () => {
  const items = [item('a'), item('b')];
  const acts = [act('a', 'later', '2026-12-23T21:00:00+09:00')];
  const during = applyActions(items, acts, at('2026-12-24T06:59:00+09:00'), '大佐');
  assert.deepEqual([during.items.map((i) => i.id), during.hidden], [['b'], 1]);
  const after = applyActions(items, acts, at('2026-12-24T07:00:00+09:00'), '大佐');
  assert.deepEqual([after.items.map((i) => i.id), after.hidden], [['a', 'b'], 0]);
});

test('済み: 次の朝まで薄く出して番の数から外す。次の日も赤なら元に戻る', () => {
  const acts = [act('a', 'done', '2026-12-23T21:00:00+09:00')];
  const during = applyActions([item('a'), item('b')], acts, at('2026-12-23T22:00:00+09:00'), '大佐').items;
  assert.equal(during[0].mark.kind, 'done');
  assert.equal(isMine(during[0]), false);
  assert.deepEqual(tabCounts(during), { todo: 1, judge: 1, stuck: 0, work: 0, ai: 0 });
  assert.match(conclusion('todo', during, []), /松野さんの番は 1件。一番急ぐのは「b」/);
  const next = applyActions([item('a'), item('b')], acts, at('2026-12-24T08:00:00+09:00'), '大佐').items;
  assert.equal(next[0].mark, undefined);
  assert.equal(tabCounts(next).todo, 2);
});

test('担当に渡す: 担当のまとまりへ移す。渡せていない行は松野さんの番のまま。7日で戻る', () => {
  const now = at('2026-12-23T22:00:00+09:00');
  const base = [item('a'), item('b'), item('t', { turn: 'tantou', who: '大佐' })];
  const sent = applyActions(base, [act('a', 'handoff', '2026-12-23T21:00:00+09:00', { handoff_state: 'sent', handoff_at: '2026-12-23T21:05:00+09:00' })], now, '大佐').items;
  assert.deepEqual(sent.map((i) => [i.id, i.turn, i.who]), [['b', 'owner', '松野さん'], ['a', 'tantou', '大佐'], ['t', 'tantou', '大佐']]);
  assert.match(sent[1].mark.text, /担当に渡し済み（12\/23 21:05）/);
  const pending = applyActions(base, [act('a', 'handoff', '2026-12-23T21:00:00+09:00')], now, '大佐').items.find((i) => i.id === 'a');
  assert.deepEqual([pending.turn, pending.mark.kind], ['tantou', 'handoff_pending']);
  const failed = applyActions(base, [act('a', 'handoff', '2026-12-23T21:00:00+09:00', { handoff_state: 'failed' })], now, '大佐').items.find((i) => i.id === 'a');
  assert.deepEqual([failed.turn, failed.mark.kind], ['owner', 'handoff_failed']);
  const old = applyActions(base, [act('a', 'handoff', '2026-12-23T21:00:00+09:00', { handoff_state: 'sent' })], now + (HANDOFF_KEEP_DAYS + 1) * 86_400_000, '大佐').items.find((i) => i.id === 'a');
  assert.deepEqual([old.turn, old.mark], ['owner', undefined]);
});

test('一番新しい押下だけが効く・担当の行には効かせない', () => {
  const now = at('2026-12-23T22:00:00+09:00');
  const acts = [act('a', 'later', '2026-12-23T20:00:00+09:00'), act('a', 'done', '2026-12-23T21:00:00+09:00'), act('t', 'later', '2026-12-23T21:00:00+09:00')];
  const r = applyActions([item('a'), item('t', { turn: 'tantou' })], acts, now, '大佐');
  assert.equal(r.hidden, 0);
  assert.equal(r.items[0].mark.kind, 'done');
  assert.equal(r.items[1].mark, undefined);
});

test('判断の記録: 入口 kpi_board は契約にあり、済み＝採った・あとで＝後回し。集計では「画面のボタン」（その他に落ちない）', () => {
  assert.ok(SURFACES.includes('kpi_board'));
  assert.equal(outcomeOf(DECISION_ACTION.done), 'take');
  assert.equal(outcomeOf(DECISION_ACTION.later), 'later');
  for (const a of ['done', 'later']) {
    const n = normalizeDecision({ surface: 'kpi_board', action: DECISION_ACTION[a], source: 'dashboard', targetType: 'kpi_row', targetId: 'owner_wait', idemKey: idemKey('owner_wait', a, 0), subject: '題', payload: { button: ACTION_LABEL[a], source_detail: 'dashboard_kpi_board' } });
    assert.equal(n.ok, true, n.error);
    const r = { source: n.row.source, surface: n.row.surface, by: n.row.decided_by ?? null, sd: n.row.payload?.source_detail ?? null };
    assert.equal(decisionWho(r), 'owner');
    assert.equal(ownerEntry(r), 'screen');
  }
});

test('契約の写しは3つとも同じ中身', () => {
  const a = readFileSync(new URL('../lib/decisionContract.ts', import.meta.url), 'utf8');
  for (const app of ['loopware', 'trade-desk']) assert.equal(readFileSync(new URL(`../../${app}/lib/decisionContract.ts`, import.meta.url), 'utf8'), a, app);
});

test('大佐へ出す1通: 題・値・開く先・押した時刻だけ', () => {
  const t = handoffText({ title: '判断待ちが3日を越えた', value: '13件', href: '/mail', created_at: '2026-12-23T21:00:00+09:00' }, 'https://example.test/');
  assert.match(t, /【KPI ボードから担当に渡す】判断待ちが3日を越えた（13件）/);
  assert.match(t, /押した時刻: 12\/23 21:00/);
  assert.match(t, /\nhttps:\/\/example\.test\/mail\n/);
  assert.match(handoffText({ title: null, value: null, href: null, created_at: '2026-12-23T21:00:00+09:00' }, 'https://example.test'), /https:\/\/example\.test\/kpi\/boards/);
});
