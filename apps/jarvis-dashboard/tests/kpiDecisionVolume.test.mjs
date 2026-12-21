import { test } from 'node:test';
import assert from 'node:assert/strict';
import {
  ownerEntry, aiActor, dayJst, lastDays, dailyDecisions, sumDecisions, askSeries, sumAsks, median, weekBuckets,
  delegationCandidates, parseVolumeMeta, recRate,
} from '../lib/kpiDecisionVolume.ts';

const NOW = Date.parse('2026-12-21T18:00:00+09:00'); // 月曜

test('日付は JST・今日を含めて n 日', () => {
  assert.equal(dayJst(Date.parse('2026-12-20T15:30:00Z')), '2026-12-21');
  assert.deepEqual(lastDays(NOW, 3), ['2026-12-19', '2026-12-20', '2026-12-21']);
});

test('松野さんの入口を分ける', () => {
  assert.equal(ownerEntry({ decided_at: '', surface: 'orca_item', pkind: 'button' }), 'item_button');
  assert.equal(ownerEntry({ decided_at: '', surface: 'orca_item', pkind: 'free_text' }), 'item_text');
  assert.equal(ownerEntry({ decided_at: '', surface: 'slack_watch', source: 'script' }), 'slack');
  assert.equal(ownerEntry({ decided_at: '', surface: 'triage', source: 'slack' }), 'slack');
  assert.equal(ownerEntry({ decided_at: '', surface: 'orca_chat' }), 'chat');
  assert.equal(ownerEntry({ decided_at: '', surface: 'triage', source: 'dashboard' }), 'screen');
  assert.equal(ownerEntry({ decided_at: '', surface: 'x', source: 'y' }), 'other');
});

test('AI の主は社員番号 → 出どころ → source_detail', () => {
  assert.equal(aiActor({ decided_at: '', employee: '611', sd: 'script_a' }), '611');
  assert.equal(aiActor({ decided_at: '', origin: '318', sd: 'script_a' }), '318');
  assert.equal(aiActor({ decided_at: '', sd: 'script_a' }), 'script_a');
});

const ROWS = [
  { decided_at: '2026-12-21T01:00:00Z', source: 'script', sd: 'owner', surface: 'orca_item', pkind: 'button' },
  { decided_at: '2026-12-21T02:00:00Z', source: 'script', sd: 'owner', surface: 'slack' },
  { decided_at: '2026-12-21T03:00:00Z', source: 'script', by: 'bot', surface: 'ai_usage_watch', employee: '611' },
  { decided_at: '2026-12-20T03:00:00Z', source: 'script', sd: 'script_todoist_cleanup', surface: 'todoist_313' },
  { decided_at: '2026-12-20T03:00:00Z', source: 'script', surface: 'watch_ask_sync' }, // どちらとも言えない→数えない
  { decided_at: '2026-11-01T03:00:00Z', source: 'slack' }, // 範囲外
];

test('日ごとに松野さん（入口別）と AI（主別）に分け、割合は 松野さん÷(松野さん＋AI)', () => {
  const days = lastDays(NOW, 2);
  const d = dailyDecisions(ROWS, days);
  assert.equal(d[1].owner, 2);
  assert.equal(d[1].ai, 1);
  assert.equal(d[1].byEntry.item_button, 1);
  assert.equal(d[1].byEntry.slack, 1);
  assert.deepEqual(d[1].byAi, { 611: 1 });
  assert.deepEqual(d[0].byAi, { script_todoist_cleanup: 1 });
  const s = sumDecisions(d);
  assert.equal(s.owner, 2);
  assert.equal(s.ai, 2);
  assert.equal(s.share, 50);
  assert.equal(sumDecisions([]).share, null);
});

test('問いの日ごと: 届いていない日は null・合計は届いた日だけ・中央値は全部の時間から', () => {
  const days = lastDays(NOW, 3);
  const xs = askSeries(
    [
      { recorded_at: '2026-12-19', payload: { day: '2026-12-19', asked: 4, answered: 3, latency_h: [1, 2, 10], rec_n: 2, rec_hit: 2 } },
      { recorded_at: '2026-12-21', payload: { day: '2026-12-21', asked: 2, answered: 1, latency_h: [4], rec_n: 1, rec_hit: 0, superseded: 1 } },
    ],
    days,
  );
  assert.equal(xs[1], null);
  const s = sumAsks(xs);
  assert.equal(s.days, 2);
  assert.equal(s.asked, 6);
  assert.equal(s.answered, 4);
  assert.equal(s.latencyMedianH, 3);
  assert.equal(s.recN, 3);
  assert.equal(s.recHit, 2);
  assert.equal(s.superseded, 1);
  assert.equal(sumAsks([null, null]), null);
  assert.equal(median([]), null);
  assert.equal(median([5, 1, 3]), 3);
});

test('週は月曜始まりで分ける', () => {
  const w = weekBuckets(['2026-12-19', '2026-12-20', '2026-12-21', '2026-12-22']);
  assert.deepEqual(w, [{ week: '2026-12-14', idx: [0, 1] }, { week: '2026-12-21', idx: [2, 3] }]);
});

test('任せる候補: 件数と率の線を超えた種類だけ・その他は外す・率の高い順', () => {
  const c = delegationCandidates([
    { key: 'その他', n: 100, hit: 100 },
    { key: '本番に上げる', n: 29, hit: 29 },
    { key: 'マージ・PR', n: 76, hit: 71 },
    { key: '送る・返す', n: 60, hit: 51 },
    { key: '閉じる', n: 5, hit: 5 },
  ]);
  assert.deepEqual(c.map((x) => [x.key, x.rate]), [['本番に上げる', 100], ['マージ・PR', 93.4]]);
  assert.deepEqual(delegationCandidates(undefined), []);
  assert.equal(recRate({ n: 0, hit: 0 }), null);
});

test('集計の meta は壊れていたら null', () => {
  assert.equal(parseVolumeMeta('{'), null);
  assert.equal(parseVolumeMeta(null), null);
  assert.equal(parseVolumeMeta('{"orca":{"ok":true}}').orca.ok, true);
});
