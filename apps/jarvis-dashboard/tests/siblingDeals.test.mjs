import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import {
  outboundHostsByDeal,
  sendBlockedLine,
  siblingSendBlock,
  vendorHosts,
} from '../lib/siblingDeals.ts';

// 2026-12-28: Slack ゲートの Yes で送信ジョブを積む前に、同じ物件の別案件が見送り・送信済みなら止める。
// 見本の値だけ（架空のドメイン・地名・値段）。

const VENDOR = 'agent-a.example.jp';
const OTHER = 'agent-b.example.jp';
const deal = (id, kw = {}) => ({
  id,
  title: '新着物件：見本県みほん市／300万円',
  area: 'みほん',
  price_man: 300,
  status: 'viewing',
  summary_json: {},
  ...kw,
});
const me = deal('d2', { title: 'RE: みほん市の物件（300万円）の件', summary_json: { from: `担当 <a@${VENDOR}>` } });
const sentMsgs = [{ deal_id: 'd1', direction: 'outbound', to_email: `b@${VENDOR}` }];

test('同じ業者へ問合せ済みの別案件があれば sibling_sent', () => {
  const out = siblingSendBlock(me, [deal('d1')], { outbound: outboundHostsByDeal(sentMsgs) });
  assert.deepEqual(out, { reason: 'sibling_sent', sibling_id: 'd1' });
});

test('返事待ちでも送った記録が無ければ止めない（ポータルの差出は業者とみなさない）', () => {
  const portal = 'portal.example.com';
  const a = deal('d2', { summary_json: { from: `news <n@${portal}>` } });
  const b = deal('d1', { inquiry_status: 'awaiting_reply', summary_json: { from: `news <n@${portal}>` } });
  assert.equal(siblingSendBlock(a, [b]), null);
  assert.equal(siblingSendBlock(a, [{ ...b, status: 'passed' }]), null);
});

test('同じ業者へ送った記録のある別案件が見送りなら sibling_passed', () => {
  const d1 = deal('d1', { status: 'passed' });
  assert.equal(siblingSendBlock(me, [d1], { outbound: outboundHostsByDeal(sentMsgs) })?.reason, 'sibling_passed');
});

test('返信の形の別案件（業者の差出）が見送りなら sibling_passed', () => {
  const a = deal('d2', { summary_json: { reply_to: `c@${VENDOR}` } });
  const d1 = deal('d1', { status: 'passed', title: 'RE: みほん市の物件の件', summary_json: { from: `x <c@${VENDOR}>` } });
  assert.equal(siblingSendBlock(a, [d1])?.reason, 'sibling_passed');
});

test('指紋が同じ見送りは業者が違っても sibling_passed', () => {
  const a = deal('d2', { property_fingerprint: 'tp:x|300|みほん' });
  const b = deal('d1', { status: 'passed', property_fingerprint: 'tp:x|300|みほん' });
  assert.equal(siblingSendBlock(a, [b], { toHosts: new Set([OTHER]) })?.reason, 'sibling_passed');
});

test('止めない: 別の業者・値段違い・保存済み・自分の問合せ依頼の控え・自分自身', () => {
  const ob = outboundHostsByDeal(sentMsgs);
  assert.equal(siblingSendBlock(deal('d2', { summary_json: { from: `x <y@${OTHER}>` } }), [deal('d1')], { outbound: ob }), null);
  assert.equal(siblingSendBlock(me, [deal('d1', { price_man: 999 })], { outbound: ob }), null);
  assert.equal(siblingSendBlock(me, [deal('d1', { status: 'archived' })], { outbound: ob }), null);
  const copy = deal('d1', { status: 'passed', title: '[KURASHIFT問合せ依頼] 新着物件', property_fingerprint: 'tp:x|300|みほん' });
  assert.equal(siblingSendBlock(deal('d2', { property_fingerprint: 'tp:x|300|みほん' }), [copy]), null);
  assert.equal(siblingSendBlock(me, [{ ...me }], { outbound: ob }), null);
});

test('フリーメールと自分のドメインは業者の手がかりにしない', () => {
  assert.deepEqual([...vendorHosts('x <a@gmail.com>, b@sub.commufa.jp, c@livingsupport-matsu.co.jp')], []); // public-ok: 架空・共有ドメイン
  assert.deepEqual([...vendorHosts(`名前 <a@www.${VENDOR}>`)], [VENDOR]);
});

test('保留リマインド・判断ページの1行', () => {
  assert.equal(sendBlockedLine({ reason: 'sibling_sent' }), '送れませんでした（同じ物件の別の案件で、同じ業者へ問合せ済み）');
  assert.equal(sendBlockedLine(undefined), '');
});

test('applyGate: 止めた時は送信中にせずジョブも積まず、理由を出来事と property_gate に残す', () => {
  const src = readFileSync(new URL('../lib/propertyGateAction.ts', import.meta.url), 'utf8');
  const i = src.indexOf('const block = await findSiblingBlock(');
  const sending = src.indexOf('sj.inquiry_status = "sending";');
  const job = src.indexOf('job_type: "re_deal_inquiry_send"', i);
  assert.ok(i > 0 && sending > i && job > i, '判定は送信中・ジョブより前');
  const branch = src.slice(i, src.indexOf('delete prevGate.send_blocked;', i));
  assert.match(branch, /send_blocked:/);
  assert.match(branch, /kurashift_re_deal_events/);
  assert.match(branch, /gate_send_blocked/);
  assert.doesNotMatch(branch, /inquiry_status/);
  assert.doesNotMatch(branch, /kurashift_jobs/);
  assert.match(src, /return \{ reason: "sibling_check_failed"/);
});
