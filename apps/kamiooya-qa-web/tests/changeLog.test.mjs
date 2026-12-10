import test from 'node:test';
import assert from 'node:assert/strict';
import { createRaimoAuthGateway } from '../lib/raimoAuthGateway.ts';
import { changeLogAdminFor, publicChangeLog } from '../lib/changeLog.ts';

const origin = 'https://offline.example';
const owner = { id: 'o1', email: 'owner@example.test', role: 'user', status: 'approved', authVersion: '1' };
const other = { id: 'u2', email: 'member@example.test', role: 'user', status: 'approved', authVersion: '1' };
function gateway(stage) {
  const tokens = new Map([['a'.repeat(64), 'o1'], ['b'.repeat(64), 'u2']]);
  const handler = createRaimoAuthGateway({ origin, member: async id => ({ o1: owner, u2: other })[id] || null,
    sessions: { get: async t => tokens.has(t) ? { uid: tokens.get(t), authVersion: '1', expires: Date.now() + 60000 } : null, put: async () => {}, delete: async () => {} },
    authenticate: async () => null, allowLogin: async () => true, chatOwner: async () => null, forward: async () => ({}), attachmentSession: async () => ({}),
    featureFlags: async () => [{ feature: 'change_log', stage, owner_ids: ['owner@example.test'] }],
    listChangeLog: async () => [{ id: 9, visible: true, released_on: '2026-11-11', title: '動画の題名から番号を消しました', body: '根拠の一覧が読みやすくなります。', trigger: '松野さんのご意見' }] });
  return t => handler(new Request('https://g.example/change-log', { headers: { Origin: origin, Authorization: 'Bearer ' + t } }));
}

test('改善履歴: スイッチで見える人だけが読める。id や表示フラグは返さない', async () => {
  const get = gateway('owner');
  const ok = await get('a'.repeat(64));
  assert.equal(ok.status, 200);
  assert.deepEqual(await ok.json(), { entries: [{ released_on: '2026-11-11', title: '動画の題名から番号を消しました', body: '根拠の一覧が読みやすくなります。', trigger: '松野さんのご意見' }] });
  assert.equal((await get('b'.repeat(64))).status, 404);
  assert.equal((await gateway('off')('a'.repeat(64))).status, 404);
  assert.equal((await gateway('all')('b'.repeat(64))).status, 200);
});

test('改善履歴: 壊れた行は落とし、長さを切る', () => {
  assert.deepEqual(publicChangeLog([{ title: '' }, { released_on: 'x', title: 't'.repeat(200) }]).map(r => [r.released_on, r.title.length]), [['', 120]]);
  assert.deepEqual(publicChangeLog(null), []);
});

// 12/11 松野さん「会員の皆さんに見せる改善履歴と、管理者に見せる改善履歴を区分け」
function audienceGateway() {
  const admin = { id: 'a1', email: 'admin@example.test', role: 'admin', status: 'approved', authVersion: '1' };
  const member = { id: 'u2', email: 'member@example.test', role: 'user', status: 'approved', authVersion: '1' };
  const tokens = new Map([['c'.repeat(64), 'a1'], ['d'.repeat(64), 'u2']]);
  const asked = [];
  const rows = [
    { released_on: '2026-12-10', title: '承認の作り直し', body: '申込シートと照合します。', trigger: '', audience: 'admins' },
    { released_on: '2026-12-02', title: '講座を指定した要約', body: '', trigger: '', audience: 'members' },
    { released_on: '2026-11-20', title: '列が無い古い行', body: '', trigger: '' },
    { released_on: '2026-11-19', title: '知らない値', body: '', trigger: '', audience: 'staff' },
  ];
  const handler = createRaimoAuthGateway({ origin, member: async id => ({ a1: admin, u2: member })[id] || null,
    sessions: { get: async t => tokens.has(t) ? { uid: tokens.get(t), authVersion: '1', expires: Date.now() + 60000 } : null, put: async () => {}, delete: async () => {} },
    authenticate: async () => null, allowLogin: async () => true, chatOwner: async () => null, forward: async () => ({}), attachmentSession: async () => ({}),
    featureFlags: async () => [{ feature: 'change_log', stage: 'all', owner_ids: [] }],
    // DB 側の絞りを確かめるため、受け取った指定を記録し、わざと全部の行を返す（返事の側でも絞れているか）
    listChangeLog: async opts => { asked.push(opts); return rows; } });
  const get = t => handler(new Request('https://g.example/change-log', { headers: { Origin: origin, Authorization: 'Bearer ' + t } }));
  return { get, asked };
}

test('改善履歴: 会員には管理者向けの行を返さない（DB に頼らず返事の側でも絞る）', async () => {
  const { get, asked } = audienceGateway();
  const r = await get('d'.repeat(64));
  assert.equal(r.status, 200);
  const body = await r.json();
  assert.deepEqual(body.entries.map(e => e.title), ['講座を指定した要約', '列が無い古い行']);
  assert.ok(body.entries.every(e => !('admin_only' in e) && !('audience' in e)));
  assert.deepEqual(asked, [{ admin: false }]);
});

test('改善履歴: 管理者は両方見え、管理者向けの行に印が付く', async () => {
  const { get, asked } = audienceGateway();
  const body = await (await get('c'.repeat(64))).json();
  assert.deepEqual(body.entries.map(e => [e.title, e.admin_only === true]), [
    ['承認の作り直し', true], ['講座を指定した要約', false], ['列が無い古い行', false], ['知らない値', true],
  ]);
  assert.ok(body.entries.every(e => !('audience' in e)));
  assert.deepEqual(asked, [{ admin: true }]);
});

test('改善履歴: 役割の判定はサーバーの会員情報だけ', () => {
  assert.equal(changeLogAdminFor('admin'), true);
  assert.equal(changeLogAdminFor('master_admin'), true);
  assert.equal(changeLogAdminFor('user'), false);
  assert.equal(changeLogAdminFor(undefined), false);
  assert.deepEqual(publicChangeLog([{ title: 'x', audience: 'admins' }]), []);
});
