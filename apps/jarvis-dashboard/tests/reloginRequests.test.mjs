import { test } from 'node:test';
import assert from 'node:assert/strict';
import { signLink } from '../lib/actionKeys.ts';
import {
  cleanAnswer,
  esc,
  isRequestId,
  linkOk,
  macUnresponsive,
  parseAction,
  renderConfirmPage,
  renderOpenPage,
  safeImage,
  transition,
} from '../lib/reloginRequests.ts';

const NOW = Date.UTC(2026, 11, 7, 0, 0, 0);
const env = { RELOGIN_ACTION_TOKEN: 'rl-key' };
const ID = 'rl-0123456789abcdef';
const row = (over = {}) => ({
  id: ID, site: 'mufg_ap', label: 'MUFG アパート経営', kind: 'otp', state: 'waiting',
  expires_at: new Date(NOW + 3600_000).toISOString(), prompt_image: null, prompt_hint: null, result: null, updated_at: null, ...over,
});
const ctx = { url: `https://d.example/api/g/relogin/open/${ID}`, token: 'tok', nowMs: NOW };

test('リンク: 署名・期限・動作・依頼が合う時だけ ok。期限の無い古い形式は受けない', () => {
  const tok = signLink('relogin', `rl:${ID}:open`, NOW, env, 1800);
  assert.equal(linkOk(ID, 'open', tok, NOW, env), 'ok');
  assert.equal(linkOk(ID, 'open', tok, NOW + 1801_000, env), 'expired');
  assert.equal(linkOk(ID, 'later', tok, NOW, env), 'bad');
  assert.equal(linkOk('rl-ffffffffffffffff', 'open', tok, NOW, env), 'bad');
  assert.equal(linkOk(ID, 'open', tok.split('.')[0], NOW, env), 'bad'); // 期限なし
  assert.equal(linkOk(ID, 'open', '', NOW, env), 'bad');
  assert.equal(linkOk(ID, 'open', tok, NOW, {}), 'bad'); // 鍵が無い
});

test('動作名と依頼 id の形', () => {
  assert.equal(parseAction('open'), 'open');
  assert.equal(parseAction('start'), null);
  assert.equal(isRequestId(ID), true);
  for (const x of ['', 'rl-xyz', 'rl-0123456789abcdeg', '../x', 'RL-0123456789abcdef']) assert.equal(isRequestId(x), false, x);
});

test('入力値: コードは数字4〜10桁・画像文字は英数字3〜12。全角は半角に・空白は除く。それ以外は保存しない', () => {
  assert.equal(cleanAnswer('otp', ' ４８２ ９１３ '), '482913');
  assert.equal(cleanAnswer('otp', '12'), null);
  assert.equal(cleanAnswer('otp', '12ab56'), null);
  assert.equal(cleanAnswer('captcha', 'aB3dE'), 'aB3dE');
  assert.equal(cleanAnswer('captcha', 'ab'), null);
  assert.equal(cleanAnswer('captcha', 'ab!cd'), null);
  // パスワード等の種類は受けない
  for (const k of ['password', 'app_otp', 'secret_question', '']) assert.equal(cleanAnswer(k, '123456'), null, k);
});

test('画像は base64 の形だけ通す', () => {
  assert.equal(safeImage('iVBORw0KGgoAAAANSUhEUgAAAAUA'), 'iVBORw0KGgoAAAANSUhEUgAAAAUA');
  assert.equal(safeImage('<script>alert(1)</script>'), null);
  assert.equal(safeImage('"onerror="x'), null);
  assert.equal(safeImage(null), null);
});

test('状態遷移: from の条件つき。answer は awaiting_input からだけ・手動は開いている全状態から答えと画像を消す', () => {
  const s = transition('start', 'T');
  assert.deepEqual([...s.from], ['waiting']);
  assert.equal(s.patch.state, 'start_requested');
  const a = transition('answer', 'T', { answer: '482913' });
  assert.deepEqual([...a.from], ['awaiting_input']);
  assert.equal(a.patch.answer, '482913');
  assert.equal(transition('later', 'T').patch.state, 'later');
  const m = transition('manual', 'T');
  assert.ok(m.from.includes('awaiting_input') && m.from.includes('start_requested'));
  assert.equal(m.patch.answer, null);
  assert.equal(m.patch.prompt_image, null);
  assert.equal(transition('reset_unresponsive', 'T').patch.state, 'waiting');
});

test('Mac が応答しない判定: start_requested のまま 3 分超', () => {
  const t = new Date(NOW - 200_000).toISOString();
  assert.equal(macUnresponsive({ state: 'start_requested', updated_at: t }, NOW), true);
  assert.equal(macUnresponsive({ state: 'start_requested', updated_at: new Date(NOW - 60_000).toISOString() }, NOW), false);
  assert.equal(macUnresponsive({ state: 'waiting', updated_at: t }, NOW), false);
  assert.equal(macUnresponsive({ state: 'start_requested', updated_at: null }, NOW), false);
});

test('ページ: 待ち→［今やる］のフォーム（POST）。開くだけでは実行しない', () => {
  const h = renderOpenPage(row(), ctx);
  assert.match(h, /method="post"/);
  assert.match(h, /name="intent" value="start"/);
  assert.match(h, /今やる/);
  assert.doesNotMatch(h, /name="answer"/);
  assert.doesNotMatch(h, /type="password"/);
});

test('ページ: 入力待ち(otp)は数字の入力欄だけ・画像文字は画像つき・どちらもパスワード欄は無い', () => {
  const otp = renderOpenPage(row({ state: 'awaiting_input' }), ctx);
  assert.match(otp, /name="answer"/);
  assert.match(otp, /inputmode="numeric"/);
  assert.match(otp, /autocomplete="one-time-code"/);
  assert.doesNotMatch(otp, /type="password"/);
  const cap = renderOpenPage(row({ kind: 'captcha', state: 'awaiting_input', prompt_image: 'iVBORw0KGgoAAAANSUhEUgAAAAUA', prompt_hint: '英数字5文字' }), ctx);
  assert.match(cap, /src="data:image\/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAUA"/);
  assert.match(cap, /英数字5文字/);
  // 壊れた画像文字列は出さない
  const bad = renderOpenPage(row({ kind: 'captcha', state: 'awaiting_input', prompt_image: '"><script>x</script>' }), ctx);
  assert.doesNotMatch(bad, /<script>x/);
  assert.doesNotMatch(bad, /<img/);
});

test('ページ: 実行中は自動更新・終わりは文言だけ・期限切れは入力させない', () => {
  assert.match(renderOpenPage(row({ state: 'start_requested' }), ctx), /http-equiv="refresh"/);
  assert.match(renderOpenPage(row({ state: 'input_received' }), ctx), /http-equiv="refresh"/);
  assert.match(renderOpenPage(row({ state: 'done' }), ctx), /通りました/);
  assert.match(renderOpenPage(row({ state: 'failed', result: 'limit' }), ctx), /上限/);
  const late = renderOpenPage(row({ state: 'awaiting_input', expires_at: new Date(NOW - 1000).toISOString() }), ctx);
  assert.match(late, /時間切れ/);
  assert.doesNotMatch(late, /name="answer"/);
});

test('ページ: 分からない画面などの入れる物が無い依頼には［今やる］を出さない', () => {
  const h = renderOpenPage(row({ kind: 'unknown_screen' }), ctx);
  assert.doesNotMatch(h, /name="intent" value="start"/);
  assert.match(h, /手動にする/);
});

test('ページ: 値は出さない・HTML は無害化', () => {
  const h = renderOpenPage(row({ label: '<b>x</b>"&' }), ctx);
  assert.doesNotMatch(h, /<b>x<\/b>/);
  assert.equal(esc(`<>"'&`), '&lt;&gt;&quot;&#39;&amp;');
});

test('確認ページ: あとで／手動は POST の確認。閉じた依頼には押せない', () => {
  const later = renderConfirmPage(row(), 'later', { url: 'u', token: 't' });
  assert.match(later, /name="intent" value="confirm"/);
  assert.match(renderConfirmPage(row({ state: 'done' }), 'manual', { url: 'u', token: 't' }), /もう閉じています/);
});
