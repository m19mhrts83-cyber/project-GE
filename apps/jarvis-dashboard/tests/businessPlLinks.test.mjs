import { test } from 'node:test';
import assert from 'node:assert/strict';
import { BUSINESS_PL_LINKS } from '../lib/businessPlLinks.ts';

test('KURASHIFT の損益・貸借へのリンク: 不動産の月・資金繰り・貸借と、AI 事業の月', () => {
  const q = BUSINESS_PL_LINKS.map((l) => new URL(l.url)).map((u) => u.pathname + u.search);
  assert.deepEqual(q, ['/mq?grain=month&line=realestate', '/mq?view=cashflow&line=realestate', '/mq?view=re-pl', '/mq?grain=month&line=ai']);
});
