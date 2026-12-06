import { test } from 'node:test';
import assert from 'node:assert/strict';
import { createHmac } from 'node:crypto';
import {
  checkLink,
  hmac10,
  sign,
  signingKey,
  signingKeyName,
  signLink,
  sigMatches,
  verifyKeys,
} from '../lib/actionKeys.ts';

const NOW = Date.UTC(2026, 10, 29, 0, 0, 0);
const legacyOnly = { PROPERTY_GATE_ACTION_TOKEN: 'gate-key' };
const split = { PROPERTY_GATE_ACTION_TOKEN: 'gate-key', MAIL_ACTION_TOKEN: 'mail-key' };

test('鍵がどれも空なら署名は空・照合は必ず拒否', () => {
  const env = {};
  assert.equal(signingKey('mail', env), '');
  assert.equal(sign('mail', 'ma:x:skip', env), '');
  assert.equal(signLink('mail', 'ma:x:skip', NOW, env), '');
  // 空の鍵で計算した署名でも通らない
  const forged = createHmac('sha256', '').update('ma:x:skip', 'utf8').digest('hex').slice(0, 10);
  assert.equal(sigMatches('mail', 'ma:x:skip', forged, env), false);
  assert.equal(checkLink('mail', 'ma:x:skip', forged, NOW, env), 'bad');
  assert.equal(checkLink('gate', 'd:yes', forged, NOW, env), 'bad');
});

test('窓口の鍵が無い間は物件ゲートの鍵で署名・照合（移行中）', () => {
  assert.equal(signingKeyName('mail', legacyOnly), 'PROPERTY_GATE_ACTION_TOKEN');
  const tok = signLink('mail', 'ma:x:skip', NOW, legacyOnly);
  assert.equal(checkLink('mail', 'ma:x:skip', tok, NOW, legacyOnly), 'ok');
});

test('窓口の鍵を入れると、それで署名し、古い鍵のリンクも照合できる', () => {
  assert.equal(signingKeyName('mail', split), 'MAIL_ACTION_TOKEN');
  assert.deepEqual(verifyKeys('mail', split), ['mail-key', 'gate-key']);
  const oldTok = signLink('mail', 'ma:x:skip', NOW, legacyOnly);
  assert.equal(checkLink('mail', 'ma:x:skip', oldTok, NOW, split), 'ok');
  // 新しい署名は窓口の鍵
  const tok = signLink('mail', 'ma:x:skip', NOW, split);
  const [sig, e] = tok.split('.');
  assert.equal(sig, hmac10('mail-key', `ma:x:skip:e${e}`));
});

test('ACTION_KEYS_STRICT=1 で予備の鍵を使わない', () => {
  const strict = { ...split, ACTION_KEYS_STRICT: '1' };
  assert.deepEqual(verifyKeys('mail', strict), ['mail-key']);
  const oldTok = signLink('mail', 'ma:x:skip', NOW, legacyOnly);
  assert.equal(checkLink('mail', 'ma:x:skip', oldTok, NOW, strict), 'bad');
  // 窓口の鍵が無い窓口は署名できない
  assert.equal(signingKey('vendor', strict), '');
  assert.equal(signingKey('s9', { PROPERTY_GATE_ACTION_TOKEN: 'g', ACTION_KEYS_STRICT: 'on' }), '');
});

test('他の窓口の鍵や Todoist のトークンでは照合しない', () => {
  const env = { MAIL_ACTION_TOKEN: 'mail-key', TODOIST_API_TOKEN: 'todo', TODOIST_313_ACTION_TOKEN: 't313' };
  assert.deepEqual(verifyKeys('t312', env), []);
  assert.deepEqual(verifyKeys('s9', env), []);
  const bySig = hmac10('todo', 't312:create:abc');
  assert.equal(sigMatches('t312', 't312:create:abc', bySig, env), false);
  const by313 = hmac10('t313', 't312:create:abc');
  assert.equal(sigMatches('t312', 't312:create:abc', by313, env), false);
});

test('期限: 期限内は ok、過ぎたら expired、期限を書き換えたら bad', () => {
  const tok = signLink('gate', 'id:yes', NOW, legacyOnly);
  assert.match(tok, /^[0-9a-f]{10}\.\d{10}$/);
  assert.equal(checkLink('gate', 'id:yes', tok, NOW + 13 * 86400_000, legacyOnly), 'ok');
  assert.equal(checkLink('gate', 'id:yes', tok, NOW + 15 * 86400_000, legacyOnly), 'expired');
  const [sig, e] = tok.split('.');
  assert.equal(checkLink('gate', 'id:yes', `${sig}.${Number(e) + 86400 * 30}`, NOW, legacyOnly), 'bad');
  // 別の操作・別の案件には使えない
  assert.equal(checkLink('gate', 'id:no', tok, NOW, legacyOnly), 'bad');
  assert.equal(checkLink('gate', 'other:yes', tok, NOW, legacyOnly), 'bad');
});

test('期限の無い古いリンクは移行中だけ通る', () => {
  const legacySig = hmac10('gate-key', 'id:yes');
  assert.equal(checkLink('gate', 'id:yes', legacySig, NOW, legacyOnly), 'ok');
  assert.equal(
    checkLink('gate', 'id:yes', legacySig, NOW, { ...legacyOnly, ACTION_LINK_REQUIRE_EXPIRY: '1' }),
    'bad',
  );
});

test('ACTION_LINK_TTL_DAYS で期限の日数を変えられる', () => {
  const tok = signLink('gate', 'id:yes', NOW, { ...legacyOnly, ACTION_LINK_TTL_DAYS: '2' });
  const e = Number(tok.split('.')[1]);
  assert.equal(e, Math.floor(NOW / 1000) + 2 * 86400);
});

test('形の崩れたトークンは bad', () => {
  for (const t of ['', null, 'zz', 'abcdefabcd.', 'abcdefabcd.12', 'abcdefabcd.1234567890.1', 'ABCDEFABCDX']) {
    assert.equal(checkLink('gate', 'id:yes', t, NOW, legacyOnly), 'bad', String(t));
  }
});

test('再ログインの窓口（relogin）は専用の鍵で署名し、秒単位の短い期限を付けられる（Python と同じ規則）', () => {
  const env = { ...legacyOnly, RELOGIN_ACTION_TOKEN: 'rl-key' };
  assert.equal(signingKeyName('relogin', env), 'RELOGIN_ACTION_TOKEN');
  const tok = signLink('relogin', 'rl:rl-abc:open', NOW, env, 1800);
  const [sig, exp] = tok.split('.');
  assert.equal(Number(exp), Math.floor(NOW / 1000) + 1800);
  assert.equal(sig, hmac10('rl-key', `rl:rl-abc:open:e${exp}`));
  assert.equal(checkLink('relogin', 'rl:rl-abc:open', tok, NOW + 1000 * 1799, env), 'ok');
  assert.equal(checkLink('relogin', 'rl:rl-abc:open', tok, NOW + 1000 * 1801, env), 'expired');
  // 別の動作・別の依頼には使えない
  assert.equal(checkLink('relogin', 'rl:rl-abc:later', tok, NOW, env), 'bad');
  assert.equal(checkLink('relogin', 'rl:rl-xyz:open', tok, NOW, env), 'bad');
  // ttlSec を渡さなければ従来どおり日数
  const old = signLink('relogin', 'rl:rl-abc:open', NOW, env);
  assert.equal(Number(old.split('.')[1]), Math.floor(NOW / 1000) + 14 * 86400);
});
