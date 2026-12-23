// 登録・承認メール（GAS gas/registration_notify/Code.gs）の送信元の切り替え（2026-12-23）。
// GAS の MailApp / GmailApp / PropertiesService を偽物にして、Code.gs をそのまま vm で動かす。アドレスはすべて作り物。
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import vm from 'node:vm';

const code = readFileSync(new URL('../../../215_kamiooya/C1_cursor/1c_神・大家さん倶楽部_AI推進/神・大家さん倶楽部情報Q&Aチャットボット/gas/registration_notify/Code.gs', import.meta.url), 'utf8');

function run(props, aliases, body) {
  const sent = { mail: [], gmail: [] };
  const ctx = {
    console: { warn() {}, log() {} },
    PropertiesService: { getScriptProperties: () => ({ getProperty: k => (k in props ? props[k] : null) }) },
    MailApp: { sendEmail: m => sent.mail.push(m) },
    GmailApp: { getAliases: () => aliases, sendEmail: (to, subject, text, opts) => sent.gmail.push({ to, subject, text, ...opts }) },
    ContentService: { createTextOutput: t => ({ setMimeType: () => JSON.parse(t) }), MimeType: { JSON: 'json' } },
  };
  vm.createContext(ctx);
  vm.runInContext(code, ctx);
  const out = ctx.doPost({ postData: { contents: JSON.stringify(body) } });
  return { out, sent };
}
const base = { SHARED_SECRET: 's', APP_URL: 'https://app.example.test', REPLY_TO: 'office@example.test' };
const approval = { secret: 's', type: 'approval', email: 'member@example.test' };

test('FROM_ADDRESS なし: 今までどおり MailApp（送信元は実行アカウント）・差出人名と返信先つき', () => {
  const { out, sent } = run(base, [], approval);
  assert.equal(out.ok, true);
  assert.equal(sent.gmail.length, 0);
  assert.equal(sent.mail.length, 1);
  assert.equal(sent.mail[0].name, '神・大家さん倶楽部 事務局');
  assert.equal(sent.mail[0].replyTo, 'office@example.test');
  assert.equal(sent.mail[0].subject, '【神大家AIナビ】登録が承認されました');
});

test('FROM_ADDRESS が別名に登録済み: GmailApp で from を付けて送る（件名・本文・HTML・差出人名・返信先は同じ）', () => {
  const { out, sent } = run({ ...base, FROM_ADDRESS: ' Office@Example.test ' }, ['office@example.test'], approval);
  assert.equal(out.ok, true);
  assert.equal(sent.mail.length, 0);
  assert.equal(sent.gmail.length, 1);
  const g = sent.gmail[0];
  assert.equal(g.from, 'Office@Example.test');
  assert.equal(g.to, 'member@example.test');
  assert.equal(g.name, '神・大家さん倶楽部 事務局');
  assert.equal(g.replyTo, 'office@example.test');
  assert.ok(g.htmlBody.includes('https://app.example.test'));
  assert.ok(g.text.includes('承認が完了しました'));
});

test('FROM_ADDRESS が別名に無い: 送信は止めず MailApp で送る（受付・承認のメールを落とさない）', () => {
  const { out, sent } = run({ ...base, FROM_ADDRESS: 'office@example.test' }, ['other@example.test'], { ...approval, type: 'received' });
  assert.equal(out.ok, true);
  assert.equal(sent.gmail.length, 0);
  assert.equal(sent.mail.length, 1);
  assert.equal(sent.mail[0].subject, '【神大家AIナビ】登録を受け付けました');
});
