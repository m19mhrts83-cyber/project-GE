import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { markDuplicateSenders, pickDefaultSender, normalizeSender, classifyProfileError, duplicateOf } from '../lib/gmail/senderAccounts.ts';

test('同じアカウントのトークンが別名義に入っていたら、後の名義は送れない', () => {
  const out = markDuplicateSenders([
    { key: 'estate', ok: true, email: 'a@example.com' },
    { key: 'admin', ok: true, email: 'b@example.com' },
    { key: 'm19m', ok: true, email: 'A@example.com' },
  ]);
  assert.equal(out[0].ok, true);
  assert.equal(out[1].ok, true);
  assert.equal(out[2].ok, false);
  assert.match(out[2].reason, /estate と同じ/);
});

test('既定の送信元は estate。estate が送れない時だけ他へ', () => {
  assert.equal(pickDefaultSender([{ key: 'estate', ok: true }, { key: 'admin', ok: true }]), 'estate');
  assert.equal(pickDefaultSender([{ key: 'estate', ok: false }, { key: 'admin', ok: true }]), 'admin');
  assert.equal(pickDefaultSender([]), 'estate');
  assert.equal(normalizeSender('livingsupport'), 'admin');
});

test('名義指定の送信・下書きは、その名義のトークンが無ければ Gmail を呼ばない（代用しない）', () => {
  const src = readFileSync(new URL('../lib/gmail/sendFromEnv.ts', import.meta.url), 'utf8');
  for (const name of ['export async function sendGmailViaEnv', 'export async function createGmailDraftViaEnv']) {
    const fn = src.split(name)[1].split('\nexport ')[0];
    const guard = fn.indexOf('hasOwnGmailToken(account)');
    assert.ok(guard > 0, name);
    assert.ok(guard < fn.indexOf('gmailClientFromEnv(account)'), name);
  }
});

test('一時エラーは送れないと決めない。失効・権限なしだけ確定', () => {
  assert.equal(classifyProfileError(new Error('invalid_grant')), 'revoked');
  assert.equal(classifyProfileError(Object.assign(new Error('x'), { code: 401 })), 'revoked');
  assert.equal(classifyProfileError(Object.assign(new Error('Request had insufficient authentication scopes.'), { code: 403 })), 'forbidden');
  assert.equal(classifyProfileError(Object.assign(new Error('Rate Limit Exceeded'), { code: 403 })), 'transient');
  assert.equal(classifyProfileError(Object.assign(new Error('backend'), { code: 503 })), 'transient');
  assert.equal(classifyProfileError(new Error('ECONNRESET')), 'transient');
});

test('estate を一時的に確かめられない時も、既定は estate のまま', () => {
  assert.equal(pickDefaultSender([{ key: 'estate', ok: false, unverified: true }, { key: 'admin', ok: true }]), 'estate');
});

test('送信・下書き直前の照合: 別名義と同じアカウントなら名義を返す', () => {
  assert.equal(duplicateOf('m19m', 'A@example.com', [{ key: 'estate', email: 'a@example.com' }, { key: 'admin' }]), 'estate');
  assert.equal(duplicateOf('m19m', 'c@example.com', [{ key: 'estate', email: 'a@example.com' }]), null);
  assert.equal(duplicateOf('m19m', '', [{ key: 'estate', email: '' }]), null);
});

test('送信（名義指定）と下書きは、Gmail を呼ぶ前に別名義との照合を通る', () => {
  const src = readFileSync(new URL('../lib/gmail/sendFromEnv.ts', import.meta.url), 'utf8');
  const send = src.split('export async function sendGmailViaEnv')[1].split('\nexport ')[0];
  assert.ok(send.indexOf('if (preferred) await assertOwnAccount(') < send.indexOf('messages.send'));
  const draft = src.split('export async function createGmailDraftViaEnv')[1];
  assert.ok(draft.indexOf('await assertOwnAccount(') > 0 && draft.indexOf('await assertOwnAccount(') < draft.indexOf('drafts.create'));
});

test('lwdraft の gmail_draft は actor が無い・bot なら作らない', () => {
  const src = readFileSync(new URL('../app/api/g/lwdraft/[id]/route.ts', import.meta.url), 'utf8');
  const part = src.split('if (op === "gmail_draft")')[1];
  assert.ok(part.indexOf('!actor || actor === "bot"') < part.indexOf('createReplyGmailDraft'));
});
