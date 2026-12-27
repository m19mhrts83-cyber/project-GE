// 登録人数の推移（2026-12-27、アイテム670）。データはすべて作り物。
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { registrationTrend, registeredDay } from '../lib/registrationStats.ts';
import { createRaimoAuthGateway } from '../lib/raimoAuthGateway.ts';
import { createProductionAdapter } from '../lib/raimoAuthAdapter.ts';
import { applicationKey } from '../lib/applicationAccess.ts';

const NOW = Date.parse('2026-12-27T01:00:00Z'); // 日本時間 12/27 10:00
const source = { daily: [{ day: '2026-12-26', total: 5, active: 3, pending: 1, stopped: 1, recorded_at: '2026-12-26T14:05:00Z' }],
  auto_approved_at: ['2026-12-26T15:30:00Z', '2026-12-26T14:59:00Z', '2026-12-20T00:00:00Z'] };

test('登録日: 時差の表記なしは日本時間のまま、表記ありは日本時間に直す', () => {
  assert.equal(registeredDay('2026-12-25 23:33:43'), '2026-12-25');
  assert.equal(registeredDay('2026-12-25T15:33:43Z'), '2026-12-26');
  assert.equal(registeredDay(null), null);
});

test('推移: 今日はその場の数、過去は記録、記録が無い日は null（0 と書かない）', () => {
  const t = registrationTrend([{ role: 'user', created_at: '2026-12-27 09:00:00' }, { role: 'admin', created_at: '2026-11-01 09:00:00' }, { role: 'user', stopped: true, created_at: '2026-12-25 09:00:00' }],
    [{ created_at: '2026-12-27 09:30:00' }], source, NOW, 5);
  assert.deepEqual(t.now, { total: 4, active: 2, pending: 1, stopped: 1, admins: 1 });
  assert.deepEqual(t.days.map(d => d.day), ['2026-12-27', '2026-12-26', '2026-12-25', '2026-12-24', '2026-12-23']);
  assert.deepEqual(t.days[0], { day: '2026-12-27', registered: 2, total: 4, active: 2, pending: 1, stopped: 1, auto_approved: 1 });
  assert.deepEqual(t.days[1], { day: '2026-12-26', registered: 0, total: 5, active: 3, pending: 1, stopped: 1, auto_approved: 1 });
  assert.deepEqual(t.days[2], { day: '2026-12-25', registered: 1, total: null, active: null, pending: null, stopped: null, auto_approved: null });
  assert.equal(t.recorded_from, '2026-12-26');
  assert.deepEqual(t.warnings, []);
  assert.match(registrationTrend([], [], source, NOW + 3 * 86400000).warnings[0], /36時間以上/);
  assert.match(registrationTrend([], [], null, NOW).warnings[0], /読めませんでした/);
  assert.equal(registrationTrend([], [], null, NOW).days.length, 30);
});

async function gateway(registrationDaily) {
  const origin = 'https://app.example';
  const users = { a1: { role: 'admin' }, m1: { role: 'user' }, m2: { role: 'user' } };
  const full = id => ({ id, email: id + '@example.test', member_no: id, name: '山田 太郎', status: 'approved', authVersion: '1', created_at: '2026-12-26 08:00:00', ...users[id] });
  const sessions = new Map();
  const left = await applicationKey('m2', 'm2@example.test');
  const handler = createRaimoAuthGateway({ origin, now: () => NOW, member: async id => full(id), authenticate: async mail => full(mail.split('@')[0]),
    sessions: { get: async t => sessions.get(t) || null, put: async (t, s) => { sessions.set(t, s); }, delete: async () => {} }, allowLogin: async () => true,
    chatOwner: async () => null, attachmentSession: async () => ({}), registrationDaily,
    application: { entries: async () => new Map([[left, { key_hash: left, state: 'withdrawn', inactive_since: '2026-11-10' }]]), stats: async () => ({ rows: [], meta: null }) },
    forward: async (m, p) => p === '/admin/users' ? { users: Object.keys(users).map(full) } : p === '/admin/users/pending' ? { users: [{ ...full('m1'), id: 'p1', status: 'pending' }] } : {} });
  return async id => {
    // ログインの窓口は停止中の人を断るので、セッションは直接置く
    const token = (id === 'a1' ? 'a' : 'b').repeat(64);
    sessions.set(token, { uid: id, authVersion: '1', expires: NOW + 3600000 });
    return handler(new Request('https://g.example/admin/registration-stats', { headers: { Origin: origin, Authorization: 'Bearer ' + token } }));
  };
}

test('窓口: 管理者だけ・件数だけ。記録の表が読めなくても今日の数は出す', async () => {
  const asked = [];
  const call = await gateway(async since => { asked.push(since); return source; });
  const r = await call('a1');
  assert.equal(r.status, 200);
  const body = await r.json();
  assert.deepEqual(body.now, { total: 4, active: 2, pending: 1, stopped: 1, admins: 1 });
  assert.deepEqual(asked, ['2026-11-28']);
  assert.equal(body.days.at(-1).day, '2026-11-28');
  assert.equal(/example\.test|山田|"id"|member_no/.test(JSON.stringify(body)), false);
  assert.equal((await call('m1')).status, 403);
  const down = await (await gateway(async () => { throw new Error('down'); }))('a1');
  assert.equal(down.status, 200);
  assert.equal((await down.json()).warnings.length, 1);
});

test('登録の瞬間の自動承認は時刻だけ残し、残せなくても承認の結果は変えない', async () => {
  for (const ok of [true, false]) {
    const posts = [];
    const key = await applicationKey('123', 'new@example.test');
    const c = { origin: 'https://app.example', raimoBase: 'https://app.example/miniAppApi/test', projectUrl: 'https://fixture.supabase.co', serviceKey: 's', gatewaySecret: 'g'.repeat(40), proxySecret: 'p'.repeat(40) };
    const { deps } = createProductionAdapter(c, async () => false, async p => p, async (url, o = {}) => {
      const p = new URL(url).pathname;
      if (p.endsWith('/qa_registration_auto_approvals')) { posts.push(o.body); return new Response(ok ? '' : 'x', { status: ok ? 201 : 404 }); }
      if (p.endsWith('/raimo_auth_take_limit')) return Response.json(true);
      if (p.endsWith('/qa_feature_flags')) return Response.json([{ feature: 'auto_approval', stage: 'all', owner_ids: [], reviewer_ids: [] }]);
      if (p.endsWith('/qa_application_entries')) return Response.json([{ key_hash: key, state: 'paid' }]);
      if (p.endsWith('/auth/register')) return Response.json({ id: 'u9' });
      if (p.endsWith('/auth-user/email')) return Response.json({ user: { id: 'u9', email: 'new@example.test', status: 'pending', role: 'user' } });
      if (p.includes('/read/admin/users')) return Response.json({ users: [] });
      return Response.json({ ok: true });
    });
    const r = await deps.publicAction('/auth/register', { email: 'new@example.test', password_hash: 'password-123', member_no: '123', name: '山田 太郎', prefecture: '東京都' });
    assert.equal(r.auto_approved, 'true');
    assert.deepEqual(posts, ['{}']);
  }
});

test('画面: ユーザ一覧に置き、記録が無い日は「—」と書く', () => {
  const dir = new URL('../../../215_kamiooya/C1_cursor/1c_神・大家さん倶楽部_AI推進/神・大家さん倶楽部情報Q&Aチャットボット/', import.meta.url);
  const appJs = readFileSync(new URL('app.js', dir), 'utf8'), html = readFileSync(new URL('index.html', dir), 'utf8');
  const list = html.slice(html.indexOf('id="adminUserListScreen"'), html.indexOf('id="approvedUsersTableBody"'));
  assert.match(list, /id="registrationStatsCard"/);
  assert.match(appJs, /'\/admin\/registration-stats'/);
  const src = appJs.match(/  registrationStatsHtml: \(s\) => \{[\s\S]*?\n  \},\n/)[0];
  const render = new Function('App', 'return {' + src + '}.registrationStatsHtml;')({ escapeHtml: String });
  const out = render(registrationTrend([{ role: 'user', created_at: '2026-12-27 09:00:00' }], [], source, NOW, 3));
  assert.match(out, /全体 1 人（有効 1・承認待ち 0・停止中 0）/);
  assert.match(out, /12\/27（今）/);
  assert.match(out, /12\/25<\/th><td class="p-2 text-right">0<\/td><td class="p-2 text-right">—/);
  assert.match(out, /12\/26 から記録/);
});
