// 承認メールの文面を Raimo の API（notifyApproval）から渡す（2026-12-25 運営の文面変更 B 案2）。
// Code.gs をそのまま vm で動かし、文面を渡した時・渡さない時・形が合わない時を確かめる。アドレスはすべて作り物。
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import vm from 'node:vm';

const dir = new URL('../../../215_kamiooya/C1_cursor/1c_神・大家さん倶楽部_AI推進/神・大家さん倶楽部情報Q&Aチャットボット/', import.meta.url);
const code = readFileSync(new URL('gas/registration_notify/Code.gs', dir), 'utf8');
const yaml = readFileSync(new URL('WeStudy_API_secret_admin_upgrade.yaml', dir), 'utf8');

function run(body, props = { SHARED_SECRET: 's', APP_URL: 'https://app.example.test' }) {
  const sent = [];
  const ctx = {
    console: { warn() {}, log() {} },
    PropertiesService: { getScriptProperties: () => ({ getProperty: k => (k in props ? props[k] : null) }) },
    MailApp: { sendEmail: m => sent.push(m) },
    GmailApp: { getAliases: () => [], sendEmail() { throw new Error('unexpected'); } },
    ContentService: { createTextOutput: t => ({ setMimeType: () => JSON.parse(t) }), MimeType: { JSON: 'json' } },
  };
  vm.createContext(ctx);
  vm.runInContext(code, ctx);
  return { out: ctx.doPost({ postData: { contents: JSON.stringify(body) } }), sent, ctx };
}
const approval = { secret: 's', type: 'approval', email: 'member@example.test' };

// YAML の notifyApproval から件名と本文を取り出す（式は "'…'" の形）
function yamlText() {
  const block = yaml.slice(yaml.indexOf('- name: notifyApproval'), yaml.indexOf('- name: notifyRejection'));
  const pick = key => block.match(new RegExp(key + `: "'(.*)'"`))[1];
  return { subject: pick('subject'), body: pick('body_text') };
}
const expectedPlain = [
  'お申し込みありがとうございます。\n神大家AIナビへのご登録が完了いたしました。\n以下のURLよりログインのうえ、神大家AIナビをご利用ください。',
  '■神大家AIナビ\nhttps://app.example.test',
  '今後の神大家の活動に、ぜひご活用ください。',
  '（このメールは自動送信です）',
].join('\n\n');

test('YAML の文面を渡すとその文面で送る（Raimo が \\n をそのまま渡しても、改行に直して渡しても同じ）', () => {
  const { subject, body } = yamlText();
  assert.equal(subject, '【神大家AIナビ】ご登録完了のお知らせ');
  // YAML の "\\n" は Raimo の式の中で「\n」。そのまま2文字で届く場合と、改行で届く場合の両方
  for (const bodyText of [body.replace(/\\\\n/g, '\\n'), body.replace(/\\\\n/g, '\n')]) {
    const { out, sent } = run({ ...approval, subject, body_text: bodyText });
    assert.equal(out.ok, true);
    assert.equal(out.text, 'custom');
    assert.equal(sent.length, 1);
    assert.equal(sent[0].subject, '【神大家AIナビ】ご登録完了のお知らせ');
    assert.equal(sent[0].body, expectedPlain);
    assert.match(sent[0].htmlBody, /■神大家AIナビ<br><a href="https:\/\/app\.example\.test"/);
    assert.equal(sent[0].htmlBody.includes('{{APP_URL}}'), false);
    assert.equal(sent[0].name, '神・大家さん倶楽部 事務局');
  }
});

test('文面を渡さない時（今の YAML のまま）は既定の文面で送る', () => {
  const { out, sent } = run(approval);
  assert.equal(out.text, 'default');
  assert.equal(sent[0].subject, '【神大家AIナビ】登録が承認されました');
});

test('形が合わない文面は使わず既定の文面で送る（URLの印なし・件名が空や複数行・長すぎ・文字列でない）', () => {
  const good = { subject: '件名', body_text: '本文\n{{APP_URL}}' };
  const bad = [
    { ...good, body_text: 'URLの印がない本文' },
    { ...good, subject: '' },
    { ...good, subject: '1行目\n2行目' },
    { ...good, subject: 'あ'.repeat(151) },
    { ...good, body_text: 'あ'.repeat(3000) + '{{APP_URL}}' },
    { ...good, body_text: ['本文', '{{APP_URL}}'] },
  ];
  for (const b of bad) {
    const { out, sent } = run({ ...approval, ...b });
    assert.equal(out.text, 'default', JSON.stringify(b).slice(0, 40));
    assert.equal(sent[0].subject, '【神大家AIナビ】登録が承認されました');
  }
  assert.equal(run({ ...approval, ...good }).out.text, 'custom');
});

test('合言葉が違えば文面があっても送らない。承認以外の種類は文面を受け取らない', () => {
  const { out, sent } = run({ ...approval, secret: 'x', subject: '件名', body_text: '{{APP_URL}}' });
  assert.equal(out.ok, false);
  assert.equal(sent.length, 0);
  const r = run({ secret: 's', type: 'rejection', email: 'member@example.test', subject: '件名', body_text: '{{APP_URL}}' });
  assert.equal(r.sent[0].subject, '【神大家AIナビ】登録申請が却下されました');
});

test('本文の途中の {{APP_URL}} は文字のURLに置き換え、HTML は文字を無害化する', () => {
  const { sent } = run({ ...approval, subject: '件名', body_text: 'こちら→{{APP_URL}} から\n\n<b>注意</b>' });
  assert.equal(sent[0].body, 'こちら→https://app.example.test から\n\n<b>注意</b>');
  assert.match(sent[0].htmlBody, /&lt;b&gt;注意&lt;\/b&gt;/);
});

test('ブラウザで開いた時に、文面を受け取れる版か分かる', () => {
  const { ctx } = run(approval);
  assert.equal(ctx.doGet().approval_text, 'post');
});
