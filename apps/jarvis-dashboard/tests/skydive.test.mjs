import { test } from 'node:test';
import assert from 'node:assert/strict';
import { heardText, jobStateLabel, parseSkydive, skydiveAgeMin, skydiveHeadline } from '../lib/skydive.ts';

const cmd = (name, status, heard = 0) => ({ name, status, heard, shortcut: null, expected_shortcut: null, mismatch: false });
const payload = (over = {}) => JSON.stringify({
  generated_at: '2026-12-26T10:00:00Z',
  commands: [cmd('切り替え', 'registered'), cmd('呼び出す', 'missing', null)],
  jobs: { items: [], total: 0, dismissed: 2 },
  ...over,
});

test('壊れた値・空は null、欠けた一覧は空に揃える', () => {
  for (const raw of [undefined, '{', 'null', '{"commands":1}']) assert.equal(parseSkydive(raw), null);
  const p = parseSkydive(payload());
  assert.deepEqual([p.planned_jobs, p.problems], [[], []]);
});

test('仕事の記録を読めなかった時は 0件でなく null', () => {
  assert.equal(parseSkydive(payload({ jobs: null })).jobs, null);
});

test('先頭の1行は未登録を先に言う', () => {
  assert.equal(skydiveHeadline(parseSkydive(payload())), '「呼び出す」はまだ登録されていません。「切り替え」は登録済みで、動作確認はまだです。');
});

test('設定を読めない時は未登録と言わない', () => {
  const text = skydiveHeadline(parseSkydive(payload({ commands: [cmd('呼び出す', 'unknown', null)] })));
  assert.match(text, /分かりません/);
  assert.doesNotMatch(text, /登録されていません/);
});

test('声の記録・古さ・状態の表示', () => {
  assert.equal(heardText(cmd('a', 'registered', 3)), '声で認識した記録 3回');
  assert.equal(heardText(cmd('a', 'registered', null)), '声で認識した記録は読めない');
  assert.equal(heardText(cmd('a', 'missing', null)), null);
  assert.equal(skydiveAgeMin(parseSkydive(payload()), Date.parse('2026-12-26T10:45:00Z')), 45);
  assert.equal(jobStateLabel('done'), '終わった');
  assert.equal(jobStateLabel(null), '不明');
});
