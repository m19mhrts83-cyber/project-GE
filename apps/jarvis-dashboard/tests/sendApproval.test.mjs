// 送信の承認（アイテム709）: 署名・ページ・知らせと、マイグレーション（PGlite）。架空の値だけ。
import { test, before, beforeEach } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { PGlite } from '@electric-sql/pglite';
import { signLink } from '../lib/actionKeys.ts';
import { approvalLinkCheck, approvalUrl, flashText, isApprovalId, notifyPressed, renderApprovalPage, safeImages } from '../lib/sendApproval.ts';

const NOW = 1795910400_000;
const ID = 'sa-0123456789abcdef';
const env = { SEND_APPROVAL_ACTION_TOKEN: 'sa-key' };
const IMG = { mime: 'image/png', b64: 'iVBORw0KGgoAAAANSUhEUgAAAAUA', caption: '確認画面' };
const row = (over = {}) => ({
  id: ID, item: '709', requested_by: '001', channel: 'form', title: '試しの問い合わせ', destination: '試しのフォーム', body: '一行目\n<b>二行目</b>',
  case_key: null, version: 1, mail: null, content_hash: null, evidence: null, images: [IMG], attention: 'メモ', thread_url: null, state: 'waiting', created_at: new Date(NOW).toISOString(),
  expires_at: new Date(NOW + 3600_000).toISOString(), pressed_at: null, notified_at: null, finished_at: null, result_note: null, ...over,
});
const page = (r = {}, c = {}) => renderApprovalPage(row(r), { url: `/send-approval/${ID}`, token: 'tok', viewer: 'owner', nowMs: NOW, ...c });

test('リンク: Python 側（scripts/tests/test_send_approval.py）と同じ署名・期限・依頼が合う時だけ', () => {
  const tok = signLink('send', `sa:${ID}:open`, NOW, env, 72 * 3600);
  assert.equal(tok, 'adf0959159.1796169600');
  assert.equal(approvalLinkCheck(ID, tok, NOW, env), 'ok');
  assert.equal(approvalLinkCheck(ID, tok, NOW + 72 * 3600_000 + 1000, env), 'expired');
  assert.equal(approvalLinkCheck('sa-ffffffffffffffff', tok, NOW, env), 'bad');
  assert.equal(approvalLinkCheck(ID, tok.split('.')[0], NOW, env), 'bad');
  assert.equal(approvalLinkCheck(ID, tok, NOW, {}), 'bad');
  for (const x of ['', 'sa-x', '../x', 'rl-0123456789abcdef']) assert.equal(isApprovalId(x), false);
});

test('ページ: 全文・写真・宛先の後にボタン1つ。中身は無害化', () => {
  const h = page();
  assert.equal(h.match(/<button/g).length, 1);
  assert.match(h, /この内容で送信する/);
  assert.match(h, /&lt;b&gt;二行目/);
  assert.ok(h.indexOf('一行目') < h.indexOf('<button') && h.indexOf('data:image/png') < h.indexOf('<button'));
});

test('ページ: ボット・期限切れ・押した後・壊れた写真ではボタンを出さない', () => {
  for (const h of [
    page({}, { viewer: 'bot' }), page({}, { viewer: 'none' }), page({ expires_at: new Date(NOW - 1).toISOString() }), page({ images: [{ mime: 'image/svg+xml', b64: 'x' }] }),
    ...['pressed', 'sending', 'sent', 'failed', 'unknown', 'cancelled', 'expired'].map((state) => page({ state })),
  ]) assert.doesNotMatch(h, /<button|<form/);
  assert.equal(safeImages([IMG, { mime: 'image/png', b64: '"><script>' }]).complete, false);
});

const MAIL = {
  from_account: 'estate', from: 'sender@example.com', to: ['to@example.com', 'two@example.com'], cc: ['cc@example.com'], bcc: ['bcc@example.com'], subject: 'Re: <件名>',
  in_reply_to: '<o@example.com>', references: [], thread_id: null, triage_id: 't', trial: false,
  attachments: [{ name: '<資料>.pdf', mime: 'application/pdf', size: 2048, sha256: 'c'.repeat(64), source: 'drive', ref: 'abc_-1' }],
};
test('ページ: メールは、送る時に使う欄（差出人・宛先・控え・件名・添付・版・印）を全部出し、印を付けて押す', () => {
  const h = page({ channel: 'mail', mail: MAIL, version: 2, content_hash: 'd'.repeat(64), destination: '別の表示' });
  for (const x of ['sender@example.com（estate）', 'to@example.com', 'two@example.com', 'cc@example.com', 'bcc@example.com', 'Re: &lt;件名&gt;', '&lt;資料&gt;.pdf', '2KB', 'v2', 'd'.repeat(16)]) assert.ok(h.includes(x), x);
  assert.ok(h.includes(`name="h" value="${'d'.repeat(64)}"`));
  assert.ok(h.includes('https://drive.google.com/file/d/abc_-1/view'));
  assert.ok(!h.includes('別の表示') && !h.includes('試しです'));
  assert.match(page({ channel: 'mail', mail: { ...MAIL, trial: true } }), /試しです/);
});

test('ページ: 古い版は押せず、最新の版への入口を出す。送った後は証拠の id を出す', () => {
  const h = page({ state: 'superseded', mail: MAIL, version: 1 }, { latestUrl: '/send-approval/x?s=1' });
  assert.doesNotMatch(h, /<button|<form/);
  assert.match(h, /古くなりました/);
  assert.match(h, /最新の版を開く/);
  assert.match(page({ state: 'sent', mail: MAIL, evidence: { gmail_message_id: 'gid1' } }), /gid1/);
  assert.match(flashText('superseded'), /新しい版/);
  assert.match(flashText('stale'), /もう一度見て/);
});

test('URL: Python 側と同じ。専用の鍵が無い・期限切れなら空', () => {
  const exp = new Date(NOW + 72 * 3600_000).toISOString();
  assert.equal(approvalUrl('https://x.example', ID, exp, NOW, env), `https://x.example/send-approval/${ID}?s=adf0959159.1796169600`);
  assert.equal(approvalUrl('', ID, exp, NOW, { PROPERTY_GATE_ACTION_TOKEN: 'g' }), '');
  assert.equal(approvalUrl('', ID, exp, NOW + 73 * 3600_000, env), '');
});

test('ページ: 押しただけでは「送りました」と出さない', () => {
  const h = page({ state: 'pressed', pressed_at: new Date(NOW).toISOString() });
  assert.match(h, /送信はこれからです/);
  assert.match(h, /未確認/);
  assert.match(page({ state: 'sent' }), /<strong>送りました/);
  assert.equal(flashText('toString'), '');
});

test('知らせ: ID とアイテムだけを送る。未設定・失敗・例外は false', async () => {
  let sent;
  const ok = async (_u, o) => ((sent = JSON.parse(o.body)), { ok: true });
  const r = { ok: true, id: ID, item: '709', requested_by: '001', pressed_at: 'T' };
  const e = { SEND_APPROVAL_WEBHOOK_URL: 'https://hook.example/x' };
  assert.equal(await notifyPressed(r, e, ok), true);
  assert.deepEqual(sent, { type: 'send_approval.pressed', id: ID, item: '709', requested_by: '001', pressed_at: 'T' });
  assert.equal(await notifyPressed(r, {}, ok), false);
  assert.equal(await notifyPressed(r, e, async () => ({ ok: false })), false);
  assert.equal(await notifyPressed(r, e, async () => { throw new Error('x'); }), false);
});

// ---------------------------------------------------------------- DB
const OWNER = '00000000-0000-0000-0000-000000000001';
const BOT = '00000000-0000-0000-0000-000000000002';
const mig = (f) => readFileSync(new URL(`../supabase/migrations/${f}`, import.meta.url), 'utf8');
let db;
before(async () => {
  db = new PGlite();
  await db.exec(`create role anon nologin; create role authenticated nologin; create role service_role nologin bypassrls;
    grant usage on schema public to anon, authenticated, service_role;
    alter default privileges in schema public grant all on tables to anon, authenticated, service_role;
    alter default privileges in schema public grant execute on functions to anon, authenticated, service_role;
    create schema auth; grant usage on schema auth to anon, authenticated, service_role;
    create table auth.users (id uuid primary key);
    create function auth.uid() returns uuid language sql stable as $$ select nullif(current_setting('test.uid', true), '')::uuid $$;
    insert into auth.users values ('${OWNER}'), ('${BOT}');`);
  await db.exec(mig('20261129_app_members_a_table.sql'));
  await db.exec(`insert into private.app_members (user_id, role) values ('${OWNER}', 'owner'), ('${BOT}', 'bot')`);
  await db.exec(mig('20261107_owner_decisions.sql').split('create or replace function')[0]);
  await db.exec(mig('20261108_owner_decisions_idem_key.sql'));
  for (let i = 0; i < 2; i++) await db.exec(mig('20270102_send_approvals.sql'));
  await db.exec(mig('20270110_send_approvals_versions.sql')); // アイテム835: 版・機械欄を足しても、ここの守りは同じ
});
beforeEach(async () => {
  await db.exec('truncate public.send_approvals, public.owner_decisions');
  await insert(ID);
});
const as = async (role, uid, sql, params) => {
  await db.query(`select set_config('test.uid', $1, false)`, [uid]);
  await db.exec(`set role ${role}`);
  try { return (await db.query(sql, params)).rows; } finally { await db.exec('reset role'); }
};
const svc = (sql, params) => as('service_role', '', sql, params);
const insert = (id, exp = '1 hour') => svc(`insert into public.send_approvals (id, item, requested_by, channel, title, destination, body, images, expires_at)
  values ($1, '709', '001', 'form', '題', '宛先', '本文', '[{"mime":"image/png","b64":"AAAA"}]', now() + $2::interval)`, [id, exp]);
const press = async (uid, id = ID) => (await as('authenticated', uid, 'select public.send_approval_press($1) r', [id]))[0].r;
const state = async () => (await db.query('select state from public.send_approvals where id = $1', [ID])).rows[0].state;

test('DB: 本人だけが1回押せて、判断ログが1行だけ残る', async () => {
  assert.equal((await press(BOT)).reason, 'not_owner');
  assert.equal((await press('')).reason, 'not_owner');
  assert.equal(await state(), 'waiting');
  const r = await press(OWNER);
  assert.deepEqual([r.ok, r.id, r.item], [true, ID, '709']);
  assert.equal((await press(OWNER)).reason, 'already');
  const log = (await db.query('select * from public.owner_decisions')).rows;
  assert.equal(log.length, 1);
  assert.deepEqual([log[0].surface, log[0].target_id, log[0].final_text, log[0].payload.actor, log[0].payload.outcome], ['send_approval', ID, '本文', OWNER, 'take']);
  assert.ok(log[0].decided_at);
});

test('DB: service_role では押せない・押した形の行も作れない・ログイン側は表を直接触れない', async () => {
  await assert.rejects(svc(`update public.send_approvals set state = 'pressed' where id = $1`, [ID]), /owner only/);
  await assert.rejects(svc('select public.send_approval_press($1)', [ID]), /permission denied/);
  await assert.rejects(as('anon', '', 'select public.send_approval_press($1)', [ID]), /permission denied/);
  await assert.rejects(svc(`insert into public.send_approvals (id, requested_by, channel, title, destination, body, expires_at, state)
    values ('sa-aaaaaaaaaaaaaaaa', 'x', 'form', 't', 'd', 'b', now() + interval '1 hour', 'pressed')`), /must be waiting/);
  for (const u of [OWNER, BOT]) {
    await assert.rejects(as('authenticated', u, 'select * from public.send_approvals'), /permission denied/);
    await assert.rejects(as('authenticated', u, `update public.send_approvals set state = 'pressed'`), /permission denied/);
  }
  await assert.rejects(svc('delete from public.send_approvals'), /permission denied/);
});

test('DB: 見ている人の区別', async () => {
  const who = async (u) => (await as('authenticated', u, 'select public.send_approval_viewer() v'))[0].v;
  assert.deepEqual([await who(OWNER), await who(BOT), await who('')], ['owner', 'bot', 'none']);
});

test('DB: 中身は変えられない。写真は終わった後に消すだけ', async () => {
  for (const s of [`body = '別'`, `destination = '別'`, `title = '別'`, `expires_at = now() + interval '2 days'`]) {
    await assert.rejects(svc(`update public.send_approvals set ${s} where id = $1`, [ID]), /immutable/, s);
  }
  await assert.rejects(svc(`update public.send_approvals set images = '[]' where id = $1`, [ID]), /immutable/);
  await svc(`update public.send_approvals set state = 'cancelled', images = '[]' where id = $1`, [ID]);
  assert.equal((await press(OWNER)).reason, 'already');
});

test('DB: 期限切れは押せない（ログも残らない）', async () => {
  await db.exec('alter table public.send_approvals disable trigger send_approvals_guard');
  await db.query(`update public.send_approvals set expires_at = now() - interval '1 minute' where id = $1`, [ID]);
  await db.exec('alter table public.send_approvals enable trigger send_approvals_guard');
  assert.equal((await press(OWNER)).reason, 'expired');
  assert.equal((await db.query('select count(*)::int n from public.owner_decisions')).rows[0].n, 0);
  await assert.rejects(insert('sa-bbbbbbbbbbbbbbbb', '15 days'), /out of range/);
});

test('DB: 押す前は送り始められない・押して24時間過ぎたら送れない・終わったら戻せない', async () => {
  const to = (s) => svc(`update public.send_approvals set state = $2 where id = $1`, [ID, s]);
  await assert.rejects(to('sending'), /bad transition/);
  await press(OWNER);
  await assert.rejects(svc(`update public.send_approvals set pressed_at = now() where id = $1`, [ID]), /press record/);
  await db.exec('alter table public.send_approvals disable trigger send_approvals_guard');
  await db.query(`update public.send_approvals set pressed_at = now() - interval '25 hours' where id = $1`, [ID]);
  await db.exec('alter table public.send_approvals enable trigger send_approvals_guard');
  await assert.rejects(to('sending'), /too old/);
  await to('expired');
  await assert.rejects(to('waiting'), /bad transition/);
});

test('DB: 判断ログが書けない時は、押した事にもしない', async () => {
  await db.query(`insert into public.owner_decisions (surface, action, target_type, target_id, payload) values ('x','x','x','x', jsonb_build_object('idem_key', 'send_approval:' || $1::text))`, [ID]);
  await assert.rejects(press(OWNER), /duplicate key/);
  assert.equal(await state(), 'waiting');
});
