// デスク → 送信の承認（アイテム835）: 版を作る・その場で送る前の片付け・証拠。架空の値だけ、外へは繋がない。
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import vm from 'node:vm';
import crypto from 'node:crypto';
import ts from 'typescript';
import * as archive from '../lib/gmail/archiveBcc.ts';
import * as blocked from '../lib/gmail/blockedRecipient.ts';
import * as senders from '../lib/gmail/senderAccounts.ts';
import * as mailbox from '../lib/mailbox.ts';
import * as sendApproval from '../lib/sendApproval.ts';

const KEY = 'SEND_APPROVAL_ACTION_TOKEN';
process.env[KEY] = 'sa-key';
function load(file, modules) {
  const code = ts.transpileModule(readFileSync(new URL(`../${file}`, import.meta.url), 'utf8'), {
    compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022 },
  }).outputText;
  const exports = {};
  vm.runInNewContext(code, { exports, process, Date, Buffer, Error, console, URLSearchParams, require: (k) => modules[k] ?? new Proxy({}, { get: (_, n) => () => { throw Error(`Unexpected ${k}:${String(n)}`); } }) });
  return exports;
}
const m = load('lib/sendApprovalMail.ts', {
  crypto, '@/lib/gmail/archiveBcc': archive, '@/lib/gmail/blockedRecipient': blocked,
  '@/lib/gmail/clientFromEnv': {}, '@/lib/gmail/senderAccounts': senders, '@/lib/mailbox': mailbox, '@/lib/sendApproval': sendApproval,
});
const plain = (x) => JSON.parse(JSON.stringify(x));

/** 必要な所だけの Supabase。eq/in/neq の条件を本当に見る */
function fakeDb(tables = {}, { insertError, readError } = {}) {
  const db = { send_approvals: [], triage_items: [], ...tables, inserted: [] };
  const val = (r, k) => (k.includes('->>') ? r[k.split('->>')[0]]?.[k.split('->>')[1]] : r[k]);
  db.from = (t) => {
    const conds = [];
    let patch, ins, one = false;
    const run = () => {
      if (ins) {
        if (insertError) return { data: null, error: { message: insertError } };
        db.inserted.push(ins);
        return { data: { version: (db.send_approvals[0]?.version || 0) + 1 }, error: null };
      }
      if (readError && !patch) return { data: null, error: { message: readError } };
      const hit = db[t].filter((r) => conds.every((c) => c(r)));
      if (patch) hit.forEach((r) => Object.assign(r, patch));
      return { data: one ? hit[0] || null : hit, error: null };
    };
    const q = {
      select: () => q, order: () => q, limit: () => q,
      insert: (r) => ((ins = plain(r)), q), update: (p) => ((patch = plain(p)), q),
      eq: (k, v) => (conds.push((r) => val(r, k) === v), q), neq: (k, v) => (conds.push((r) => val(r, k) !== v), q),
      in: (k, v) => (conds.push((r) => v.includes(val(r, k))), q),
      maybeSingle: () => ((one = true), Promise.resolve(run())), single: () => ((one = true), Promise.resolve(run())),
      then: (a, b) => Promise.resolve(run()).then(a, b),
    };
    return q;
  };
  return db;
}
const HEAD = { 'Message-ID': '<o@example.com>', Subject: '試しの件', From: '相手 <partner@example.net>', References: '<f@example.com>' };
const gmail = ({ headers = HEAD, threadId = 'box-thread', labelIds, found = [] } = {}) => () => ({
  ok: true,
  gmail: { users: { messages: {
    get: async () => ({ data: { threadId, labelIds, internalDate: '5', payload: { headers: Object.entries(headers).map(([name, value]) => ({ name, value })) } } }),
    list: async () => ({ data: { messages: found } }),
  } } },
});
const deps = (over = {}) => ({
  base: 'https://x.example', client: gmail(), own: () => true,
  senders: async () => [{ key: 'estate', ok: true, email: 'estate@example.com' }, { key: 'admin', ok: true, email: 'admin@example.com' }, { key: 'm19m', ok: true, email: 'me@example.com' }],
  ...over,
});
const row = (over = {}) => ({ id: 'triage-1', status: 'pending', channel: 'Gmail', account: 'm19m', gmail_message_id: 'g1', payload: { mailbox_account: 'admin' }, ...over });

test('案件の鍵と返信の欄: Python 側の reply_parts と同じ', () => {
  const p = plain(m.replyParts((n) => ({ 'message-id': '<o@example.com>', subject: ' 試し\n の件 ', from: '"名, 前" <A@Example.net>', references: '<f@example.com> <o@example.com>' })[n] || ''));
  assert.deepEqual(p, { caseKey: 'mid:<o@example.com>', to: ['a@example.net'], subject: 'Re: 試し の件', inReplyTo: '<o@example.com>', references: ['<f@example.com>', '<o@example.com>'] });
  assert.equal(m.replyParts(() => ''), null);
  assert.equal(m.replyParts((n) => ({ 'message-id': '<o@x>', subject: 'RE: x' })[n] || '').subject, 'RE: x');
});

test('版を作る: 画面の文・宛先・送信元が機械欄に入り、控えの Bcc も見える。送信はしない', async () => {
  const db = fakeDb({ triage_items: [{ id: 'triage-1', status: 'pending', draft_text: '前' }] });
  const r = await m.createApprovalFromDesk(db, row(), { body: '直した文\n', account: 'estate' }, deps());
  assert.equal(r.ok, true, r.message);
  assert.match(r.url, /^https:\/\/x\.example\/send-approval\/sa-[0-9a-f]{16}\?s=/);
  const x = db.inserted[0];
  assert.deepEqual([x.case_key, x.body, x.channel, x.mail.from, x.mail.to, x.mail.triage_id, x.mail.trial], ['mid:<o@example.com>', '直した文\n', 'mail', 'estate@example.com', ['partner@example.net'], 'triage-1', false]);
  assert.equal(x.mail.bcc.length, 1);
  assert.equal(x.mail.thread_id, null); // 元のメールは admin の箱。estate に同じメールが無い
  assert.equal(db.triage_items[0].draft_text, '直した文\n');
  assert.equal(sendApproval.approvalLinkCheck(r.id, r.url.split('?s=')[1]), 'ok');
});

test('版を作る: 前の版の Cc・添付・アイテム・スレッドを引き継ぎ、それを伝える', async () => {
  const att = { name: 'a.pdf', mime: 'application/pdf', size: 1, sha256: 'a'.repeat(64), source: 'drive', ref: 'r' };
  const mail = { cc: ['cc@example.net'], bcc: [], subject: 'Re: 直した件名', attachments: [att], trial: false };
  const db = fakeDb({ send_approvals: [{ id: 'sa-old', case_key: 'mid:<o@example.com>', version: 1, state: 'waiting', item: '7', thread_url: 'https://a.slack.com/x', mail }] });
  const r = await m.createApprovalFromDesk(db, row(), { body: 'x', to: 'new@example.net' }, deps({ client: gmail({ found: [{ threadId: 'et' }] }) }));
  assert.equal(r.version, 2);
  assert.match(r.message, /v1 は押せなくなりました/);
  assert.match(r.message, /Cc 1件・添付 1件/);
  const x = db.inserted[0];
  assert.deepEqual([x.mail.to, x.mail.cc, x.mail.attachments, x.mail.subject, x.mail.thread_id, x.item, x.thread_url], [['new@example.net'], ['cc@example.net'], [att], 'Re: 直した件名', 'et', '7', 'https://a.slack.com/x']);
});

test('試しの行: 画面で何を選んでも、estate から自分の m19m へだけ。控えも付けない', async () => {
  const db = fakeDb();
  const r = await m.createApprovalFromDesk(db, row({ payload: { mailbox_account: 'admin', send_approval_trial: true } }), { body: 'x', to: 'partner@example.net', account: 'admin' }, deps());
  assert.equal(r.ok, true);
  const x = db.inserted[0].mail;
  assert.deepEqual([x.from_account, x.to, x.cc, x.bcc, x.trial], ['estate', ['me@example.com'], [], [], true]);
});

test('作らない場合: 理由を返し、行は増えない', async () => {
  const cases = [
    [row({ status: 'sent' }), {}, {}, /送信済み/], [row({ gmail_message_id: null }), {}, {}, /1通に決められない/],
    [row({ channel: 'Chatwork' }), {}, {}, /送れません/], [row({ payload: { inquiry_reminder: {} } }), {}, {}, /送れません/],
    [row(), { body: ' ' }, {}, /本文が空/], [row(), { to: 'noreply@example.com' }, {}, /送信禁止/],
    [row(), {}, { own: () => false }, /読めません/], [row(), {}, { senders: async () => [] }, /確かめられません/],
    [row(), {}, { client: () => ({ ok: true, gmail: { users: { messages: { get: async () => { throw Error('x'); } } } } }) }, /読めません/],
  ];
  for (const [r0, o, d, re] of cases) {
    const db = fakeDb();
    const r = await m.createApprovalFromDesk(db, r0, { body: 'x', ...o }, deps(d));
    assert.equal(r.ok, false);
    assert.match(r.message, re);
    assert.equal(db.inserted.length, 0);
  }
  const busy = await m.createApprovalFromDesk(fakeDb({}, { insertError: 'send_approvals: case is pressed (version 1)' }), row(), { body: 'x' }, deps());
  assert.match(busy.message, /押された後/);
  delete process.env[KEY];
  try {
    const db = fakeDb();
    assert.match((await m.createApprovalFromDesk(db, row(), { body: 'x' }, deps())).message, /鍵がありません/);
    assert.equal(db.inserted.length, 0);
  } finally { process.env[KEY] = 'sa-key'; }
});

test('その場で送る前: 待ちは取り消す。押された後・送っている間・不明・読めない時は止める', async () => {
  const a = (state) => ({ id: 'a', version: 1, state, mail: { triage_id: 'triage-1' } });
  assert.equal(await m.releaseForDirectSend(fakeDb(), 'triage-1'), '');
  const db = fakeDb({ send_approvals: [a('waiting')] });
  assert.equal(await m.releaseForDirectSend(db, 'triage-1'), '');
  assert.equal(db.send_approvals[0].state, 'cancelled');
  for (const s of ['pressed', 'sending', 'unknown']) assert.match(await m.releaseForDirectSend(fakeDb({ send_approvals: [a(s)] }), 'triage-1'), /送っていません/);
  assert.equal(await m.releaseForDirectSend(fakeDb({ send_approvals: [a('pressed')] }), 'other'), '');
  assert.match(await m.releaseForDirectSend(fakeDb({}, { readError: 'x' }), 'triage-1'), /確かめられない/);
});

test('証拠: 送信済みの印と宛先が合った時だけ verified。読めなくても id は残る', async () => {
  const sent = { id: 'g9', threadId: 't9', from: 'estate@example.com', account: 'estate' };
  const h = { To: 'P <partner@example.net>', 'Message-ID': '<s@example.com>' };
  const ok = await m.readSentEvidence(sent, 'partner@example.net', 'loopware_desk', gmail({ headers: h, labelIds: ['SENT'] }));
  assert.deepEqual([ok.verified, ok.gmail_message_id, ok.message_id, ok.sent_at, ok.via], [true, 'g9', '<s@example.com>', 5, 'loopware_desk']);
  assert.equal((await m.readSentEvidence(sent, 'x@example.net', 'v', gmail({ headers: h, labelIds: ['SENT'] }))).verified, false);
  assert.equal((await m.readSentEvidence(sent, 'partner@example.net', 'v', gmail({ headers: h, labelIds: [] }))).verified, false);
  const bad = await m.readSentEvidence(sent, 'partner@example.net', 'v', () => { throw Error('x'); });
  assert.deepEqual([bad.verified, bad.gmail_message_id], [false, 'g9']);
});

test('片付けの依頼: 台帳が sent・証拠あり・同じ行の時だけ受ける', async () => {
  const base = { id: 'a', state: 'sent', body: 'x', mail: { triage_id: 'triage-1' }, evidence: { gmail_message_id: 'g' } };
  assert.equal((await m.sentApproval(fakeDb({ send_approvals: [base] }), 'a', 'triage-1')).body, 'x');
  for (const o of [{ state: 'unknown' }, { evidence: null }, { mail: { triage_id: 'z' } }, { mail: null }]) assert.equal(await m.sentApproval(fakeDb({ send_approvals: [{ ...base, ...o }] }), 'a', 'triage-1'), null);
});

test('片付け（applyMailActionSlack）: 承認の道で送った後は、Gmail へ送らずに送信済みにする', async () => {
  const triage = { id: 'triage-1', status: 'pending', original_body: '', subject: 's', from_email: 'partner@example.net', payload: {}, draft_text: 'x' };
  const mk = (stop) => {
    const db = fakeDb({ triage_items: [structuredClone(triage)] });
    let sends = 0;
    const act = load('lib/mailActionSlackAction.ts', {
      '@/lib/maFullTextView': { mailDecisionAllowed: () => true, canReplyWithFullText: () => true }, '@/lib/supabase/admin': { createServiceClient: () => db },
      '@/lib/chatworkSend': { isChatworkRow: () => false }, '@/lib/selfEmails': { parseEmailAddr: (x) => x, isSelfEmail: () => false },
      '@/lib/mailbox': mailbox, '@/lib/gmail/senderAccounts': senders, 'next/cache': { revalidatePath() {} }, '@/lib/maDecisionBlocks': { editRatio: () => 0 },
      '@/lib/mailActionSkipMute': { resetMailSkipStreak: async () => {} }, '@/lib/mailTwin': { closePendingTwins: async () => [] },
      '@/lib/gmail/sendFromEnv': { sendGmailViaEnv: async () => (sends++, { id: 'direct', threadId: 't', from: 'f', account: 'estate' }) },
      '@/lib/sendApprovalMail': { releaseForDirectSend: async () => stop, readSentEvidence: async (s, _t, via) => ({ gmail_message_id: s.id, account: s.account, verified: true, via }) },
    });
    return { db, act, sends: () => sends };
  };
  const ev = { gmail_message_id: 'g', gmail_thread_id: 't', account: 'estate', from: 'f', verified: true, via: 'send_approval' };
  const a = mk('');
  const r = await a.act.applyMailActionSlack('triage-1', 'reply', { body: '送った文', to: 'a@example.net, b@example.net', account: 'estate', source: 'send_approval', alreadySent: ev });
  assert.equal(r.ok, true, r.message);
  const t = a.db.triage_items[0];
  assert.deepEqual([a.sends(), t.status, t.draft_text, t.payload.gmail_sent_id, t.payload.send_evidence.via], [0, 'sent', '送った文', 'g', 'send_approval']);
  const b = mk('');
  assert.equal((await b.act.applyMailActionSlack('triage-1', 'reply', { body: 'x', source: 'loopware_desk' })).ok, true);
  assert.deepEqual([b.sends(), b.db.triage_items[0].payload.send_evidence.gmail_message_id, b.db.triage_items[0].payload.send_evidence.via], [1, 'direct', 'loopware_desk']);
  const c = mk('止める理由');
  assert.equal((await c.act.applyMailActionSlack('triage-1', 'reply', { body: 'x' })).message, '止める理由');
  assert.deepEqual([c.sends(), c.db.triage_items[0].status], [0, 'pending']);
});
