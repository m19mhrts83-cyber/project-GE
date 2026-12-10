import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync, readdirSync } from 'node:fs';
import { handleConsultActionGet } from '../lib/consultActionLink.ts';
import { GATE_SHORT_LINK_POST_SOURCE, handleGateShortLink } from '../lib/gateShortLink.ts';

// アイテム400: 相談チャンネルの古いリンク GET /api/slack/consult-action は、開いただけでは確定しない。
// 確認画面のボタン（POST /api/g/y|n、署名・期限つき）で初めて確定する。

const ID = '00000000-0000-4000-8000-000000000001';
const SAFARI =
  'Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.0 Mobile/15E148 Safari/604.1';
const SLACKBOT = 'Slackbot-LinkExpanding 1.0 (+https://api.slack.com/robots)';
const SHARED = 'shared-token';

/** 共有トークンは SHARED だけ通る。署名: `good-<kind>` は通る、`old-<kind>` は期限切れ、それ以外は bad。 */
function makeDeps() {
  const state = { decision: null, calls: [] };
  const applyGate = async (dealId, action, source) => {
    state.calls.push({ dealId, action, source });
    // 既存の冪等: 2回目以降は「既に…」で状態は変えない
    if (state.decision === action) return { ok: true, message: '既に処理済' };
    state.decision = action;
    return { ok: true, message: 'ok', job_id: action === 'yes' ? 'job-1' : undefined };
  };
  const getDeps = {
    tokenOk: (t) => t === SHARED,
    sign: (_dealId, kind) => `good-${kind}`,
    fetchDeal: async (dealId) => (dealId === ID ? { id: ID } : null),
    fetchEvents: async () => [],
  };
  const postDeps = {
    check: (dealId, kind, sig) => {
      if (dealId !== ID) return 'bad';
      if (sig === `good-${kind}`) return 'ok';
      if (sig === `old-${kind}`) return 'expired';
      return 'bad';
    },
    sign: (_dealId, kind) => `good-${kind}`,
    fetchDeal: getDeps.fetchDeal,
    fetchEvents: getDeps.fetchEvents,
    applyGate,
  };
  return { state, getDeps, postDeps };
}

const post = (postDeps, action, sig, userAgent = SAFARI) =>
  handleGateShortLink({ method: 'POST', kind: action === 'yes' ? 'y' : 'n', id: ID, sig, userAgent }, postDeps);

test('GET は正しいトークンでも確認画面だけ返し、状態を変えない', async () => {
  for (const action of ['yes', 'no']) {
    const { state, getDeps } = makeDeps();
    const out = await handleConsultActionGet({ dealId: ID, action, token: SHARED }, getDeps);
    assert.equal(out.type, 'detail');
    assert.equal(out.pending, action);
    assert.deepEqual(out.tokens, { yes: 'good-yes', no: 'good-no' });
    assert.equal(state.calls.length, 0);
    assert.equal(state.decision, null);
  }
});

test('GET はトークンなし・違うトークン・不正な入力では画面も出さない', async () => {
  const cases = [
    [{ dealId: ID, action: 'yes', token: null }, 401],
    [{ dealId: ID, action: 'yes', token: '' }, 401],
    [{ dealId: ID, action: 'yes', token: 'forged' }, 401],
    [{ dealId: '', action: 'yes', token: SHARED }, 400],
    [{ dealId: ID, action: null, token: SHARED }, 400],
    [{ dealId: 'x', action: 'yes', token: SHARED }, 400],
  ];
  for (const [req, status] of cases) {
    const { state, getDeps } = makeDeps();
    const out = await handleConsultActionGet(req, getDeps);
    assert.equal(out.type, 'error', JSON.stringify(req));
    assert.equal(out.status, status);
    assert.equal(state.calls.length, 0);
  }
});

test('GET は署名の鍵が無いと確認画面を出さない（押しても失敗するボタンを出さない）', async () => {
  const { getDeps } = makeDeps();
  const out = await handleConsultActionGet(
    { dealId: ID, action: 'yes', token: SHARED },
    { ...getDeps, sign: () => '' },
  );
  assert.equal(out.type, 'error');
  assert.equal(out.status, 503);
});

test('確認画面のボタン（POST、署名つき）で初めて確定する', async () => {
  for (const action of ['yes', 'no']) {
    const { state, getDeps, postDeps } = makeDeps();
    const page = await handleConsultActionGet({ dealId: ID, action, token: SHARED }, getDeps);
    assert.equal(state.calls.length, 0);
    const out = await post(postDeps, action, page.tokens[action]);
    assert.equal(out.type, 'applied');
    assert.deepEqual(state.calls, [{ dealId: ID, action, source: GATE_SHORT_LINK_POST_SOURCE }]);
    assert.equal(state.decision, action);
  }
});

test('POST でも共有トークンだけ・署名なし・期限切れ・リンク展開では確定しない', async () => {
  const cases = [
    [SHARED, SAFARI], // 古いリンクの共有トークン（期限なし）は署名として通らない
    [null, SAFARI],
    ['', SAFARI],
    ['old-yes', SAFARI],
    ['good-no', SAFARI], // No の署名で Yes は確定できない
    ['good-yes', SLACKBOT],
    ['good-yes', ''],
  ];
  for (const [sig, ua] of cases) {
    const { state, postDeps } = makeDeps();
    const out = await post(postDeps, 'yes', sig, ua);
    assert.notEqual(out.type, 'applied', JSON.stringify([sig, ua]));
    assert.equal(state.calls.length, 0);
  }
});

test('二重 POST は既存の冪等の扱いに任せる', async () => {
  const { state, postDeps } = makeDeps();
  const a = await post(postDeps, 'yes', 'good-yes');
  const b = await post(postDeps, 'yes', 'good-yes');
  assert.equal(a.result.job_id, 'job-1');
  assert.match(b.result.message, /既に/);
  assert.equal(state.decision, 'yes');
});

test('route の GET/HEAD は applyGate を呼ばない', () => {
  const route = readFileSync(new URL('../app/api/slack/consult-action/route.ts', import.meta.url), 'utf8');
  const get = route.slice(route.indexOf('export async function GET('), route.indexOf('export async function POST('));
  assert.ok(get.length > 0);
  assert.match(get, /handleConsultActionGet/);
  assert.doesNotMatch(get, /applyGate\(/);
  const head = route.slice(route.indexOf('export async function HEAD('));
  assert.doesNotMatch(head, /applyGate\(/);
});

test('Slack に出す側は consult-action の GET リンクを作らない', () => {
  const dir = new URL('../../../scripts/', import.meta.url);
  const hits = readdirSync(dir)
    .filter((f) => f.endsWith('.py'))
    .filter((f) => {
      const src = readFileSync(new URL(f, dir), 'utf8');
      // 昔の形: base = ".../api/slack/consult-action" ＋ "deal_id=...&action=...&token=..."
      return /consult-action\?/.test(src) || (/consult-action/.test(src) && /deal_id=\{?/.test(src) && /&token=/.test(src));
    });
  assert.deepEqual(hits, []);
});
