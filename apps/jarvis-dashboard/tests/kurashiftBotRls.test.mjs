import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';

// アイテム373 C: ボットの DB 権限を trade-desk の botGuard と同じ線にする migration の形を固定する。
const sql = readFileSync(
  new URL('../supabase/migrations/20261209_kurashift_bot_rls_money_jobs.sql', import.meta.url),
  'utf8'
)
  .replace(/--[^\n]*/g, '')
  .toLowerCase();

const stmts = sql.split(';').map((s) => s.replace(/\s+/g, ' ').trim());
const policy = (name) => stmts.find((s) => s.startsWith(`create policy ${name} `));

test('全操作の members 規則を消し、全操作は owner だけにする', () => {
  for (const t of ['kurashift_money_ops', 'kurashift_jobs']) {
    assert.ok(stmts.includes(`drop policy if exists ${t}_members on public.${t}`), t);
    const owner = policy(`${t}_owner`);
    assert.ok(owner && owner.includes('for all') && owner.includes('app_is_owner()'), t);
    assert.ok(!owner.includes('app_is_member()'), t);
  }
});

test('bot の作成・更新は承認以降の資金移動と秘密の登録を除く', () => {
  for (const n of ['kurashift_money_ops_bot_insert', 'kurashift_money_ops_bot_update']) {
    assert.match(policy(n), /not in \('approved', 'executing', 'done'\)/, n);
  }
  for (const n of ['kurashift_jobs_bot_insert', 'kurashift_jobs_bot_update']) {
    assert.match(policy(n), /job_type <> 'secrets_upsert'/, n);
  }
  // 更新は using と with check の両方で縛る
  for (const n of ['kurashift_money_ops_bot_update', 'kurashift_jobs_bot_update']) {
    assert.match(policy(n), /using \(.*\) with check \(/, n);
  }
});

test('bot に delete の規則を作らない', () => {
  assert.ok(!stmts.some((s) => s.startsWith('create policy') && s.includes('for delete')));
  assert.ok(!stmts.some((s) => s.startsWith('create policy') && s.includes('for all') && s.includes('app_is_member()')));
});
