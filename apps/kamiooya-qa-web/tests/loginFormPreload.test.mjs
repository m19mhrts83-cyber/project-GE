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
