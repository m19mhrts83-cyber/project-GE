import test from 'node:test';
import assert from 'node:assert/strict';
import { BACKUP_TARGETS, lineRateCounts, lineRateView, backupStatus, backupHealth, backupWeekly, median, waitStats, waitDays, ageSnapshotDays, buyFunnelFromCounts, weekRangesJst, waitPrev, WAIT_NO_PREV_NOTE, limitHitsWeekly, speakerUnsureView } from '../lib/kpiExtra.ts';

const NOW = Date.parse('2026-12-12T12:00:00+09:00');
const row = (job_id, o = {}) => ({ job_id, day: '2026-12-12', state: 'green', last_result: 'ok', last_run_at: '2026-12-12T03:00:00+09:00', ...o });

test('バックアップ: 周期の時間内の成功だけ ok。記録なしは 0 にしない', () => {
  assert.equal(backupStatus(row('a'), NOW), 'ok');
  assert.equal(backupStatus(row('a', { last_run_at: '2026-12-10T03:00:00+09:00' }), NOW), 'ng');
  assert.equal(backupStatus(row('a', { last_result: 'error' }), NOW), 'ng');
  assert.equal(backupStatus(row('a', { last_run_at: null }), NOW), 'unknown');
  assert.equal(backupStatus(undefined, NOW), 'unknown');
  const h = backupHealth([row('launchd:jarvis.repo-mirror'), row('launchd:jarvis.private-backup', { last_run_at: null })], '2026-12-12', NOW);
  assert.deepEqual([h.ok, h.ng, h.unknown, h.rate], [1, 0, 3, 100]);
  const none = backupHealth([], '2026-12-12', NOW);
  assert.equal(none.rate, null);
});

test('バックアップ: 週1の物は8日、毎日の物は30時間で見る', () => {
  const ago = (h) => new Date(NOW - h * 3_600_000).toISOString();
  assert.equal(backupStatus(row('a', { last_run_at: ago(29) }), NOW, 'daily'), 'ok');
  assert.equal(backupStatus(row('a', { last_run_at: ago(31) }), NOW, 'daily'), 'ng');
  assert.equal(backupStatus(row('a', { last_run_at: ago(24 * 7) }), NOW, 'weekly'), 'ok');
  assert.equal(backupStatus(row('a', { last_run_at: ago(24 * 9) }), NOW, 'weekly'), 'ng');
  assert.equal(backupStatus(row('a', { last_run_at: ago(1), state: 'red' }), NOW, 'weekly'), 'ng');
  // 週1の2つが6日前、毎日の2つが今朝 → 全部守れている
  const rows = BACKUP_TARGETS.map((t) => row(t.id, { last_run_at: ago(t.cadence === 'weekly' ? 24 * 6 : 5) }));
  assert.equal(backupHealth(rows, '2026-12-12', NOW).rate, 100);
});

test('LINE の本文取得率: 欠けが無い・母数10未満は良し悪しに使わない', () => {
  assert.equal(lineRateView(4, null).judge, false);
  assert.equal(lineRateView(30, 0).judge, false);
  assert.equal(lineRateView(10, 3).judge, true);
  assert.equal(lineRateView(30, null).judge, true);
  assert.deepEqual([lineRateCounts({ seen: 4 }), lineRateCounts({ seen: 10 }), lineRateCounts(null)], [false, true, true]);
});

test('バックアップ: 週ごとは週の最後の日', () => {
  const rows = [row('launchd:jarvis.repo-mirror', { day: '2026-12-08' }), row('launchd:jarvis.repo-mirror', { day: '2026-12-10', last_run_at: '2026-12-10T08:00:00+09:00' })];
  assert.deepEqual(backupWeekly(rows, ['2026-11-30', '2026-12-07'], NOW), [null, 100]);
});

test('判断待ち: 中央値と3日超', () => {
  assert.equal(median([]), null);
  assert.equal(median([1, 5, 3]), 3);
  assert.equal(median([1, 2]), 1.5);
  assert.deepEqual(waitStats([0.5, 4, 9]), { n: 3, median: 4, over3: 2 });
  assert.equal(waitDays('2026-12-10T12:00:00+09:00', NOW), 2);
  assert.equal(waitDays('壊れた', NOW), null);
  // 朝の写しの日数に、写した時刻から今までを足す（アイテム589）
  assert.deepEqual(ageSnapshotDays([0.2, 3], '2026-12-12T00:00:00+09:00', NOW), [0.7, 3.5]);
  assert.deepEqual(ageSnapshotDays([1], '壊れた', NOW), [1]);
});

test('買い進め: 週の範囲は月曜0時（日本時間）から次の月曜まで、最後の週は今まで', () => {
  const r = weekRangesJst(['2026-12-07', '2026-12-14']);
  assert.deepEqual(r[0], { week: '2026-12-07', from: '2026-12-06T15:00:00.000Z', to: '2026-12-13T15:00:00.000Z' });
  assert.deepEqual(r[1], { week: '2026-12-14', from: '2026-12-13T15:00:00.000Z', to: null });
});

test('買い進め: 週ごとの件数。1つでも読めなければ failed（0 と偽らない）', () => {
  const ok = buyFunnelFromCounts([{ all: 1200, kept: 700, inq: 3 }, { all: 300, kept: 90, inq: 0 }]);
  assert.equal(ok.failed, false);
  assert.deepEqual([ok.all, ok.kept, ok.inq], [[1200, 300], [700, 90], [3, 0]]);
  assert.equal(buyFunnelFromCounts([{ all: 1, kept: null, inq: 0 }]).failed, true);
});

test('判断待ち: 基準が違う間は前週比を出さない', () => {
  assert.deepEqual(waitPrev([null, 2.5, 3], true), { prev: 2.5, note: null });
  assert.deepEqual(waitPrev([null, null, 3], true), { prev: null, note: WAIT_NO_PREV_NOTE });
  assert.deepEqual(waitPrev([null, 2.5, 3], false), { prev: null, note: WAIT_NO_PREV_NOTE });
  assert.equal(WAIT_NO_PREV_NOTE, '前週比なし（集計の元を増やしたため）');
});

test('使用量の上限: 週の最後の値、行が無い週は null', () => {
  const v = limitHitsWeekly([{ recorded_at: '2026-12-05', value: 0 }, { recorded_at: '2026-12-06', value: 1 }], ['2026-11-30', '2026-12-07']);
  assert.deepEqual(v, [1, null]);
});

import { cfGap, checkinShares, spaceStepStreak } from '../lib/kpiExtra.ts';

test('月CFの道筋: 目標と平均の差・あと何件', () => {
  assert.deepEqual(cfGap(200000, 500000, 50000), { reached: false, gap: 300000, deals: 6 });
  assert.equal(cfGap(-10000, 500000, null).gap, 510000);
  assert.equal(cfGap(200000, 500000, null).deals, null); // 設定が無ければ出さない
  assert.deepEqual(cfGap(600000, 500000, 50000), { reached: true, gap: 0, deals: 0 });
});

test('週1の1問: 割合と宇宙の一歩の連続', () => {
  const rows = [
    { week_start: '2026-11-30', alloc: { space: 5, ai_team: 15 }, space_step: true },
    { week_start: '2026-12-07', alloc: { space: 10, ai_team: 10 }, space_step: true },
  ];
  const w = ['2026-11-23', '2026-11-30', '2026-12-07', '2026-12-14'];
  assert.deepEqual(checkinShares(rows, w, 'space'), [null, 25, 50, null]);
  assert.equal(spaceStepStreak(rows, w), 2); // 今週が空でも先週から
  assert.equal(spaceStepStreak([{ week_start: '2026-12-07', alloc: {}, space_step: false }], w), 0);
  assert.equal(spaceStepStreak([], w), 0);
});

/* ---------- 4者協議の締めの分 C2: 他の入口で答えた物は一覧から外す ---------- */

{
  const { orcaWaitNow, waitStats: stats } = await import('../lib/kpiExtra.ts');
  const { waitItemsText, turnItems, WAIT_ITEMS_TOP } = await import('../lib/kpiBoards.ts');
  const DAYMS = 86_400_000;
  const NOW = Date.parse('2026-12-24T12:00:00+09:00');
  const MORNING = '2026-12-24T06:30:00+09:00';
  const key = (n, s, daysAgo) => ({ n, s, at: NOW - daysAgo * DAYMS });
  const keys = (min, items) => ({ generated_at_ms: NOW - min * 60_000, items });

  test('C2 朝の写しより新しい写しがあれば、今 Needs you の物だけを数える（答えた物は消える）', () => {
    // 朝は 3件が待ち（うち2件が線の外）。昼までに、アイテム・Watch DM など他の入口で 501 と 502 に答えた
    const mac = { days: [0.5, 4, 6], generatedAt: MORNING };
    const w = orcaWaitNow(mac, keys(3, [key(501, 'working', 0.1), key(502, 'waiting', 0.2), key(503, 'needs_you', 0.7), key(504, 'planned', 9)]), NOW);
    assert.equal(w.from, 'keys');
    assert.deepEqual(w.items, [{ n: 503, days: 0.7 }]);
    assert.equal(stats(w.days).over3, 0);
    // 写しが朝の物しか無ければ、朝の数のまま（写した時刻から今までを足す）
    const old = orcaWaitNow(mac, null, NOW);
    assert.equal(old.from, 'mac');
    assert.equal(stats(old.days).over3, 2);
    assert.deepEqual(old.items, []);
  });

  test('C2 新しい写しが朝の写しより古い時は使わない。どちらも無ければ null（0件と偽らない）', () => {
    const mac = { days: [5], generatedAt: MORNING };
    const stale = keys(60 * 20, [key(1, 'needs_you', 1)]);
    assert.equal(orcaWaitNow(mac, stale, NOW).from, 'mac');
    assert.equal(orcaWaitNow({ days: undefined, generatedAt: null }, null, NOW), null);
    // 朝の写しが無くても、新しい写しがあれば数えられる
    assert.equal(orcaWaitNow({ days: undefined, generatedAt: null }, stale, NOW).from, 'keys');
    // 形の違う写し（時刻なし）は使わない
    assert.equal(orcaWaitNow(mac, { generated_at_ms: 0, items: [] }, NOW).from, 'mac');
  });

  test('C2 数え方は朝の写しと同じ: Needs you だけ・動いた時刻の無い物は数えない・同じ番号は1回・古い順', () => {
    const w = orcaWaitNow({ days: [], generatedAt: MORNING }, keys(1, [key(7, 'needs_you', 2), key(8, 'needs_you', 5.04), key(8, 'needs_you', 5.04), { n: 9, s: 'needs_you', at: 0 }, key(10, 'needs_you', 5.04)]), NOW);
    assert.deepEqual(w.items, [{ n: 8, days: 5 }, { n: 10, days: 5 }, { n: 7, days: 2 }]);
    assert.deepEqual(w.days, [2, 5, 5]);
    assert.equal(w.at, new Date(NOW - 60_000).toISOString());
  });

  test('C2 行とアイテムを番号でつなぐ: 線の外の待ちを番号で名指しする（多い時は「ほか N件」）', () => {
    assert.equal(waitItemsText([]), '');
    assert.equal(waitItemsText(undefined), '');
    assert.equal(waitItemsText([{ n: 512, days: 7.2 }, { n: 530, days: 5 }]), '。Orca の線の外: アイテム512（7.2日）・アイテム530（5日）');
    const many = Array.from({ length: WAIT_ITEMS_TOP + 3 }, (_, i) => ({ n: 100 + i, days: 9 - i }));
    assert.match(waitItemsText(many), /アイテム103（6日）ほか 3件$/);
    assert.equal(waitItemsText([{ n: 0, days: 4 }, { n: 1.5, days: 4 }]), '');
  });

  test('C2 線の外の待ちが 0件になれば、判断待ちの行は自分の対応から消える', () => {
    const card = { id: 'owner_wait', name: '判断待ちの日数', value: '0.7日', num: 0.7, goal: 1, better: 'down', state: 'ok', spark: [], source: '', definition: '', href: '/mail' };
    const before = turnItems([card], { wait: { n: 3, over3: 2, oldest: 6, orca: { items: [{ n: 502, days: 6 }, { n: 501, days: 4 }] } } });
    assert.equal(before.length, 1);
    assert.match(before[0].detail, /Orca の線の外: アイテム502（6日）・アイテム501（4日）$/);
    assert.deepEqual(turnItems([card], { wait: { n: 1, over3: 0, oldest: 0.7, orca: { items: [] } } }), []);
  });
}

test('話者判定の迷い率: 直近10本を件数で割り、前の10本がそろうまで比べない', () => {
  const rec = (i, judged, unsure) => ({ day: `2030-01-${String(i + 1).padStart(2, '0')}`, judged, unsure });
  assert.equal(speakerUnsureView(null).rate, null);
  assert.equal(speakerUnsureView({ error: 'x' }).rate, null);
  const two = speakerUnsureView({ recordings: [rec(0, 100, 50), rec(1, 900, 50)] });
  assert.deepEqual([two.rate, two.n, two.judged, two.unsure, two.prev, two.lastDay], [10, 2, 1000, 100, null, '2030-01-02']);
  const many = Array.from({ length: 20 }, (_, i) => rec(i, 100, i < 10 ? 30 : 20));
  const v = speakerUnsureView({ recordings: many });
  assert.deepEqual([v.rate, v.prev, v.n, v.each.length], [20, 30, 10, 9]);
  assert.equal(speakerUnsureView({ recordings: many.slice(1) }).prev, null);
});

test('デスクの確認待ち: 取込の経路が違う同じメールは1件（先に届いた方）・業者返信と見なくてよい行は除く', async () => {
  const { deskWaitRows } = await import('../lib/kpiExtra.ts');
  const body = 'サンプル様 お世話になります。ご質問の件、ご教示いただきありがとうございました。引き続き募集いたします。';
  const mail = (id, o = {}) => ({ id, lane: 'partner', kind: 'mail', subject: 'RE: 募集のご案内', received_at: '2026/12/01 10:17', original_body: body, created_at: '2026-12-01T05:00:00Z', payload: {}, ...o });
  const rows = [
    mail('late', { created_at: '2026-12-02T05:00:00Z' }),
    mail('gha-1', { lane: 'general', gmail_message_id: 'g1' }),
    mail('other', { received_at: '2026/12/01 10:18' }),
    mail('re-vendor-1', { received_at: '2026/12/01 10:19' }),
    mail('skim', { lane: 'general', kind: 'skim', received_at: '2026/12/01 10:20' }),
  ];
  assert.deepEqual(deskWaitRows(rows).map((r) => r.id).sort(), ['gha-1', 'other']);
});

test('デスクの確認待ち: AIナビの承認依頼の自動通知は数えない（002 の持ち物）・人が返信した Re: は残す', async () => {
  const { deskWaitRows } = await import('../lib/kpiExtra.ts');
  const { deskWorthy } = await import('../lib/deskWorthy.ts');
  const navi = (id, o = {}) => ({
    id, lane: 'partner', kind: 'mail', subject: '【サンプルAIナビ】新規登録の承認をお願いします',
    received_at: `2026/12/2${id.slice(-1)} 10:00`, original_body: 'サンプル', created_at: '2026-12-20T00:00:00Z',
    payload: { slack_ma_posted_at: '2026-12-20T01:00:00Z' }, ...o,
  });
  const rows = [
    navi('n1'),
    navi('n2', { lane: 'general' }),
    navi('n3', { subject: 'Re: 【サンプルAIナビ】新規登録の承認をお願いします' }),
    navi('n4', { subject: '【サンプルAIナビ】ご質問' }),
  ];
  assert.equal(deskWorthy(rows[0]), false);
  assert.deepEqual(deskWaitRows(rows).map((r) => r.id).sort(), ['n3', 'n4']);
});
