import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readdirSync, readFileSync } from 'node:fs';

// 20261129 の権限の整理より後の migration で、ログインした人なら誰でも、の規則を足さない。
const DIR = new URL('../supabase/migrations/', import.meta.url);
const SINCE = '20261129_app_members_b_policies.sql';

function stripComments(sql) {
  return sql.replace(/--[^\n]*/g, '');
}

test('名簿の後の migration に authenticated への using (true) が無い', () => {
  const files = readdirSync(DIR).filter((f) => f.endsWith('.sql') && f > SINCE).sort();
  const bad = [];
  for (const f of files) {
    const sql = stripComments(readFileSync(new URL(f, DIR), 'utf8')).toLowerCase();
    for (const stmt of sql.split(';')) {
      if (!/create\s+policy/.test(stmt)) continue;
      if (!/to\s+[^;]*authenticated/.test(stmt)) continue;
      if (/(using|with\s+check)\s*\(\s*true\s*\)/.test(stmt)) bad.push(f);
    }
  }
  assert.deepEqual(bad, [], '新しい表は private.app_is_member() / app_is_owner() で守る');
});

test('B は owner がいなければ止まり、owner 用の表を持つ', () => {
  const b = readFileSync(new URL(SINCE, DIR), 'utf8');
  assert.match(b, /raise exception 'private\.app_members に owner がいません/);
  for (const p of ['^kurashift_finance_', '^liquidity_', '^securities_', '^portfolio_', '^trade_', '^kurashift_money_ops$', '^kurashift_tax_', '^kurashift_loan_tracker_']) {
    assert.ok(b.includes(`'${p}'`), p);
  }
});
