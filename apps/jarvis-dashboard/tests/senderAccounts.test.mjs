import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { markDuplicateSenders, pickDefaultSender, normalizeSender } from '../lib/gmail/senderAccounts.ts';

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
