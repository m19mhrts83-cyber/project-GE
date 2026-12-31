import test from 'node:test';
import assert from 'node:assert/strict';
import fix from './fixtures/partnerMatters.json' with { type: 'json' };
import { companyStatus, countStalls, evaluateMatter, latestTodoistSnaps, matterView, unreadBelongs } from '../lib/partnerMatters.ts';

// 社名・用件はすべて架空
const now = Date.parse('2026-01-10T03:00:00Z');
const view = (row, ids = [], snaps = new Map()) => matterView({ id: 'aaaaaaaa-1', party_id: 'p', ...row }, fix.today, ids, snaps, now);
const by = (name) => fix.cases.find((c) => c.name === name).row;
const texts = (o) => companyStatus({ unread: 0, mattersOk: true, matters: [], lastExchangeAt: '2026-01-08T00:00:00Z', ...o }).chips.map((c) => c.text);

test('見張り（Python）と同じ例で同じ判定', () => {
  for (const c of fix.cases) {
    const { state, wait, days, reasons } = evaluateMatter(c.row, fix.today);
    assert.deepEqual({ state, wait, days, reasons }, c.expect, c.name);
  }
});
test('未返信0でも、確かめた根拠が無ければ残0と言わない', () => {
  assert.deepEqual(texts({}), ['未確認']);
  assert.deepEqual(texts({ matters: [view(by('根拠の無い完了は未確認'))] }), ['未確認']);
  assert.deepEqual(texts({ matters: [view(by('根拠のある完了'))] }), ['完了・残0（1/9 確認）']);
});
test('確かめた後に新しいやり取り・未返信があれば残0にしない', () => {
  const matters = [view(by('根拠のある完了'))];
  assert.deepEqual(texts({ matters, lastExchangeAt: '2026-01-10T00:00:00Z' }), ['未確認']);
  assert.deepEqual(texts({ matters, unread: 2 }), ['未返信 2件']);
});
test('読めない時は0件・未確認ではなく「読めません」', () => {
  assert.deepEqual(texts({ unread: null }), ['未返信を読めません']);
  assert.deepEqual(texts({ mattersOk: false }), ['用件を読めません']);
  assert.deepEqual(texts({ matters: [view(by('根拠のある完了'), ['abc1'])] }), ['Todoistを読めません']);
});
test('Todoist は新しい読み取りだけを使い、未完了なら残0にしない', () => {
  const snap = (at, checked) => latestTodoistSnaps([{ metrics: { todoist: [{ id: 'abc1', ok: true, checked, at }] } }]);
  const done = by('根拠のある完了');
  assert.deepEqual(texts({ matters: [view(done, ['abc1'], snap('2026-01-10T00:00:00Z', true))] }), ['完了・残0（1/9 確認）']);
  assert.deepEqual(texts({ matters: [view(done, ['abc1'], snap('2026-01-10T00:00:00Z', false))] }), ['未確認']);
  assert.deepEqual(texts({ matters: [view(done, ['abc1'], snap('2026-01-01T00:00:00Z', true))] }), ['Todoistを読めません']);
});
test('待ちの3種・期限・期限切れを文字で出す', () => {
  assert.deepEqual(texts({ matters: [view(by('資料待ち・期限前')), view(by('期限の翌日は期限切れ')), view(by('相手待ち・期限なし7日')), view(by('本人の判断待ち'))] }), [
    '対応中・資料待ち 3日・期限 1/10', '対応中・資料待ち 3日・期限 1/9（期限切れ）', '相手待ち 7日（長い）', '対応中・本人の判断待ち 0日・期限 1/20',
  ]);
});
test('KPI の数は画面の用件と同じ数え方。重なっても1件', () => {
  const n = countStalls(fix.cases.map((c) => view(c.row)));
  assert.deepEqual(n, { waits: { docs: 2, them: 4, owner: 2 }, open: 9, stalled: 5, overdue: 2, long: 2, owner: 2 });
});
test('未返信はフォルダ番号で社に結びつける（P 付き・無しの両方）', () => {
  const p = [{ name: '架空商会', partner_folder: 'P901_架空商会' }];
  assert.equal(unreadBelongs(p, { folder: '901_架空商会' }), true);
  assert.equal(unreadBelongs(p, { folder: '902_別の社', partner: '架空商会' }), false);
  assert.equal(unreadBelongs([{ name: '架空商会', partner_folder: null }], { partner: '架空商会' }), true);
});
