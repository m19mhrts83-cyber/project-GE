import { test } from 'node:test';
import assert from 'node:assert/strict';
import { loadLib } from './load.mjs';

const r = loadLib('replySender');

test('既定は estate（受信箱が admin でも）', () => {
  const checks = [
    { key: 'estate', ok: true, email: 'e@example.com' },
    { key: 'admin', ok: true },
    { key: 'm19m', ok: false, reason: 'm19m のトークンが estate の物になっています' },
  ];
  assert.equal(r.defaultSender(checks), 'estate');
  assert.equal(r.defaultSender(null), 'estate');
  assert.equal(r.defaultSender([]), 'estate');
});

test('estate が送れない時だけ、送れる名義へ', () => {
  const checks = [
    { key: 'estate', ok: false, reason: 'estate のトークンが失効しています' },
    { key: 'admin', ok: true },
    { key: 'm19m', ok: false },
  ];
  assert.equal(r.defaultSender(checks), 'admin');
});

test('送れない名義は選べない・理由が出る。確認できない時は選べるまま未確認', () => {
  const opts = r.senderOptions([{ key: 'm19m', ok: false, reason: '未設定' }, { key: 'estate', ok: true }]);
  const m = opts.find((o) => o.k === 'm19m');
  assert.equal(m.usable, false);
  assert.equal(m.note, '未設定');
  assert.equal(opts.find((o) => o.k === 'estate').verified, true);
  assert.equal(r.senderOptions([{ key: 'estate', ok: true, email: 'e@example.com' }])[0].addr, 'e@example.com');
  const admin = opts.find((o) => o.k === 'admin');
  assert.equal(admin.usable, true);
  assert.equal(admin.note, '未確認');
  assert.equal(r.senderOptions(null)[0].note, '確認中');
});

test('受信箱の名前をそろえる', () => {
  assert.equal(r.normSender('livingsupport'), 'admin');
  assert.equal(r.normSender('mail_m19m'), 'm19m');
  assert.equal(r.normSender('x'), '');
  assert.equal(r.mailboxLabel('livingsupport'), 'admin（会社）');
});

test('一時エラーで確かめられない名義は選べるまま「未確認」。estate なら既定も estate のまま', () => {
  const checks = [{ key: 'estate', ok: false, unverified: true }, { key: 'admin', ok: true }];
  const e = r.senderOptions(checks).find((o) => o.k === 'estate');
  assert.equal(e.usable, true);
  assert.match(e.note, /未確認/);
  assert.equal(r.defaultSender(checks), 'estate');
});
