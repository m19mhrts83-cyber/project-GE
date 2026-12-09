import { test } from 'node:test';
import assert from 'node:assert/strict';
import { countCell, ownerCell, summarize117 } from '../lib/research117.ts';

const row = (o) => ({ run_id: 'r', run_date: '2026-12-08', planned_owner: 'orca', holder: 'orca', is_proxy: false,
  trigger: 'manual', targets: 2, imported: 2, inserted: 1, updated: 1, import_failed: 0, held: 0, b_lane: 2,
  result: 'success', final_status: '正常', reason: null, is_test: false, finished_at: null, ...o });

test('担当の欄: いつもの日・代理の日・担当外の日', () => {
  assert.equal(ownerCell(row({})), '117');
  assert.equal(ownerCell(row({ planned_owner: 'hawk', is_proxy: true })), 'ホーク→117（代理）');
  assert.equal(ownerCell(row({ planned_owner: 'banto', holder: null })), '番頭（117 は担当外）');
});

test('件数の欄: 新規と追記、保留・失敗は有る時だけ', () => {
  assert.equal(countCell(row({})), '調査2・取込2（新1・追1）・B2');
  assert.equal(countCell(row({ inserted: 0, updated: 0, imported: 0, held: 1, import_failed: 1, b_lane: 0 })),
    '調査2・取込0・B0・保留・失敗2');
});

test('集計は試しの行を除く', () => {
  const s = summarize117([row({}), row({ result: 'failed', is_proxy: true, imported: 0, b_lane: 0 }), row({ is_test: true })]);
  assert.deepEqual(s, { runs: 2, success: 1, partial: 0, failed: 1, proxy: 1, imported: 2, b_lane: 2 });
});
