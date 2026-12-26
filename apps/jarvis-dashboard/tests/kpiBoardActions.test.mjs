import { test } from 'node:test';
import assert from 'node:assert/strict';
import { ACTION_LABEL, BOARD_ACTIONS, DECISION_ACTION, HANDOFF_KEEP_DAYS, applyActions, handoffMarkText, handoffResult, handoffText, hideUntil, idemKey, pressRow, effectiveActions, sameDayPress, undoRow, isOpId, opKey, undoKey } from '../lib/kpiBoardActions.ts';
import { ACTIONS, SURFACES, normalizeDecision, outcomeOf, tally, withoutUndone } from '../lib/decisionContract.ts';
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
  assert.deepEqual(tabCounts(during), { todo: 1, judge: 1, stuck: 0, work: 0, ai: 0, estate: 0, ask: 0, tokens: 0, value: 0 });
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
  assert.match(handoffText({ title: null, value: null, href: null, created_at: '2026-12-23T21:00:00+09:00' }, 'https://example.test'), /https:\/\/example\.test\/kpi\n/);
});

const OP = '11111111-1111-4111-8111-111111111111';
const OP2 = '22222222-2222-4222-8222-222222222222';
const UN = '33333333-3333-4333-8333-333333333333';
const undo = (row_id, of, created_at) => ({ row_id, action: 'undo', created_at, hide_until: null, handoff_state: null, handoff_at: null, op_id: UN, undo_of: of });

test('取り消し: 押した時は操作 ID 付き。送り直しても同じ鍵（1行）', () => {
  const now = at('2026-12-24T10:00:00+09:00');
  const a = pressRow({ rowId: 'owner_wait', action: 'done', title: 't', opId: OP }, now);
  const b = pressRow({ rowId: 'owner_wait', action: 'done', title: 't', opId: OP }, now + 60_000);
  assert.equal(a.row.op_id, OP);
  assert.equal(a.row.idem_key, opKey(OP));
  assert.equal(a.row.idem_key, b.row.idem_key); // 二重に送っても1行
  assert.notEqual(a.row.idem_key, pressRow({ rowId: 'owner_wait', action: 'done', opId: OP2 }, now).row.idem_key);
  assert.equal(pressRow({ rowId: 'owner_wait', action: 'done', opId: 'x' }, now).ok, false);
  assert.equal(pressRow({ rowId: 'owner_wait', action: 'done' }, now).row.op_id, undefined); // 古い形も通る
  assert.ok(isOpId(OP));
  assert.ok(!isOpId('1111'));
  assert.ok(!isOpId(null));
});

test('取り消し: 打ち消す行は元の操作 ID を指す。2回取り消しても同じ鍵（1行）', () => {
  const t = { row_id: 'owner_wait', title: 't', value: '3件', href: '/mail', op_id: OP };
  const u = undoRow(t, UN);
  assert.deepEqual([u.action, u.undo_of, u.op_id, u.row_id, u.idem_key], ['undo', OP, UN, 'owner_wait', undoKey(OP)]);
  assert.equal(undoRow(t, OP2).idem_key, u.idem_key);
  assert.equal(u.hide_until, null);
  assert.equal(u.handoff_state, null);
});

test('取り消し: 取り消した後の有効な押下は 0件。行は元に戻り、番の数も戻る', () => {
  const now = at('2026-12-24T10:00:00+09:00');
  const pressed = [act('a', 'done', '2026-12-24T09:00:00+09:00', { op_id: OP })];
  assert.equal(effectiveActions(pressed).length, 1);
  const withUndo = [...pressed, undo('a', OP, '2026-12-24T09:00:03+09:00')];
  assert.equal(effectiveActions(withUndo).length, 0);
  const before = applyActions([item('a')], pressed, now, '大佐');
  assert.equal(before.items[0].mark.kind, 'done');
  assert.equal(before.items[0].mark.opId, OP); // 済みにした行から取り消せる
  assert.equal(tabCounts(before.items).todo, 0);
  const after = applyActions([item('a')], withUndo, now, '大佐');
  assert.equal(after.items[0].mark, undefined);
  assert.equal(tabCounts(after.items).todo, 1);
  // あとで → 取り消すと隠れない
  const later = [act('a', 'later', '2026-12-24T09:00:00+09:00', { op_id: OP })];
  assert.equal(applyActions([item('a')], later, now, '大佐').hidden, 1);
  assert.equal(applyActions([item('a')], [...later, undo('a', OP, '2026-12-24T09:00:03+09:00')], now, '大佐').hidden, 0);
  // 取り消すと、その前の有効な押下が効く（打ち消すのは指した1つだけ）
  const two = [act('a', 'later', '2026-12-24T08:00:00+09:00', { op_id: OP2 }), ...withUndo];
  assert.equal(applyActions([item('a')], two, now, '大佐').hidden, 1);
  // 取り消した後に押し直した物は有効
  const again = [...withUndo, act('a', 'done', '2026-12-24T09:30:00+09:00', { op_id: OP2 })];
  assert.equal(effectiveActions(again).length, 1);
  assert.equal(applyActions([item('a')], again, now, '大佐').items[0].mark.kind, 'done');
});

test('取り消し: 担当に渡すを取り消すと番に戻る（cancelled の行は効かせない）', () => {
  const now = at('2026-12-24T10:00:00+09:00');
  const h = act('a', 'handoff', '2026-12-24T09:00:00+09:00', { op_id: OP });
  const moved = applyActions([item('a')], [h], now, '大佐').items[0];
  assert.deepEqual([moved.turn, moved.mark.kind, moved.mark.opId], ['tantou', 'handoff_pending', OP]);
  // 渡し済みの行には取り消しの ID を付けない（もう拾われている）
  assert.equal(applyActions([item('a')], [{ ...h, handoff_state: 'sent', handoff_at: '2026-12-24T09:05:00+09:00' }], now, '大佐').items[0].mark.opId, undefined);
  for (const acts of [[{ ...h, handoff_state: 'cancelled' }], [{ ...h, handoff_state: 'cancelled' }, undo('a', OP, '2026-12-24T09:00:05+09:00')], [h, undo('a', OP, '2026-12-24T09:00:05+09:00')]]) {
    const back = applyActions([item('a')], acts, now, '大佐').items[0];
    assert.deepEqual([back.turn, back.mark], ['owner', undefined]);
  }
});

test('同じ行・同じボタン・同じ日は行を足さない。取り消した後・渡せなかった後は押し直せる', () => {
  const now = at('2026-12-24T10:00:00+09:00');
  const d = act('a', 'done', '2026-12-24T09:00:00+09:00', { op_id: OP });
  assert.equal(sameDayPress([d], 'a', 'done', now).op_id, OP);
  assert.equal(sameDayPress([d], 'a', 'later', now), null);
  assert.equal(sameDayPress([d], 'b', 'done', now), null);
  assert.equal(sameDayPress([d, undo('a', OP, '2026-12-24T09:00:03+09:00')], 'a', 'done', now), null);
  assert.equal(sameDayPress([act('a', 'done', '2026-12-23T23:00:00+09:00', { op_id: OP })], 'a', 'done', now), null); // 前の日
  const h = act('a', 'handoff', '2026-12-24T09:00:00+09:00', { op_id: OP });
  assert.equal(sameDayPress([h], 'a', 'handoff', now).op_id, OP);
  assert.equal(sameDayPress([{ ...h, handoff_state: 'failed' }], 'a', 'handoff', now), null);
});

test('取り消しの SQL: 操作 ID・打ち消す行・cancelled を足し、行は消さない・権限は変えない', () => {
  const sql = readFileSync(new URL('../supabase/migrations/20261224_kpi_board_actions_undo.sql', import.meta.url), 'utf8');
  for (const w of ['add column if not exists op_id', 'add column if not exists undo_of', "'done', 'later', 'handoff', 'undo'", "'pending', 'sent', 'failed', 'cancelled'", "(action = 'undo') = (undo_of is not null)", 'kpi_board_actions_op_id_key', 'kpi_board_actions_undo_of_key']) assert.ok(sql.includes(w), w);
  const body = sql.split('\n').filter((l) => !l.trim().startsWith('--')).join('\n');
  assert.doesNotMatch(body, /\b(delete|truncate|grant|drop table|drop column)\b/i);
});

test('判断の記録: 取り消しは undone で1行。取り消された押下も取り消しの行も、判断の数に入れない', () => {
  assert.ok(ACTIONS.includes('undone'));
  assert.equal(outcomeOf('undone'), 'note');
  const n = normalizeDecision({ surface: 'kpi_board', action: 'undone', source: 'dashboard', targetType: 'kpi_row', targetId: 'owner_wait', idemKey: undoKey(OP), subject: 't', payload: { undo_of: OP, button: '取り消す' } });
  assert.equal(n.ok, true);
  assert.equal(n.row.action, 'undone');
  assert.equal(n.row.payload.undo_of, OP);
  // 表から読んだ形（列 op・undo_of）でも、payload の形でも同じ
  const cols = [
    { action: 'done', op: OP, undo_of: null },
    { action: 'undone', op: null, undo_of: OP },
    { action: 'snoozed', op: OP2, undo_of: null },
    { action: 'done', op: null, undo_of: null }, // ほかの画面の判断（操作 ID なし）
  ];
  assert.deepEqual(withoutUndone(cols).map((r) => r.op), [OP2, null]);
  const pay = [
    { action: 'done', payload: { op_id: OP } },
    { action: 'undone', payload: { undo_of: OP } },
  ];
  assert.equal(withoutUndone(pay).length, 0); // 取り消した後の有効な判断は 0件
  assert.equal(tally(pay).total, 0);
  assert.deepEqual([tally([pay[0]]).take, tally([pay[0]]).total], [1, 1]);
  // 取り消しの行だけがあっても（元の行が窓の外でも）数えない
  assert.equal(tally([{ action: 'undone', payload: { undo_of: OP2 } }]).total, 0);
});

/* ---------- 4者協議の締めの分 C1: 押した後に「誰に渡ったか・反映結果」をその行に出す ---------- */

test('C1 渡した先とアイテムの番号が、その行で読める（大佐がアイテムにした後）', () => {
  const now = at('2026-12-24T12:00:00+09:00');
  const sent = act('a', 'handoff', '2026-12-24T09:00:00+09:00', { handoff_state: 'sent', handoff_at: '2026-12-24T09:05:00+09:00', handoff_to: 'ラス隊長', handoff_item: 612 });
  const row = applyActions([item('a'), item('b')], [sent], now, '大佐').items.find((i) => i.id === 'a');
  assert.equal(row.mark.text, '渡した先: ラス隊長・アイテム612（12/24 09:05）');
  assert.deepEqual([row.turn, row.who, row.mark.kind, row.mark.item, row.mark.opId], ['tantou', 'ラス隊長', 'handoff_sent', 612, undefined]);
  // 渡した先が書かれていない時は起点（大佐）
  assert.equal(handoffMarkText({ ...sent, handoff_to: null }, '大佐'), '渡した先: 大佐・アイテム612（12/24 09:05）');
});

test('C1 まだアイテムになっていない行は「渡し中」。取り消せる', () => {
  const now = at('2026-12-24T12:00:00+09:00');
  const OPX = '11111111-2222-4333-8444-555555555555';
  const row = applyActions([item('a')], [act('a', 'handoff', '2026-12-24T09:00:00+09:00', { op_id: OPX })], now, '大佐').items[0];
  assert.match(row.mark.text, /^渡し中（大佐がアイテムにするのを待っている）$/);
  assert.deepEqual([row.turn, row.who, row.mark.kind, row.mark.opId, row.mark.item], ['tantou', '大佐', 'handoff_pending', OPX, undefined]);
});

test('C1 結果の列が無い表（SQL を当てる前）・番号の無い行は、前からの字のまま', () => {
  const sent = act('a', 'handoff', '2026-12-24T09:00:00+09:00', { handoff_state: 'sent', handoff_at: '2026-12-24T09:05:00+09:00' });
  assert.equal(handoffMarkText(sent, '大佐'), '担当に渡し済み（12/24 09:05）');
  assert.equal(handoffMarkText({ ...sent, handoff_to: 'ラス隊長' }, '大佐'), '渡した先: ラス隊長（12/24 09:05）');
  assert.equal(handoffMarkText({ ...sent, handoff_state: 'failed' }, '大佐'), '渡せていない（もう一度押す）');
});

test('C1 おかしな値（番号でない・0・空・長すぎる名前）は「無い」と扱う', () => {
  for (const bad of [0, -3, 1.5, 'abc', null, undefined]) assert.equal(handoffResult({ handoff_to: null, handoff_item: bad }).item, null);
  assert.equal(handoffResult({ handoff_to: '  ', handoff_item: 7 }).to, null);
  assert.equal(handoffResult({ handoff_to: 'あ'.repeat(90), handoff_item: '12' }).to.length, 40);
  assert.equal(handoffResult({ handoff_to: 'x', handoff_item: '12' }).item, 12);
});

test('C1 取り消した・渡せなかった行には、渡した先を出さない', () => {
  const now = at('2026-12-24T12:00:00+09:00');
  const cancelled = applyActions([item('a')], [act('a', 'handoff', '2026-12-24T09:00:00+09:00', { handoff_state: 'cancelled', handoff_to: 'ラス隊長', handoff_item: 9 })], now, '大佐').items[0];
  assert.deepEqual([cancelled.turn, cancelled.mark], ['owner', undefined]);
  const failed = applyActions([item('a')], [act('a', 'handoff', '2026-12-24T09:00:00+09:00', { handoff_state: 'failed', handoff_to: 'ラス隊長', handoff_item: 9 })], now, '大佐').items[0];
  assert.deepEqual([failed.turn, failed.who, failed.mark.item], ['owner', '松野さん', undefined]);
});

test('C1 結果を書き戻す列の SQL（案）: 足すだけ・何度当てても同じ・行を消さない・権限を変えない', () => {
  const sql = readFileSync(new URL('../supabase/migrations/20261224_kpi_board_actions_handoff_result.sql', import.meta.url), 'utf8');
  for (const w of ['add column if not exists handoff_to text', 'add column if not exists handoff_item integer', 'drop constraint if exists kpi_board_actions_handoff_result_shape_check', 'create index if not exists'])
    assert.ok(sql.includes(w), w);
  const body = sql.split('\n').filter((l) => !l.trim().startsWith('--')).join('\n');
  for (const bad of [/\bdelete\b/i, /\btruncate\b/i, /\bgrant\b/i, /\brevoke\b/i, /drop\s+(table|column)/i]) assert.equal(bad.test(body), false, String(bad));
});
