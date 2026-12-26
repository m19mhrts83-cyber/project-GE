import { test } from 'node:test';
import assert from 'node:assert/strict';
import { BUSINESS_PL_LINKS, kurashiftAsOf } from '../lib/businessPlLinks.ts';

test('KURASHIFT の損益・貸借へのリンク: 不動産の月・資金繰り・貸借と、AI 事業の月', () => {
  const q = BUSINESS_PL_LINKS.map((l) => new URL(l.url)).map((u) => u.pathname + u.search);
  assert.deepEqual(q, ['/mq?grain=month&line=realestate', '/mq?view=cashflow&line=realestate', '/mq?view=re-pl', '/mq?grain=month&line=ai']);
});

test('取込の日: 日本時間の日付・失敗や読めない時は不明', () => {
  assert.equal(kurashiftAsOf('{"at":"2030-01-10T20:00:00Z","ok":true,"dry_run":false}'), 'KURASHIFT は月1回の取込・1月11日時点');
  for (const v of [null, 'x', 'null', '{"at":"2030-01-10T20:00:00Z","ok":false}', '{"ok":true}']) assert.match(kurashiftAsOf(v), /取込の日は不明/);
});

test('取込の日: 明細を取り直した時刻を先に使う・月次更新が失敗でも取り直しの日は出す', () => {
  assert.match(kurashiftAsOf('{"at":"2030-01-10T20:00:00Z","ok":true,"finance_at":"2030-01-26T15:30:00Z"}'), /1月27日時点/);
  assert.match(kurashiftAsOf('{"at":"2030-01-10T20:00:00Z","ok":false,"finance_at":"2030-01-26T10:00:00+09:00"}'), /1月26日時点/);
});
