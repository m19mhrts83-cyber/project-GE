import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import vm from 'node:vm';
import { publicPromptLibrary } from '../lib/promptLibrary.ts';
import { PROMPT_LIBRARY_ENTRIES } from '../lib/promptLibraryData.ts';

const dir = new URL('../../../215_kamiooya/C1_cursor/1c_神・大家さん倶楽部_AI推進/神・大家さん倶楽部情報Q&Aチャットボット/', import.meta.url);
// プロンプト集タブ（2026-12-21）: スイッチが見える管理者だけ。「会員として見る」・会員・スイッチ無しでは出さない
function load({ role = 'master_admin', features = { prompt_library: { members: false } }, viewNew = true, asMember = false } = {}) {
  const store = new Map();
  const localStorage = { getItem: k => store.get(k) ?? null, setItem: (k, v) => store.set(k, v), removeItem: k => store.delete(k) };
  let listener = null;
  const list = { innerHTML: '', dataset: {}, addEventListener: (_, fn) => { listener = fn; } };
  const els = { promptLibraryList: list };
  const document = { getElementById: id => els[id] || null, addEventListener() {}, createElement: () => ({}) };
  const copied = [];
  const navigator = { clipboard: { writeText: async t => { copied.push(t); } } };
  const app = vm.runInNewContext(readFileSync(new URL('app.js', dir), 'utf8') + '\nApp;', { document, window: {}, console, URL, localStorage, Date, navigator });
  app.state.features = features;
  app.state.featureViewNew = viewNew;
  app.state.viewAsMember = asMember;
  app.state.currentUser = { email: 'x@example.test', role };
  const toasts = [];
  app.showToast = (m, t) => toasts.push([m, t]);
  app.apiClient = async (method, path) => { assert.equal(path, '/prompt-library'); return { entries: publicPromptLibrary(PROMPT_LIBRARY_ENTRIES) }; };
  return { app, list, click: btnAttr => listener({ target: { closest: () => ({ getAttribute: () => btnAttr }) } }), copied, toasts };
}

test('プロンプト集タブ: スイッチが見える管理者だけ。会員として見る・会員・スイッチ無し・今の版で見るでは出ない', () => {
  assert.equal(load().app.promptLibraryVisible(), true);
  assert.equal(load({ role: 'admin' }).app.promptLibraryVisible(), true);
  assert.equal(load({ asMember: true }).app.promptLibraryVisible(), false);
  assert.equal(load({ role: 'user' }).app.promptLibraryVisible(), false);
  assert.equal(load({ features: {} }).app.promptLibraryVisible(), false);
  assert.equal(load({ viewNew: false }).app.promptLibraryVisible(), false);
});

test('プロンプト集タブ: 8つの欄と見本を出し、コピーボタンで本文そのものを写す', async () => {
  const { app, list, click, copied, toasts } = load();
  await app.loadPromptLibrary();
  for (const h of ['版と更新日', '何が楽になるか', '向いている AI', '用意する物', '本文（［　］の所を埋める）', '2回目以降の聞き方', '答えの確かめ方', '使ってはいけない物', '入れた例', '出てきた例', '確かめた所']) assert.ok(list.innerHTML.includes(h), h);
  assert.equal((list.innerHTML.match(/data-prompt-copy=/g) || []).length, 4); // エリア調査1・周辺MAP2・募集1
  await click('1:1');
  assert.equal(copied[0], PROMPT_LIBRARY_ENTRIES[1].prompts[1].text);
  assert.equal(toasts[0][1], 'success');
  // 本文は画面に出す時に HTML として解釈させない
  assert.ok(!/<script/i.test(list.innerHTML));
});

test('プロンプト集タブ: 会員の見え方では読みに行かない', async () => {
  const { app, list } = load({ asMember: true });
  app.apiClient = async () => { throw new Error('呼ばない'); };
  await app.loadPromptLibrary();
  assert.equal(list.innerHTML, '');
});

test('プロンプト集タブ: 画面にタブと画面の場所がある（会員メニューの中・最初は隠す）', () => {
  const html = readFileSync(new URL('index.html', dir), 'utf8');
  assert.match(html, /id="promptLibraryTabBtn" data-screen="promptLibrary" class="screen-tab hidden/);
  assert.match(html, /id="promptLibraryScreen" class="screen-view hidden/);
});
