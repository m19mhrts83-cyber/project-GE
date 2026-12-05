import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';

// app.js の読込前にログインを押しても、ライモの / へページごと POST しない（2026-12-02、#800 の副作用の直し）。
const dir = new URL('../../../215_kamiooya/C1_cursor/1c_神・大家さん倶楽部_AI推進/神・大家さん倶楽部情報Q&Aチャットボット/', import.meta.url);
const html = readFileSync(new URL('index.html', dir), 'utf8');
const js = readFileSync(new URL('app.js', dir), 'utf8');
const form = html.match(/<form id="loginForm"[^>]*>[\s\S]*?<\/form>/)[0];
const formTag = form.match(/<form[^>]*>/)[0];

test('ログインフォームは HTML だけで送信を止める', () => {
  assert.match(formTag, /onsubmit="event\.preventDefault\(\);"/);
});

test('ログインボタンは JS 準備前は押せず、submit 処理を付けた後に有効化する', () => {
  assert.match(form, /<button id="loginSubmitBtn" type="submit" disabled /);
  const bind = js.indexOf("App.elements.loginForm.addEventListener('submit', App.handleLogin);");
  const enable = js.indexOf('App.elements.loginSubmitBtn.disabled = false;');
  assert.ok(bind > 0 && enable > bind);
});

test('1Password の自動入力の手掛かり（name・autocomplete・label）は残す', () => {
  assert.match(form, /<label for="loginEmail"/);
  assert.match(form, /name="username"[^>]*autocomplete="username"/);
  assert.match(form, /<label for="loginPassword"/);
  assert.match(form, /name="password"[^>]*autocomplete="current-password"/);
});

test('app.js が遅い・失敗した時は「読み込み中」と再読み込みの案内を出し、準備後に消す', () => {
  assert.match(form, /<button id="loginSubmitBtn"[^>]*>\s*読み込み中…\s*<\/button>/);
  assert.match(form, /<div id="loginLoadSlow" class="hidden[^"]*"[\s\S]*?onclick="location\.reload\(\)"/);
  assert.match(form, /setTimeout\([\s\S]*?loginLoadSlow[\s\S]*?15000\)/);
  assert.match(js, /loginSubmitBtn\.textContent = 'ログイン';/);
  assert.match(js, /getElementById\('loginLoadSlow'\)/);
});

test('ログインの通信は 30 秒で打ち切り、案内を出す', () => {
  assert.match(js, /setTimeout\(\(\) => loginAbort\.abort\(\), 30000\)/);
  assert.match(js, /AbortError'\) throw new Error\('通信に時間がかかっています/);
});

test('管理者の一覧は「処理中です」の覆いの外で読む', () => {
  const body = js.slice(js.indexOf('  refreshInitialData: async () => {'), js.indexOf('  logout: () => {'));
  const release = body.indexOf('App.setLoading(false);');
  assert.ok(release > 0 && body.indexOf('await App.loadApprovedUsers();') > release);
});

test('ログイン画面に画面と動作の版を出し、版は index.html と app.js でそろえる', () => {
  const htmlBuild = (html.match(/data-html-build="([0-9a-z]+)"/) || [])[1];
  const jsBuild = (js.match(/BUILD: '([0-9a-z]+)'/) || [])[1];
  assert.ok(htmlBuild && jsBuild);
  assert.equal(htmlBuild, jsBuild);
  assert.match(js, /App\.authGatewayBase \+ '\/features'/);
});

test('版と通信の表示は ?diag=1 で開いた端末だけ（ほかの人には出さず、通信の確認も送らない）', () => {
  assert.match(html, /<p id="buildLabel" class="hidden /);
  assert.match(js, /if \(!label \|\| !App\.diagEnabled\(\)\) return;/);
  assert.match(js, /get\('diag'\)/);
});
