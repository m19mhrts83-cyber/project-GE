// 申込シートとの照合・自動承認・退会/未払いの停止・月初の件数（案A、2026-12-09 第5回運営協議）。
// データはすべて作り物（実在の会員の番号・メールは使わない）。
import test from 'node:test';
import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import { fileURLToPath } from 'node:url';
import { createProductionAdapter } from '../lib/raimoAuthAdapter.ts';
import { createRaimoAuthGateway } from '../lib/raimoAuthGateway.ts';
import { applicationKey, normalizeEmail, stopFrom, isStopped, accessView, monthlyStats, firstOfNextMonth, jstDate } from '../lib/applicationAccess.ts';

const script = fileURLToPath(new URL('../../../scripts/kamiooya_application_sync.py', import.meta.url));
const T = iso => Date.parse(iso);

test('キー: 全角・先頭0・大文字・前後の空白の違いは同じ扱い。番号かメールが違えば別', async () => {
  assert.equal(normalizeEmail(' Ｔａｒｏ@Example.TEST '), 'taro@example.test');
  assert.equal(await applicationKey('０１２３', ' Taro@Example.test'), await applicationKey('123', 'taro@example.test'));
  assert.notEqual(await applicationKey('123', 'taro@example.test'), await applicationKey('124', 'taro@example.test'));
  assert.notEqual(await applicationKey('123', 'taro@example.test'), await applicationKey('123', 'jiro@example.test'));
});

test('同期スクリプト（Python）と照合（TS）のキー・振り分けが一致する', async () => {
  const py = `import importlib.util,sys,json
spec=importlib.util.spec_from_file_location('s',${JSON.stringify(script)});m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m)
conf=m.load_status_config()
rows=[['登録ID','姓','名','セイ','メイ','会員番号','メールアドレス','ご連絡先電話番号','登録日時','IPアドレス','ブラウザ','リファラー','ステータス','支払い開始日'],
['1','山','田','','','０１２３',' Taro@Example.test','','2026/11/03 10:00:00','','','','支払い済み ',''],
['2','佐','藤','','','456','hana@example.test','','2026-12-01 09:00','','','','滞納',''],
['3','鈴','木','','','789','ichi@example.test','','','','','','',''],
['4','','','','','','nobody@example.test','','','','','','支払い済み',''],
['5','佐','藤','','','456','hana@example.test','','2026-12-05 09:00','','','','退会','']]
r=m.entries_from_rows(rows,conf)
assert [m.classify(x,conf) for x in ['支払い済み','滞納','退会','','使用中','未払い','退会処理完了']]==['paid','unpaid','withdrawn','unknown','unknown','unknown','unknown']
print(json.dumps(sorted([[e['key_hash'],e['state'],e['status_label'],e['applied_on']] for e in r['entries']])+[r['skipped']]))`;
  let out;
  try { out = JSON.parse(execFileSync('python3', ['-I', '-c', py], { encoding: 'utf8' })); } catch (e) { if (e.code === 'ENOENT') return; throw e; }
  const skipped = out.pop();
  const expected = [
    [await applicationKey('123', 'taro@example.test'), 'paid', '支払い済み', '2026-11-03'],
    [await applicationKey('456', 'hana@example.test'), 'withdrawn', '退会', '2026-12-05'], // 同じキーは後の行（新しい登録日時）
    [await applicationKey('789', 'ichi@example.test'), 'unknown', '', null],
  ].sort((a, b) => (a[0] < b[0] ? -1 : 1));
  assert.deepEqual(out, expected);
  assert.equal(skipped, 1); // 番号の無い行は数えない
});

test('停止: 退会・（一度支払った人の）未払いは当月末まで使え、翌月1日から止まる。戻れば再開', () => {
  assert.equal(firstOfNextMonth('2026-12-15'), '2027-01-01');
  assert.equal(firstOfNextMonth('2027-01-31'), '2027-02-01');
  const withdrawn = { key_hash: 'k', state: 'withdrawn', inactive_since: '2026-12-15', ever_paid: true };
  assert.equal(stopFrom(withdrawn), '2027-01-01');
  assert.equal(isStopped(withdrawn, T('2026-12-31T14:59:00Z')), false); // 12/31 23:59 JST は使える
  assert.equal(isStopped(withdrawn, T('2026-12-31T15:00:00Z')), true);  // 1/1 0:00 JST から止まる
  const unpaid = { key_hash: 'k', state: 'unpaid', inactive_since: '2026-12-15', ever_paid: true };
  assert.equal(isStopped(unpaid, T('2027-01-02T00:00:00Z')), true);
  // 滞納は一度も支払い済みを見ていなくても翌月1日から止まる（12/10 決定版）。申込直後の「まだ払っていない」は空欄＝unknown で止めない
  assert.equal(stopFrom({ key_hash: 'k', state: 'unpaid', inactive_since: '2026-12-15', ever_paid: false }), '2027-01-01');
  assert.equal(stopFrom({ key_hash: 'k', state: 'unknown', status_label: '', inactive_since: '2026-12-15', ever_paid: true }), null);
  // 支払い済みに戻った（同期で inactive_since が空になる）→ 再び使える
  assert.equal(isStopped({ key_hash: 'k', state: 'paid', inactive_since: null, ever_paid: true }, T('2027-02-01T00:00:00Z')), false);
  assert.equal(isStopped(null, T('2027-02-01T00:00:00Z')), false); // シートに無い既存の利用者
  assert.deepEqual(accessView(withdrawn, T('2026-12-20T00:00:00Z')), { on_sheet: true, state: 'withdrawn', label: '（空欄）', stop_from: '2027-01-01', stopped: false });
  assert.deepEqual(accessView({ ...withdrawn, status_label: '退会処理完了' }, T('2027-01-05T00:00:00Z')).stopped, true);
  assert.equal(accessView(null, 0).on_sheet, false);
});

test('月初の件数: 先月の申込・有効・停止、ゼロや想定外は注意を出す', () => {
  const now = T('2027-01-02T00:00:00Z'); // 1/2 JST → 先月は 2026-12
  const rows = [
    { key_hash: 'a', state: 'paid', applied_on: '2026-12-03', ever_paid: true },
    { key_hash: 'b', state: 'paid', applied_on: '2026-11-30', ever_paid: true },
    { key_hash: 'c', state: 'withdrawn', applied_on: '2026-10-01', ever_paid: true, inactive_since: '2026-12-10' },
    { key_hash: 'd', state: 'unpaid', applied_on: '2026-12-28', ever_paid: false },
    { key_hash: 'e', state: 'unknown', status_label: '使用中', applied_on: '2026-12-31', ever_paid: false },
    { key_hash: 'g', state: 'unknown', status_label: '', applied_on: '2026-11-15', ever_paid: false }, // 空欄＝承認前（注意は出さない）
    { key_hash: 'f', state: 'unpaid', applied_on: '2026-09-01', ever_paid: true, inactive_since: '2027-01-01' },
  ];
  const s = monthlyStats(rows, { synced_at: '2027-01-01T15:05:00Z', row_count: 6 }, now);
  assert.deepEqual({ month: s.month, applied: s.applied, active: s.active, stopped: s.stopped, stopping: s.stopping, unknown: s.unknown, waiting: s.waiting, changed: s.changed_last_month },
    { month: '2026-12', applied: 3, active: 2, stopped: 1, stopping: 1, unknown: 1, waiting: 1, changed: 1 });
  assert.equal(s.warnings.length, 1); // 想定外のステータス
  const empty = monthlyStats([], { synced_at: '2026-12-29T15:00:00Z' }, now);
  assert.ok(empty.warnings.some(w => w.includes('0件')));
  assert.ok(empty.warnings.some(w => w.includes('36時間')));
  assert.ok(monthlyStats([], null, now).warnings.some(w => w.includes('まだ読み込んで')));
});

// ── 新規登録（adapter）: 作り物の申込シート ──
async function sheetOf(list) {
  const out = new Map();
  for (const [no, mail, state, extra] of list) out.set(await applicationKey(no, mail), { state, status_label: state, ever_paid: state === 'paid', ...(extra || {}) });
  return out;
}
function registerFixture({ stage = 'all', owners = [], sheet = new Map(), pending = [], approved = [], approvedDown = false, entriesDown = false } = {}) {
  const calls = [];
  const c = { origin: 'https://app.example', raimoBase: 'https://app.example/miniAppApi/test', projectUrl: 'https://fixture.supabase.co', serviceKey: 'service-only', gatewaySecret: 'g'.repeat(40), proxySecret: 'p'.repeat(40) };
  const transport = async (url, options = {}) => {
    const u = new URL(url), body = options.body ? JSON.parse(options.body) : {};
    calls.push({ path: u.pathname, body, search: u.search });
    if (u.pathname.endsWith('/rpc/raimo_auth_take_limit')) return Response.json(true);
    if (u.pathname.endsWith('/qa_feature_flags')) return Response.json([{ feature: 'auto_approval', stage, owner_ids: owners, reviewer_ids: [] }]);
    if (u.pathname.endsWith('/qa_application_entries')) {
      if (entriesDown) return Response.json({ error: 'down' }, { status: 500 });
      const asked = decodeURIComponent(u.searchParams.get('key_hash') || '').replace(/^in\.\(|\)$/g, '').split(',');
      return Response.json(asked.filter(k => sheet.has(k)).map(k => ({ key_hash: k, ...sheet.get(k) })));
    }
    const path = u.pathname.slice('/miniAppApi/test'.length);
    if (path === '/auth/register') return Response.json({ id: 'u9' });
    if (path === '/internal/auth-user/email') return Response.json({ user: { id: 'u9', email: body.email, status: 'pending', role: 'user' } });
    if (path === '/internal/read/admin/users') return approvedDown ? Response.json({ error: 'down' }, { status: 500 }) : Response.json({ users: approved });
    if (path === '/internal/read/admin/users/pending') return Response.json({ users: [{ id: 'u9', member_no: '123', email: 'new@example.test' }, ...pending] });
    if (['/admin/users/u9/approve', '/notify/approval', '/notify/registration', '/notify/registration-received'].includes(path)) return Response.json({ ok: true });
    throw new Error('unexpected ' + url);
  };
  const adapter = createProductionAdapter(c, async () => false, async p => 'hashed:' + p, transport);
  const register = (input, path = '/auth/register') => adapter.deps.publicAction(path, { email: 'new@example.test', password_hash: 'password-123', member_no: '123', name: '山田 太郎', prefecture: '東京都', ...input });
  return { calls, register, approvedCall: () => calls.some(x => x.path.endsWith('/approve')), note: () => calls.find(x => x.path.endsWith('/notify/registration')).body.note };
}

test('受入1: 一致＋支払い済み → その場で承認し、受付メールと承認メール', async () => {
  const f = registerFixture({ sheet: await sheetOf([['０１２３', 'New@Example.test', 'paid']]) });
  const r = await f.register({ name: 'シートと違う名前でもよい' });
  assert.equal(r.auto_approved, 'true');
  assert.ok(f.approvedCall());
  const order = f.calls.map(x => x.path).filter(p => /notify|approve/.test(p)).map(p => p.split('/test')[1]);
  assert.deepEqual(order, ['/notify/registration-received', '/admin/users/u9/approve', '/notify/approval', '/notify/registration']);
  assert.match(f.note(), /自動承認済み/);
});

test('受入1: 一致＋未払い／不一致（番号違い・メール違い）→ 承認待ち（受付メールは出る）', async () => {
  const sheet = await sheetOf([['123', 'new@example.test', 'unpaid'], ['999', 'other@example.test', 'paid']]);
  const unpaid = registerFixture({ sheet });
  assert.equal((await unpaid.register({})).auto_approved, undefined);
  const wrongMail = registerFixture({ sheet: await sheetOf([['123', 'westudy@example.test', 'paid']]) });
  assert.equal((await wrongMail.register({})).auto_approved, undefined);
  const wrongNo = registerFixture({ sheet: await sheetOf([['124', 'new@example.test', 'paid']]) });
  assert.equal((await wrongNo.register({})).auto_approved, undefined);
  const unknown = registerFixture({ sheet: await sheetOf([['123', 'new@example.test', 'unknown']]) });
  assert.equal((await unknown.register({})).auto_approved, undefined);
  for (const f of [unpaid, wrongMail, wrongNo, unknown]) {
    assert.equal(f.approvedCall(), false);
    assert.equal(f.note(), 'アプリ登録');
    assert.ok(f.calls.some(x => x.path.endsWith('/notify/registration-received')));
  }
});

test('自動承認しない: 同じ番号の承認待ち/承認済みがいる・一覧やシートが読めない・スイッチがオフ', async () => {
  const sheet = await sheetOf([['123', 'new@example.test', 'paid']]);
  const cases = [
    registerFixture({ sheet, pending: [{ id: 'u8', member_no: '0123', email: 'x@example.test' }] }),
    registerFixture({ sheet, approved: [{ id: 'u1', member_no: '123', email: 'x@example.test' }] }),
    registerFixture({ sheet, approvedDown: true }),
    registerFixture({ sheet, entriesDown: true }),
    registerFixture({ sheet, stage: 'off' }),
    registerFixture({ sheet, stage: 'owner', owners: ['someone@example.test'] }),
  ];
  for (const f of cases) {
    assert.equal((await f.register({})).auto_approved, undefined);
    assert.equal(f.approvedCall(), false);
  }
});

test('旧「名簿一致で即承認」（register-roster）は Raimo に届かず、名簿外として通常の登録へ回す', async () => {
  const f = registerFixture({ sheet: await sheetOf([['123', 'new@example.test', 'paid']]) });
  for (const path of ['/auth/register-roster', '/auth/reregister-roster']) {
    await assert.rejects(f.register({}, path), e => e.code === 'not_on_roster');
  }
  assert.equal(f.calls.some(x => x.path.endsWith('-roster')), false);
});

// ── ログインと管理画面（gateway）──
function gatewayFixture(sheet, now) {
  const origin = 'https://offline.example';
  const users = {
    m1: { id: 'm1', email: 'paid@example.test', member_no: '100', role: 'user', status: 'approved', authVersion: '1' },
    m2: { id: 'm2', email: 'left@example.test', member_no: '200', role: 'user', status: 'approved', authVersion: '1' },
    m3: { id: 'm3', email: 'old@example.test', member_no: '300', role: 'user', status: 'approved', authVersion: '1' },
    a1: { id: 'a1', email: 'admin@example.test', member_no: '400', role: 'admin', status: 'approved', authVersion: '1' },
  };
  const byMail = Object.fromEntries(Object.values(users).map(u => [u.email, u]));
  const tokens = new Map(Object.keys(users).map((id, i) => [String(i + 1).repeat(64), id]));
  const asked = [];
  const handler = createRaimoAuthGateway({ origin, now: () => now,
    member: async id => users[id] || null, authenticate: async email => byMail[email] || null,
    sessions: { get: async t => tokens.has(t) ? { uid: tokens.get(t), authVersion: '1', expires: now + 60000 } : null, put: async () => {}, delete: async () => {} },
    allowLogin: async () => true, chatOwner: async () => null, attachmentSession: async () => ({}),
    forward: async (m, p) => {
      if (p === '/admin/users') return { users: Object.values(users).map(u => ({ ...u, password_hash: 'secret' })) };
      if (p === '/admin/users/pending') return { users: [{ id: 'p1', member_no: '500', email: 'p1@example.test' }, { id: 'p2', member_no: '600', email: 'p2@example.test' }, { id: 'p3', member_no: '700', email: 'p3@example.test' }] };
      return { ok: true };
    },
    application: {
      entries: async keys => { asked.push(...keys); return new Map(keys.filter(k => sheet.has(k)).map(k => [k, sheet.get(k)])); },
      stats: async () => ({ rows: [...sheet.values()], meta: { synced_at: new Date(now - 3600000).toISOString(), row_count: sheet.size } }),
    } });
  const call = (path, { token, body, method } = {}) => handler(new Request('https://g.example' + path, { method: method || (body ? 'POST' : 'GET'), headers: { Origin: origin, ...(token ? { Authorization: 'Bearer ' + token } : {}) }, ...(body ? { body: JSON.stringify(body) } : {}) }));
  const tokenOf = id => [...tokens].find(([, v]) => v === id)[0];
  return { call, tokenOf, asked };
}
async function gwSheet() {
  return sheetOf([
    ['100', 'paid@example.test', 'paid'],
    ['200', 'left@example.test', 'withdrawn', { status_label: '退会処理完了', inactive_since: '2026-12-15' }],
    ['400', 'admin@example.test', 'withdrawn', { inactive_since: '2026-10-01' }],
    ['500', 'p1@example.test', 'paid'],
    ['600', 'p2@example.test', 'unpaid'],
  ]);
}

test('受入2: 退会に変わった人は当月末まで使え、翌月1日からログインも利用も止まる。既存・管理者は影響なし', async () => {
  const sheet = await gwSheet();
  const dec = gatewayFixture(sheet, T('2026-12-20T00:00:00Z'));
  assert.equal((await dec.call('/auth/login', { body: { email: 'left@example.test', password_hash: 'x' } })).status, 200);
  assert.equal((await dec.call('/comments', { token: dec.tokenOf('m2') })).status, 200);
  const jan = gatewayFixture(sheet, T('2026-12-31T15:00:01Z'));
  const r = await jan.call('/auth/login', { body: { email: 'left@example.test', password_hash: 'x' } });
  assert.equal(r.status, 403);
  assert.equal((await r.json()).errorCode, 'membership_stopped');
  assert.equal((await jan.call('/comments', { token: jan.tokenOf('m2') })).status, 403);
  for (const [mail, id] of [['paid@example.test', 'm1'], ['old@example.test', 'm3'], ['admin@example.test', 'a1']]) {
    assert.equal((await jan.call('/auth/login', { body: { email: mail, password_hash: 'x' } })).status, 200, mail);
    assert.equal((await jan.call('/comments', { token: jan.tokenOf(id) })).status, 200, mail);
  }
  // ステータスが戻れば（同期で paid・inactive_since 空）再び使える
  const back = new Map(sheet);
  const k = await applicationKey('200', 'left@example.test');
  back.set(k, { ...back.get(k), state: 'paid', status_label: '支払い済み', inactive_since: null });
  const feb = gatewayFixture(back, T('2027-02-01T00:00:00Z'));
  assert.equal((await feb.call('/auth/login', { body: { email: 'left@example.test', password_hash: 'x' } })).status, 200);
});

test('受入3: ユーザー一覧に申込シートの欄、承認待ちの照合、月初の件数。管理者だけ・シートの中身は返さない', async () => {
  const g = gatewayFixture(await gwSheet(), T('2027-01-02T00:00:00Z'));
  const admin = g.tokenOf('a1');
  const list = await (await g.call('/admin/users', { token: admin })).json();
  const by = Object.fromEntries(list.users.map(u => [u.id, u.application]));
  assert.deepEqual(by.m1, { on_sheet: true, state: 'paid', label: 'paid' });
  assert.deepEqual(by.m2, { on_sheet: true, state: 'withdrawn', label: '退会処理完了', stop_from: '2027-01-01', stopped: true });
  assert.equal(by.m3.on_sheet, false);
  assert.equal(JSON.stringify(list).includes('secret'), false);
  const match = await (await g.call('/admin/users/pending/application-match', { token: admin, body: {} })).json();
  assert.deepEqual(match.matches, { p1: 'paid', p2: 'unpaid', p3: 'none' });
  assert.equal(match.row_count, 5);
  const stats = await (await g.call('/admin/application-stats', { token: admin })).json();
  assert.equal(stats.month, '2026-12');
  assert.equal(stats.stopped, 2);
  assert.equal(JSON.stringify(stats).includes('example.test'), false);
  for (const p of ['/admin/application-stats']) assert.equal((await g.call(p, { token: g.tokenOf('m1') })).status, 403);
  assert.equal((await g.call('/admin/users/pending/application-match', { token: g.tokenOf('m1'), body: {} })).status, 403);
});

test('シートが読めない時: ログインは止めない（全員を締め出さない）・一覧は欄なしで出す', async () => {
  const origin = 'https://offline.example';
  const u = { id: 'm1', email: 'a@example.test', member_no: '1', role: 'user', status: 'approved', authVersion: '1' };
  const handler = createRaimoAuthGateway({ origin, member: async () => u, authenticate: async () => u,
    sessions: { get: async () => null, put: async () => {}, delete: async () => {} }, allowLogin: async () => true,
    chatOwner: async () => null, attachmentSession: async () => ({}), forward: async () => ({}),
    application: { entries: async () => { throw new Error('down'); }, stats: async () => { throw new Error('down'); } } });
  const r = await handler(new Request('https://g.example/auth/login', { method: 'POST', headers: { Origin: origin }, body: JSON.stringify({ email: 'a@example.test', password_hash: 'x' }) }));
  assert.equal(r.status, 200);
  assert.equal(jstDate(T('2026-12-31T15:00:00Z')), '2027-01-01');
});

// ── 画面（app.js / index.html）──
import { readFileSync } from 'node:fs';
const dir = new URL('../../../215_kamiooya/C1_cursor/1c_神・大家さん倶楽部_AI推進/神・大家さん倶楽部情報Q&Aチャットボット/', import.meta.url);
const appJs = readFileSync(new URL('app.js', dir), 'utf8');
const html = readFileSync(new URL('index.html', dir), 'utf8');

test('画面: 新規登録は一本（register-roster を呼ばず、照合の結果で文言を変えない）', () => {
  const start = appJs.indexOf('  handleRegister: async');
  const body = appJs.slice(start, appJs.indexOf('  handleLogin: async', start));
  assert.equal(/apiClient\('POST', '\/auth\/(re)?register-roster'/.test(body), false);
  assert.equal(body.includes('auto_approved'), false);
  assert.match(body, /'\/auth\/register'/);
  assert.match(body, /登録を受け付けました/);
});

test('画面: 管理画面は申込シートの照合・件数を読み、一覧の列の数と空行の幅がそろう', () => {
  assert.match(appJs, /'\/admin\/users\/pending\/application-match'/);
  assert.match(appJs, /'\/admin\/application-stats'/);
  assert.match(html, /id="applicationStatsCard"/);
  const table = html.match(/<tbody id="approvedUsersTableBody"><\/tbody>/) && html.slice(html.indexOf('admin-users-table'), html.indexOf('approvedUsersTableBody'));
  assert.equal((table.match(/<th /g) || []).length, 6);
  assert.match(appJs, /adminNoMatchRow\(6, 'users'/);
  // 欄の中身: シートの文言＋停止の日
  const src = appJs.match(/  applicationCell: \(u\) => \{[\s\S]*?\n  \},\n/)[0];
  const App = { escapeHtml: s => String(s).replace(/[&<>"]/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c])) };
  const cell = new Function('App', 'return {' + src + '}.applicationCell;')(App);
  assert.match(cell({ application: { on_sheet: true, label: '退会処理完了', stop_from: '2027-01-01', stopped: false } }), /退会処理完了.*1\/1から停止</);
  assert.match(cell({ application: { on_sheet: true, label: '退会処理完了', stop_from: '2027-01-01', stopped: true } }), /1\/1から停止中/);
  assert.match(cell({ application: { on_sheet: false, label: 'シートになし（既存の利用者）' } }), /既存の利用者/);
  assert.equal(cell({ application: { on_sheet: true, label: '<b>' } }).includes('<b>'), false);
  assert.equal(cell({}), '');
});

test('画面: 停止された人はログイン画面に戻り、理由が出る', () => {
  assert.match(appJs, /response\.status === 403 && code === 'membership_stopped'/);
});

// 取り込みのたびの自動承認（12/21）。Python（scripts/kamiooya_application_auto_approve.py）が承認する人は、
// 登録時の autoApprove（TS: matchApplications → paid かつ 同じ番号の承認済みなし かつ スイッチ）と同じでなければならない。
test('取り込み時の自動承認（Python）と登録時の条件（TS）で、承認する人が一致する', async () => {
  const { matchApplications } = await import('../lib/applicationAccess.ts');
  const { memberNoAlreadyApproved } = await import('../lib/rosterMatch.ts');
  const { featureAllowed } = await import('../lib/featureFlags.ts');
  const aaScript = fileURLToPath(new URL('../../../scripts/kamiooya_application_auto_approve.py', import.meta.url));
  const sheet = [['０１０１', ' A@Example.test ', 'paid'], ['102', 'b@example.test', 'unpaid'], ['103', 'c@example.test', 'paid'],
    ['104', 'd@example.test', 'paid'], ['105', 'e@example.test', 'paid'], ['106', 'f@example.test', 'withdrawn'], ['1-07', 'g@example.test', 'paid']];
  const pending = [
    { id: 'u1', member_no: '101', email: 'a@example.test' }, { id: 'u2', member_no: '102', email: 'b@example.test' },
    { id: 'u3', member_no: '103', email: 'c@example.test' }, { id: 'u3b', member_no: '１０３', email: 'x@example.test' },
    { id: 'u4', member_no: '104', email: 'd@example.test' }, { id: 'u5', member_no: '105', email: 'E@EXAMPLE.TEST' },
    { id: 'u6', member_no: '106', email: 'f@example.test' }, { id: 'u7', member_no: '107', email: 'g@example.test' },
    { id: 'u8', member_no: '', email: 'h@example.test' }, { id: 'u9', member_no: '999', email: 'z@example.test' },
  ];
  const approved = [{ id: 'x4', member_no: '0104', email: 'other@example.test' }];
  for (const flag of [{ stage: 'all' }, { stage: 'owner', owner_ids: ['e@example.test'] }, { stage: 'admins' }, { stage: 'off' }]) {
    const entries = new Map();
    for (const [no, mail, state] of sheet) entries.set(await applicationKey(no, mail), { key_hash: await applicationKey(no, mail), state });
    const m = await matchApplications(pending, async keys => new Map(keys.filter(k => entries.has(k)).map(k => [k, entries.get(k)])));
    const ts = pending.filter(u => m[u.id] === 'paid' && !memberNoAlreadyApproved(approved, u.member_no, u.id) && featureAllowed(flag, { id: '', email: String(u.email).trim().toLowerCase() })).map(u => u.id).sort();
    const py = `import importlib.util,json,sys
def load(n,p):
  s=importlib.util.spec_from_file_location(n,p);m=importlib.util.module_from_spec(s);s.loader.exec_module(m);return m
sync=load('s',${JSON.stringify(script)});aa=load('a',${JSON.stringify(aaScript)})
states={sync.application_key(n,e):st for n,e,st in ${JSON.stringify(sheet)}}
d=aa.plan(${JSON.stringify(pending)},${JSON.stringify(approved)},states,${JSON.stringify(flag)},sync.normalize_member_no,sync.normalize_email,sync.application_key)
print(json.dumps(sorted(x['id'] for x in d if x['decision']=='approve')))`;
    let out;
    try { out = JSON.parse(execFileSync('python3', ['-I', '-c', py], { encoding: 'utf8' })); } catch (e) { if (e.code === 'ENOENT') return; throw e; }
    assert.deepEqual(out, ts, 'stage=' + flag.stage);
  }
});

test('管理画面: 自動承認の件数（今月・先月・最後の回）と、人の確認へ回った人の注意', async () => {
  const { autoApproveView } = await import('../lib/applicationAccess.ts');
  const now = T('2026-12-22T03:00:00Z');
  assert.equal(autoApproveView(null, now), null);
  const v = autoApproveView({ summary: { mode: 'on', at: '2026-12-21T15:05:00+00:00', pending: 5, approve: 2, review_duplicate: 1, review_approved: 1, switch_off: 0, newly_paid: 3 },
    approved_at: ['2026-12-21T15:05:10Z', '2026-11-30T15:30:00Z', '2026-11-05T00:00:00Z', '2026-10-31T00:00:00Z', 'x'] }, now);
  assert.deepEqual([v.mode, v.matched, v.review, v.newly_paid, v.approved_this_month, v.approved_last_month], ['on', 2, 2, 3, 2, 1]); // 11/30 15:30Z は JST 12/1
  const s = monthlyStats([], { synced_at: '2026-12-21T15:05:00Z', row_count: 0 }, now, { summary: { mode: 'dry-run', review_duplicate: 1 }, approved_at: [] });
  assert.equal(s.auto_approve.mode, 'dry-run');
  assert.ok(s.warnings.some(w => w.includes('自動承認しなかった人が 1 人')));
  assert.equal(monthlyStats([], null, now).auto_approve, null);
});
