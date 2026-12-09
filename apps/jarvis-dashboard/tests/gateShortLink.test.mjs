import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import {
  GATE_SHORT_LINK_POST_SOURCE,
  handleGateShortLink,
  isLinkPreviewAgent,
} from '../lib/gateShortLink.ts';

// アイテム391: 物件ゲートの短縮リンクは GET/HEAD で確定しない。POST だけで確定する。

const ID = '00000000-0000-4000-8000-000000000001';
const SAFARI =
  'Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.0 Mobile/15E148 Safari/604.1';
const SLACKBOT = 'Slackbot-LinkExpanding 1.0 (+https://api.slack.com/robots)';

/** 署名: `good-<kind>` は通る、`old-<kind>` は期限切れ、それ以外は bad。 */
function makeDeps() {
  const state = { decision: null, calls: [] };
  const deps = {
    check: (dealId, kind, sig) => {
      if (dealId !== ID) return 'bad';
      if (sig === `good-${kind}`) return 'ok';
      if (sig === `old-${kind}`) return 'expired';
      return 'bad';
    },
    sign: (_dealId, kind) => `good-${kind}`,
    fetchDeal: async (dealId) => (dealId === ID ? { id: ID } : null),
    fetchEvents: async () => [],
    applyGate: async (dealId, action, source) => {
      state.calls.push({ dealId, action, source });
      // 既存の冪等: 2回目以降は「既に…」で状態は変えない
      if (state.decision === action) return { ok: true, message: '既に処理済' };
      state.decision = action;
      return { ok: true, message: 'ok', job_id: action === 'yes' ? 'job-1' : undefined };
    },
  };
  return { state, deps };
}

test('GET y/n は確認画面だけ返し、状態を変えない（人のブラウザでも）', async () => {
  for (const kind of ['y', 'n', 'yes', 'no']) {
    const { state, deps } = makeDeps();
    const action = kind.startsWith('y') ? 'yes' : 'no';
    const out = await handleGateShortLink(
      { method: 'GET', kind, id: ID, sig: `good-${action}`, userAgent: SAFARI },
      deps,
    );
    assert.equal(out.type, 'detail');
    assert.equal(out.pending, action);
    // 押したリンクの署名をそのまま form に、もう一方は新しく署名
    assert.equal(out.tokens[action], `good-${action}`);
    assert.equal(out.tokens.yes, 'good-yes');
    assert.equal(out.tokens.no, 'good-no');
    assert.equal(state.calls.length, 0);
    assert.equal(state.decision, null);
  }
});

test('GET はリンク展開（Slackbot）や User-Agent なしでも状態を変えない', async () => {
  for (const ua of [SLACKBOT, '', null, 'facebookexternalhit/1.1']) {
    const { state, deps } = makeDeps();
    await handleGateShortLink({ method: 'GET', kind: 'y', id: ID, sig: 'good-yes', userAgent: ua }, deps);
    assert.equal(state.calls.length, 0);
  }
});

test('HEAD や想定外のメソッドでは状態を変えない', async () => {
  for (const method of ['HEAD', 'PUT', 'OPTIONS']) {
    const { state, deps } = makeDeps();
    const out = await handleGateShortLink({ method, kind: 'y', id: ID, sig: 'good-yes', userAgent: SAFARI }, deps);
    assert.equal(out.type, 'error');
    assert.equal(state.calls.length, 0);
  }
});

test('POST y/n で初めて確定する（経路は slack_short_link_post）', async () => {
  for (const [kind, action] of [['y', 'yes'], ['n', 'no']]) {
    const { state, deps } = makeDeps();
    const out = await handleGateShortLink(
      { method: 'POST', kind, id: ID, sig: `good-${action}`, userAgent: SAFARI },
      deps,
    );
    assert.equal(out.type, 'applied');
    assert.equal(out.action, action);
    assert.deepEqual(state.calls, [{ dealId: ID, action, source: GATE_SHORT_LINK_POST_SOURCE }]);
    assert.equal(state.decision, action);
  }
});

test('POST でも署名なし・違う署名・期限切れ・y/n 取り違えでは変えない', async () => {
  const cases = [
    { kind: 'y', sig: null, want: 'bad' },
    { kind: 'y', sig: '', want: 'bad' },
    { kind: 'y', sig: 'forged', want: 'bad' },
    { kind: 'y', sig: 'old-yes', want: 'expired' },
    { kind: 'y', sig: 'good-no', want: 'bad' }, // No の署名で Yes は確定できない
    { kind: 'n', sig: 'good-yes', want: 'bad' },
  ];
  for (const c of cases) {
    const { state, deps } = makeDeps();
    const out = await handleGateShortLink({ method: 'POST', kind: c.kind, id: ID, sig: c.sig, userAgent: SAFARI }, deps);
    assert.equal(out.type, 'link_error', JSON.stringify(c));
    assert.equal(out.check, c.want);
    assert.equal(state.calls.length, 0);
  }
});

test('GET でも署名なし・期限切れは確認画面を出さない', async () => {
  const { state, deps } = makeDeps();
  const a = await handleGateShortLink({ method: 'GET', kind: 'y', id: ID, sig: null, userAgent: SAFARI }, deps);
  const b = await handleGateShortLink({ method: 'GET', kind: 'y', id: ID, sig: 'old-yes', userAgent: SAFARI }, deps);
  assert.equal(a.type, 'link_error');
  assert.equal(b.type, 'link_error');
  assert.equal(b.check, 'expired');
  assert.equal(state.calls.length, 0);
});

test('POST でもリンク展開・クローラーらしい User-Agent では確定しない', async () => {
  for (const ua of [SLACKBOT, 'Slackbot 1.0 (+https://api.slack.com/robots)', '', null, 'curl/8.4.0', 'python-requests/2.32']) {
    const { state, deps } = makeDeps();
    const out = await handleGateShortLink({ method: 'POST', kind: 'y', id: ID, sig: 'good-yes', userAgent: ua }, deps);
    assert.equal(out.type, 'error', String(ua));
    assert.equal(state.calls.length, 0);
  }
});

test('詳細リンク（d）は GET で表だけ、POST では確定しない', async () => {
  const { state, deps } = makeDeps();
  const g = await handleGateShortLink({ method: 'GET', kind: 'd', id: ID, sig: 'good-detail', userAgent: SAFARI }, deps);
  assert.equal(g.type, 'detail');
  assert.equal(g.pending, undefined);
  const p = await handleGateShortLink({ method: 'POST', kind: 'd', id: ID, sig: 'good-detail', userAgent: SAFARI }, deps);
  assert.equal(p.type, 'error');
  assert.equal(state.calls.length, 0);
});

test('二重 POST は既存の冪等の扱いに任せる（2回目も applyGate の「既に…」）', async () => {
  const { state, deps } = makeDeps();
  const req = { method: 'POST', kind: 'y', id: ID, sig: 'good-yes', userAgent: SAFARI };
  const a = await handleGateShortLink(req, deps);
  const b = await handleGateShortLink(req, deps);
  assert.equal(a.result.job_id, 'job-1');
  assert.match(b.result.message, /既に/);
  assert.equal(state.decision, 'yes');
});

test('deal_id が不正なら何もしない', async () => {
  const { state, deps } = makeDeps();
  const out = await handleGateShortLink({ method: 'POST', kind: 'y', id: 'x', sig: 'good-yes', userAgent: SAFARI }, deps);
  assert.equal(out.type, 'error');
  assert.equal(state.calls.length, 0);
});

test('人のブラウザはプレビュー扱いにしない', () => {
  assert.equal(isLinkPreviewAgent(SAFARI), false);
  assert.equal(
    isLinkPreviewAgent('Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131 Safari/537.36'),
    false,
  );
  assert.equal(isLinkPreviewAgent(SLACKBOT), true);
});

test('ルートの GET は applyGate を呼ばず、判断ページの確定ボタンは POST フォーム', () => {
  const route = readFileSync(new URL('../app/api/g/[kind]/[id]/route.ts', import.meta.url), 'utf8');
  const getSection = route.split('export async function GET', 2)[1].split('export async function POST', 1)[0];
  assert.ok(!getSection.includes('applyGate'));
  assert.ok(getSection.includes('method: "GET"'));
  const headSection = route.split('export async function HEAD', 2)[1];
  assert.ok(!headSection.includes('applyGate') && !headSection.includes('handleGateShortLink'));
  const lib = readFileSync(new URL('../lib/propertyGateAction.ts', import.meta.url), 'utf8');
  assert.match(lib, /<form method="POST" action="\/api\/g\/y\//);
  assert.match(lib, /<form method="POST" action="\/api\/g\/n\//);
  assert.ok(!/<a class="yes" href=/.test(lib));
});
