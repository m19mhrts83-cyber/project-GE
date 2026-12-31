import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import vm from 'node:vm';
import ts from 'typescript';
import crypto from 'node:crypto';

const policy = JSON.parse(readFileSync(new URL('../data/inquiryReminderPolicy.json', import.meta.url)));
function load(file, imports) {
  const source = readFileSync(new URL(`../lib/${file}`, import.meta.url), 'utf8');
  const code = ts.transpileModule(source, { compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022 } }).outputText;
  const exports = {};
  vm.runInNewContext(code, { exports, Buffer, Date, JSON, Error, require: (key) => {
    if (!(key in imports)) throw Error(`Unexpected dependency ${key}`);
    return imports[key];
  } });
  return exports;
}
function fixture() {
  const meta = { state: 'ready', deal_id: 'sample-deal', draft_id: 'sample-draft', draft_sha256: 'hash',
    thread_id: 'sample-thread', account: 'estate', to: 'recipient@example.invalid', subject: 'Re: Sample',
    body: policy.body, message_ids: ['original'] };
  const row = { id: 'inquiry-reminder-sample', status: 'pending', account: meta.account, subject: meta.subject,
    from_email: meta.to, gmail_thread_id: meta.thread_id, draft_text: meta.body, payload: { inquiry_reminder: meta } };
  const deal = { id: 'sample-deal', status: 'info', inquiry_status: 'awaiting_reply', inquiry_thread_id: 'sample-thread',
    inquiry_sent_at: new Date(Date.now() - 8 * 86400000).toISOString(),
    summary_json: { unrelated: 'preserved', inquiry_reminder: { state: 'ready', triage_id: row.id, draft_id: meta.draft_id } } };
  return { row, deal };
}
function fakeDb(deal, row, { failTriageRecord = false, failDealRecord = false } = {}) {
  const db = { deal: structuredClone(deal), row: structuredClone(row), writes: [] };
  db.from = (table) => {
    let patch, eqPayload, isSelect = false;
    const q = {
      select() { isSelect = true; return q; }, eq() { return q; },
      update(p) { patch = p; return q; },
      filter(key, op, val) { if (key === 'payload') eqPayload = JSON.parse(val); return q; },
      single() { return Promise.resolve({ data: structuredClone(db.deal) }); },
      then(resolve, reject) {
        const target = table === 'triage_items' ? 'row' : 'deal';
        if (eqPayload && JSON.stringify(eqPayload) !== JSON.stringify(db.row.payload)) return Promise.resolve({ data: [] }).then(resolve, reject);
        if ((failTriageRecord && patch?.status === 'sent') || (failDealRecord && patch?.summary_json?.inquiry_reminder?.state === 'sent')) {
          return Promise.resolve({ error: { message: 'record failed' } }).then(resolve, reject);
        }
        if (patch) { Object.assign(db[target], structuredClone(patch)); db.writes.push({ table, patch }); }
        return Promise.resolve({ data: isSelect ? [{ id: db[target].id }] : null }).then(resolve, reject);
      },
    };
    return q;
  };
  return db;
}
function moduleWith(send) {
  return load('inquiryReminder.ts', { '@/data/inquiryReminderPolicy.json': { default: policy },
    '@/lib/gmail/sendFromEnv': { sendGmailViaEnv: send, preflightReminderDraft: async () => {} } });
}

test('individual approval sends once and records both ledgers, retaining other summary fields', async () => {
  const { row, deal } = fixture();
  const db = fakeDb(deal, row);
  let sent = 0;
  const m = moduleWith(async (opts) => { sent++; assert.equal(opts.reminderDraft.id, 'sample-draft'); return { id: 'sent-id' }; });
  assert.equal((await m.applyInquiryReminder(db, row, {})).ok, true);
  assert.equal(db.row.status, 'sent');
  assert.equal(db.deal.summary_json.inquiry_reminder.state, 'sent');
  assert.equal(db.deal.summary_json.unrelated, 'preserved');
  assert.ok(db.deal.summary_json.inquiry_reminder.sent_at);
  assert.equal((await m.applyInquiryReminder(db, db.row, {})).ok, false);
  assert.equal(sent, 1);
});

test('concurrent clicks with the same pending snapshot permit at most one Gmail send', async () => {
  const { row, deal } = fixture();
  const db = fakeDb(deal, row);
  let sent = 0;
  const m = moduleWith(async () => { sent++; return { id: 'sent-id' }; });
  const results = await Promise.all([m.applyInquiryReminder(db, structuredClone(row), {}), m.applyInquiryReminder(db, structuredClone(row), {})]);
  assert.equal(results.filter((r) => r.ok).length, 1);
  assert.equal(sent, 1);
});

test('changed body, recipient, account, attachment or skipped state cannot approve the draft', () => {
  const { row } = fixture();
  const m = moduleWith(() => { throw Error('must not send'); });
  assert.equal(m.reminderApprovalMatches(row, {}), true);
  for (const opts of [{ body: 'changed' }, { to: 'other@example.invalid' }, { account: 'admin' }, { attachments: [{}] }]) {
    assert.equal(m.reminderApprovalMatches(row, opts), false);
  }
  assert.equal(m.reminderApprovalMatches({ ...row, status: 'skipped' }, {}), false);
});

test('new DB reply, passed status and 113 requested state stop send before claiming', async () => {
  const { row, deal } = fixture();
  const m = moduleWith(() => { throw Error('must not send'); });
  for (const change of [{ inquiry_status: 'has_reply' }, { status: 'passed' },
    { summary_json: { ...deal.summary_json, viewing: { step: 'requested' } } }]) {
    const db = fakeDb({ ...deal, ...change }, row);
    assert.equal((await m.applyInquiryReminder(db, row, {})).ok, false);
    assert.equal(db.writes.length, 0);
  }
});

test('timeout or sent-record failure stays reserved and never retries', async () => {
  for (const fail of ['timeout', 'triage', 'deal']) {
    const { row, deal } = fixture();
    const db = fakeDb(deal, row, { failTriageRecord: fail === 'triage', failDealRecord: fail === 'deal' });
    let sent = 0;
    const m = moduleWith(async () => { sent++; if (fail === 'timeout') throw Error('timeout'); return { id: 'sent-id' }; });
    assert.equal((await m.applyInquiryReminder(db, row, {})).ok, false);
    assert.equal((await m.applyInquiryReminder(db, db.row, {})).ok, false);
    assert.equal(sent, 1);
    assert.ok(['sending', 'sent'].includes(db.row.payload.inquiry_reminder.state));
  }
});

function gmailModule({ changedThread = false, changedDraft = false, missingArchive = false } = {}) {
  const archive = load("gmail/archiveBcc.ts", {});
  const raw = Buffer.from(`To: recipient@example.invalid\r\n${missingArchive ? "" : `Bcc: ${archive.ARCHIVE_BCC}\r\n`}\r\nSample immutable draft`);
  const calls = [];
  const gmail = { users: {
    getProfile: async () => ({ data: { emailAddress: 'self@example.invalid' } }),
    threads: { get: async () => ({ data: { messages: [{ id: 'original', labelIds: ['SENT'] },
      ...(changedThread ? [{ id: 'new-reply' }] : [])] } }) },
    drafts: { get: async () => ({ data: { message: { raw: (changedDraft ? Buffer.from('edited') : raw).toString('base64url'), threadId: 'sample-thread' } } }),
      send: async (arg) => { calls.push(arg); return { data: { id: 'sent-id', threadId: 'sample-thread' } }; } },
    messages: { send: async () => { throw Error('must send saved draft only'); } },
  } };
  const m = load('gmail/sendFromEnv.ts', {
    crypto,
    '@/lib/gmail/archiveBcc': archive,
    '@/lib/gmail/sendUncertain': load('gmail/sendUncertain.ts', {}),
    '@/lib/gmail/clientFromEnv': { hasOwnGmailToken: () => true, gmailClientFromEnv: () => ({ ok: true, gmail }) },
    '@/lib/gmail/blockedRecipient': { assertSendableRecipients: () => {} },
    '@/lib/materialFileSearch': { buildMimeMessage: () => { throw Error('must not compose'); } },
    '@/lib/gmail/senderAccounts': { SENDER_KEYS: ['estate'], duplicateOf: () => null },
  });
  const opts = { account: 'estate', to: 'recipient@example.invalid', subject: 'Sample', body: 'Sample', threadId: 'sample-thread',
    reminderDraft: { id: 'sample-draft', sha256: crypto.createHash('sha256').update(raw).digest('hex'), messageIds: ['original'] } };
  return { m, opts, calls };
}

test('Gmail adapter sends exactly the stored draft ID', async () => {
  const { m, opts, calls } = gmailModule();
  assert.equal((await m.sendGmailViaEnv(opts)).id, 'sent-id');
  assert.equal(calls.length, 1);
  assert.equal(calls[0].requestBody.id, 'sample-draft');
});

test('Gmail draft edits and replies arriving before polling block send', async () => {
  for (const changed of [{ changedThread: true }, { changedDraft: true }]) {
    const { m, opts, calls } = gmailModule(changed);
    await assert.rejects(m.sendGmailViaEnv(opts), /reminder_(thread|draft)_changed/);
    assert.equal(calls.length, 0);
  }
});


test('Gmail saved draft without archive is never sent', async () => {
  const { m, opts, calls } = gmailModule({ missingArchive: true });
  await assert.rejects(m.sendGmailViaEnv(opts), /archive_bcc_missing/);
  assert.equal(calls.length, 0);
});

test('missing archive stops before either sending reservation', async () => {
  const { row, deal } = fixture();
  const db = fakeDb(deal, row);
  let sends = 0;
  const m = load('inquiryReminder.ts', { '@/data/inquiryReminderPolicy.json': { default: policy },
    '@/lib/gmail/sendFromEnv': { sendGmailViaEnv: async () => { sends++; },
      preflightReminderDraft: async () => { throw Error('archive_bcc_missing'); } } });
  const result = await m.applyInquiryReminder(db, row, {});
  assert.match(result.message, /控えが無いので作り直し/);
  assert.equal(db.writes.length, 0);
  assert.equal(sends, 0);
});

test('preflight rejects changed hash or thread before reservations', async () => {
  const { m, opts } = gmailModule();
  await m.preflightReminderDraft('estate', opts.reminderDraft.id, opts.reminderDraft.sha256, opts.threadId);
  await assert.rejects(m.preflightReminderDraft('estate', opts.reminderDraft.id, 'wrong-hash', opts.threadId), /reminder_draft_changed/);
  await assert.rejects(m.preflightReminderDraft('estate', opts.reminderDraft.id, opts.reminderDraft.sha256, 'wrong-thread'), /reminder_draft_changed/);
});

test('changed hash reports repair or manual editing with triage ID and no reservation', async () => {
  const { row, deal } = fixture();
  const db = fakeDb(deal, row);
  const m = load('inquiryReminder.ts', { '@/data/inquiryReminderPolicy.json': { default: policy },
    '@/lib/gmail/sendFromEnv': { sendGmailViaEnv: async () => { throw Error('must not send'); },
      preflightReminderDraft: async () => { throw Error('reminder_draft_changed'); } } });
  const result = await m.applyInquiryReminder(db, row, {});
  assert.match(result.message, /修復途中または人による編集/);
  assert.match(result.message, /担当へ/);
  assert.ok(result.message.includes(row.id));
  assert.equal(db.writes.length, 0);
});
