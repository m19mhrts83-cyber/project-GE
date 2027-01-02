import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { IMPORTANT, RESTORABLE, validRule, choice } from '../lib/notificationPolicy.ts';
import { normalizeDecision } from '../lib/decisionContract.ts';
import { accuracy, toReportRows } from '../lib/kpiReport.ts';
import { auditCounts } from '../lib/kpiAudit.ts';

test('重要3種は戻す/止める入力の対象外、既存の判断契約だけを使う', () => {
  for (const kind of IMPORTANT) for (const mode of ['quiet', 'immediate', 'digest']) {
    assert.equal(validRule('000', kind, mode), false);
    assert.throws(() => choice('000', kind, mode, 'test-op'));
  }
  for (const kind of RESTORABLE) for (const mode of ['quiet', 'immediate', 'digest']) {
    const n = normalizeDecision(choice('000', kind, mode, 'test-op'));
    assert.equal(n.ok, true);
    assert.equal(n.row.surface, 'rule_review');
    assert.equal(n.row.target_type, 'notification_rule');
  }
});

test('通知行が同じ作業や別の作業に混ざっても過去の精度・件数・モデルは不変', () => {
  const base = { item: 1, request_ts: '1798700000.000000', work_type: 'コード', agent: 'worker', model: 'model', est_minutes_low: null, est_minutes_high: null, processing_secs: null };
  const history = [{ ...base, id: 1, kind: 'estimate', est_minutes_low: 10 }, { ...base, id: 2, kind: 'result', processing_secs: 120 }];
  const added = [{ ...base, id: 0, kind: 'notification', model: 'not-a-work-model' }, { ...base, id: 3, item: 885, kind: 'notification' }];
  assert.deepEqual(toReportRows([...history, ...added]), toReportRows(history));
  assert.deepEqual(accuracy(toReportRows([...history, ...added])), accuracy(toReportRows(history)));
  assert.deepEqual(toReportRows(added), []);
});

test('監査1行と9枚目は通知列を元にせず、過去監査の数も不変', () => {
  const audit = JSON.parse(readFileSync(new URL('./fixtures/kpi_audit_demo.json', import.meta.url)));
  const before = auditCounts(audit);
  assert.deepEqual(auditCounts({ ...audit, report_log: [{ kind: 'notification' }] }), before);
  const page = readFileSync(new URL('../app/kpi/page.tsx', import.meta.url), 'utf8');
  assert.match(page, /loadReportRows\(db\)/);
  const load = readFileSync(new URL('../lib/kpiReportLoad.ts', import.meta.url), 'utf8');
  assert.match(load, /neq\("kind", "notification"\)/);
});
