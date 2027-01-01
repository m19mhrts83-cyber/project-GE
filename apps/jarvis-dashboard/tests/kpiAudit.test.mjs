// 監査の画面と見積もり精度（アイテム855）。架空の値だけ。
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { auditCounts, canSeeAudit, loadAuditForViewer } from '../lib/kpiAudit.ts';
import { accuracy } from '../lib/kpiReport.ts';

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
