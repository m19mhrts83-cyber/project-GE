// 監査の画面と見積もり精度（アイテム855）。架空の値だけ。
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { auditCounts, auditQuery, canSeeAudit, loadAuditForViewer } from '../lib/kpiAudit.ts';
import { accuracy, toReportRows } from '../lib/kpiReport.ts';

const read = (p) => readFileSync(new URL(p, import.meta.url), 'utf8');
const audit = JSON.parse(read('./fixtures/kpi_audit_demo.json'));

test('ボットの役・未ログイン・役が確かめられない時は見えず、記録を読みにも行かない', async () => {
  for (const viewer of ['bot', 'none', null, undefined, '']) {
    let reads = 0;
    const r = await loadAuditForViewer(viewer, async () => { reads++; return audit; });
    assert.deepEqual(r, { allowed: false }, String(viewer));
    assert.equal(reads, 0);
    assert.equal(canSeeAudit(viewer), false);
  }
  const owner = await loadAuditForViewer('owner', async () => audit);
  assert.equal(owner.allowed, true);
});

test('監査の画面と1枚目の1行は、役の確認を通ってからだけ出す', () => {
  const page = read('../app/kpi/audit/page.tsx');
  assert.match(page, /rpc\("send_approval_viewer"\)/);
  assert.match(page, /if \(!audit\.allowed\) notFound\(\);/);
  assert.ok(page.indexOf('notFound();') < page.indexOf('<AuditView'));
  const board = read('../app/kpi/page.tsx');
  assert.match(board, /audit\.allowed \? <AuditLine/);
  assert.equal(board.split('<AuditLine').length, 2);
});

test('件数は疑いと判定不能を分け、時刻は止まった記録元が隠れないようにいちばん古い物', () => {
  assert.deepEqual(auditCounts(audit), { suspect: 1, unknown: 1, down: ['send_approvals'], lastReadAt: '2027-01-09T12:00:00.000Z' });
});

test('精度: 未計測込みの件数・計測率・絶対誤差の中央値が手計算と一致', () => {
  const rows = read('./fixtures/kpi_report_demo.jsonl').trim().split('\n').map((l) => JSON.parse(l));
  const g = accuracy(rows).find((x) => x.workType === '調査');
  // 調査: 3件。見込み30→実績8（誤差22）、15→9（誤差6）、15→未計測。中央値 (22+6)/2=14、実績 (8+9)/2=8.5、割合 (73.3+40)/2=57
  assert.deepEqual(
    [g.total, g.measured, g.unmeasured, g.ratePct, g.medianActualMin, g.medianAbsErrMin, g.medianAbsErrPct, g.thin],
    [3, 2, 1, 67, 8.5, 14, 57, true],
  );
  const none = accuracy([{ work: 'w', agent: 'a', model: null, work_type: '定型', est_minutes: null, actual_minutes: null }])[0];
  assert.deepEqual([none.model, none.ratePct, none.medianAbsErrMin, none.medianActualMin], ['未計測', 0, null, null]);
});

test('表の行を作業ごとにまとめる: 当初の見込み・実績の合計・見込みや分の無い行は未計測', () => {
  const r = (id, kind, req, extra = {}) => ({ id, kind, item: 1, request_ts: req, work_type: 'コード', agent: '工兵', model: 'm', est_minutes_low: null, est_minutes_high: null, processing_secs: null, ...extra });
  const rows = toReportRows([
    r(2, 'result', '1.000000', { processing_secs: 120 }),
    r(1, 'estimate', '1.000000', { est_minutes_low: '10' }),
    r(3, 'estimate_update', '1.000000', { est_minutes_low: 99 }),
    r(4, 'result', '2.000000', { processing_secs: 60 }),
    r(5, 'estimate', '3.000000', { est_minutes_low: 3, est_minutes_high: 5 }),
    r(6, 'result', '3.000000', { processing_secs: 240 }),
    r(7, 'result', '3.000000'),
  ]);
  assert.deepEqual(rows.map((x) => [x.work, x.est_minutes, x.actual_minutes]), [
    ['item-1@1.000000', 10, 2], ['item-1@2.000000', null, 1], ['item-1@3.000000', 3, null],
  ]);
  const [g] = accuracy(rows);
  assert.deepEqual([g.total, g.measured, g.unmeasured, g.medianAbsErrMin, g.thin], [3, 1, 2, 8, true]);
});

test('架空の出力には印があり、本番では出さない。読めた時刻が無ければ0件にしない', () => {
  const sample = JSON.parse(read('../lib/kpiAuditSample.json'));
  assert.equal(sample.sample, true);
  assert.deepEqual(['正常', '疑い', '判定不能'].map((v) => sample.findings.filter((f) => f.verdict === v).length), [1, 9, 3]);
  assert.match(read('../lib/kpiReportLoad.ts'), /process\.env\.VERCEL_ENV !== "preview"/);
  const parts = read('../components/kpi/AuditParts.tsx');
  assert.equal(parts.split('SAMPLE_MARK}】').length, 3);
  assert.match(parts, /c\?\.lastReadAt \? `疑い/);
  assert.equal(auditCounts({ sources: [], findings: [] }).lastReadAt, null);
});

test('承認の画面は本人の役だけで、役の確認はリンクの確認より先', () => {
  const route = read('../app/send-approval/[id]/route.ts');
  const get = route.slice(route.indexOf('export async function GET'), route.indexOf('export async function POST'));
  assert.match(get, /if \(viewer !== "owner"\) \{/);
  assert.ok(get.indexOf('viewer !== "owner"') < get.indexOf('badLink('));
  assert.ok(get.indexOf('badLink(') < get.indexOf('createServiceClient()'));
});

test('やり直した依頼は全回の処理時間を合計し、分の無い回が1つでもあれば未計測', () => {
  const r = (id, kind, processing_secs, extra = {}) => ({ id, kind, item: 2, request_ts: '1.000000', work_type: 'コード', agent: '工兵', model: 'm', est_minutes_low: null, est_minutes_high: null, processing_secs, ...extra });
  const est = r(1, 'estimate', null, { est_minutes_low: 5 });
  const done = [est, r(2, 'failed', 120), r(3, 'estimate_update', null, { est_minutes_low: 9 }), r(4, 'stopped', 60), r(5, 'result', 180)];
  assert.deepEqual(toReportRows(done).map((x) => [x.est_minutes, x.actual_minutes]), [[5, 6]]);
  assert.equal(toReportRows([...done, r(6, 'failed', null)])[0].actual_minutes, null);
  assert.match(read('../components/kpi/boards/ReportAccuracy.tsx'), /処理時間（待ちを除く）/);
});

test('監査の例の指定は詳細へ行って戻っても変わらず、収集停止は未取得でも出す', () => {
  assert.deepEqual(['zero', 'none', 'x', undefined].map((v) => auditQuery(v)), ['?audit=zero', '?audit=none', '', '']);
  assert.match(read('../components/kpi/AuditParts.tsx'), /\/kpi\/audit\$\{auditQuery\(variant\)\}/);
  assert.match(read('../app/kpi/audit/page.tsx'), /\/kpi\$\{auditQuery\(variant\)\}/);
  assert.match(read('../app/kpi/page.tsx'), /variant=\{sp\.audit\}/);
  assert.equal(read('../components/kpi/AuditParts.tsx').split('収集停止 ${').length - 1 >= 3, true);
  assert.ok(JSON.parse(read('../lib/kpiAuditSample.json')).sources.every((s) => Date.parse(s.last_read_at) < Date.parse('2027-01-01')));
});
