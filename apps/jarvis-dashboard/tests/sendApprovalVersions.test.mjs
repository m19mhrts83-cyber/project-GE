// 送信の承認の版・機械欄・中身の印・証拠（アイテム835）: マイグレーション（PGlite）。架空の値だけ。
import { test, before } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { PGlite } from '@electric-sql/pglite';

const OWNER = '00000000-0000-0000-0000-000000000001';
const BOT = '00000000-0000-0000-0000-000000000002';
const OLD = 'sa-0000000000000001';
const KEY = 'mid:<original@example.com>';
const mig = (f) => readFileSync(new URL(`../supabase/migrations/${f}`, import.meta.url), 'utf8');
const rid = (n) => 'sa-' + String(n).padStart(16, 'a');
const MAIL = {
  from_account: 'estate', from: 'sender@example.com', to: ['to@example.com'], cc: ['cc@example.com'], bcc: ['bcc@example.com'],
  subject: 'Re: 試しの件', in_reply_to: '<original@example.com>', references: ['<first@example.com>', '<original@example.com>'],
  thread_id: 't1', triage_id: 'triage-1', trial: false,
  attachments: [{ name: '資料.pdf', mime: 'application/pdf', size: 12, sha256: 'a'.repeat(64), source: 'drive', ref: 'driveid' }],
};
let db;
let before835;
const as = async (role, uid, sql, params) => {
  await db.query(`select set_config('test.uid', $1, false)`, [uid]);
  await db.exec(`set role ${role}`);
  try { return (await db.query(sql, params)).rows; } finally { await db.exec('reset role'); }
};
const svc = (sql, params) => as('service_role', '', sql, params);
const create = async (id, { mail = MAIL, key = KEY, body = '本文', channel = 'mail', dest = '人が書いた宛先' } = {}) =>
  (await svc(`insert into public.send_approvals (id, item, requested_by, channel, title, destination, body, expires_at, case_key, mail)
    values ($1, '835', '001', $2, '題', $3, $4, now() + interval '1 hour', $5, $6) returning *`,
    [id, channel, dest, body, key, mail && JSON.stringify(mail)]))[0];
const press = async (id, hash, uid = OWNER) => (await as('authenticated', uid, 'select public.send_approval_press($1, $2) r', [id, hash]))[0].r;
const press1 = async (id, uid = OWNER) => (await as('authenticated', uid, 'select public.send_approval_press($1) r', [id]))[0].r;
const get = async (id) => (await db.query('select * from public.send_approvals where id = $1', [id])).rows[0];
const to = (id, s, ev = null) => svc(`update public.send_approvals set state = $2, evidence = coalesce($3::jsonb, evidence) where id = $1 returning id`, [id, s, ev && JSON.stringify(ev)]);
/** 守りを外して、DB の管理者が中身を書き換えた形を作る */
const tamper = async (sql) => {
  await db.exec('alter table public.send_approvals disable trigger send_approvals_guard');
  await db.exec(sql);
  await db.exec('alter table public.send_approvals enable trigger send_approvals_guard');
};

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
  await db.exec(mig('20270102_send_approvals.sql'));
  // 進行中の依頼がある所へ当てる（本番と同じ順）
  await svc(`insert into public.send_approvals (id, item, requested_by, channel, title, destination, body, expires_at)
    values ($1, '1', '001', 'mail', '前からある依頼', '宛先', '本文', now() + interval '1 hour')`, [OLD]);
  before835 = await get(OLD);
  for (let i = 0; i < 2; i++) await db.exec(mig('20270110_send_approvals_versions.sql'));
});

test('前からある行: 当てても1文字も変わらず、前のページ（印なし）でも新しいページでも押せる', async () => {
  const now = await get(OLD);
  for (const [k, v] of Object.entries(before835)) assert.deepEqual(now[k], v, k);
  assert.deepEqual([now.case_key, now.version, now.supersedes, now.mail, now.content_hash, now.pressed_hash, now.evidence], [null, 1, null, null, null, null, null]);
  assert.equal((await press1(OLD, BOT)).reason, 'not_owner');
  await db.exec('begin');
  assert.equal((await press(OLD, null)).ok, true);
  await db.exec('rollback');
  assert.equal((await press1(OLD)).ok, true);
  assert.equal((await press1(OLD)).reason, 'already');
  await to(OLD, 'sending');
  await to(OLD, 'sent');
  assert.equal((await get(OLD)).state, 'sent');
});

test('案件の鍵が無い行は、これまでどおり何件でも並べられる', async () => {
  for (const n of [1, 2]) await create(rid(n), { key: null, mail: null, channel: 'form' });
  assert.equal((await press1(rid(1))).ok, true);
  assert.equal((await press(rid(2), (await get(rid(2))).content_hash)).ok, true);
});

const clean = async () => { await db.exec('truncate public.send_approvals, public.owner_decisions'); };

test('印: Python 側（scripts/tests/test_send_approval_mail.py）と同じ値になる', async () => {
  await clean();
  const f = JSON.parse(readFileSync(new URL('./fixtures/sendApprovalHash.json', import.meta.url), 'utf8'));
  const [r] = await svc(`insert into public.send_approvals (id, requested_by, channel, title, destination, body, expires_at, case_key, mail)
    values ($1, '001', 'mail', $2, 'x', $3, now() + interval '1 hour', $4, $5) returning content_hash, destination`,
    [f.row.id, f.row.title, f.row.body, f.row.case_key, JSON.stringify(f.row.mail)]);
  assert.deepEqual([r.content_hash, r.destination], [f.hash, f.row.destination]);
});

test('版: 新しい版を作ると前の待ちは押せない。最新だけ押せる', async () => {
  await clean();
  const a = await create(rid(1));
  const b = await create(rid(2), { body: '直した本文' });
  assert.deepEqual([a.version, b.version, b.supersedes], [1, 2, rid(1)]);
  assert.notEqual(a.content_hash, b.content_hash);
  assert.equal((await get(rid(1))).state, 'superseded');
  assert.equal((await press(rid(1), a.content_hash)).reason, 'superseded');
  await assert.rejects(to(rid(1), 'waiting'), /bad transition/);
  assert.equal((await press(rid(2), b.content_hash)).ok, true);
  const log = (await db.query('select * from public.owner_decisions')).rows;
  assert.equal(log.length, 1);
  assert.deepEqual([log[0].payload.version, log[0].payload.case_key, log[0].payload.content_hash], [2, KEY, b.content_hash]);
});

test('版: 押した後・送っている間・不明・送った後は、新しい版を作れない。失敗・取り消しの後は作れる', async () => {
  await clean();
  const a = await create(rid(1));
  await press(rid(1), a.content_hash);
  await assert.rejects(create(rid(2)), /case is pressed/);
  await to(rid(1), 'sending');
  await assert.rejects(create(rid(2)), /case is sending/);
  await to(rid(1), 'unknown');
  await assert.rejects(create(rid(2)), /case is unknown/);
  await to(rid(1), 'failed');
  const b = await create(rid(2));
  assert.equal(b.version, 2);
  await to(rid(2), 'cancelled');
  const c = await create(rid(3));
  await press(rid(3), c.content_hash);
  await to(rid(3), 'sending');
  await to(rid(3), 'sent', { gmail_message_id: 'm1' });
  await assert.rejects(create(rid(4)), /case is sent/);
});

test('印: 画面の印と違えば押せない。印の無い前のページからメールは押せない', async () => {
  await clean();
  const a = await create(rid(1));
  assert.match(a.content_hash, /^[0-9a-f]{64}$/);
  for (const h of [null, '', 'f'.repeat(64)]) assert.equal((await press(rid(1), h)).reason, 'stale');
  assert.equal((await press1(rid(1))).reason, 'stale');
  assert.equal((await press(rid(1), a.content_hash, BOT)).reason, 'not_owner');
  assert.equal((await get(rid(1))).state, 'waiting');
});

test('印: 押した後に中身が変わっていたら、送り始められない', async () => {
  const forge = [
    `body = '別'`, `mail = jsonb_set(mail, '{to,0}', '"evil@example.com"')`, `mail = jsonb_set(mail, '{bcc}', '[]')`,
    `mail = jsonb_set(mail, '{subject}', '"別"')`, `mail = jsonb_set(mail, '{from_account}', '"m19m"')`,
    `mail = jsonb_set(mail, '{attachments,0,sha256}', to_jsonb(repeat('b', 64)))`, `mail = jsonb_set(mail, '{references}', '[]')`,
    // to と cc を入れ替えても（並べた文字は同じでも）違う印になる
    `mail = mail || jsonb_build_object('to', mail->'cc', 'cc', mail->'to')`,
  ];
  for (const set of forge) {
    await clean();
    const a = await create(rid(1));
    await press(rid(1), a.content_hash);
    await tamper(`update public.send_approvals set ${set}`);
    await assert.rejects(to(rid(1), 'sending'), /differs from what was pressed/, set);
  }
  // 印ごと作り直しても、押された印と違う
  await clean();
  const a = await create(rid(1));
  await press(rid(1), a.content_hash);
  await tamper(`update public.send_approvals set body = '別'; update public.send_approvals r set content_hash = public.send_approval_hash(r)`);
  await assert.rejects(to(rid(1), 'sending'), /differs from what was pressed/);
});

test('新しい列も、作った後は変えられない。押した印・証拠も書き換えられない', async () => {
  await clean();
  const a = await create(rid(1));
  for (const s of [`mail = null`, `case_key = 'x'`, `version = 9`, `supersedes = 'x'`, `content_hash = 'x'`]) {
    await assert.rejects(svc(`update public.send_approvals set ${s}`), /content is immutable/, s);
  }
  await assert.rejects(svc(`update public.send_approvals set pressed_hash = 'x'`), /press record/);
  await assert.rejects(svc(`update public.send_approvals set evidence = '{"gmail_message_id":"x"}'`), /evidence is immutable/);
  await press(rid(1), a.content_hash);
  await to(rid(1), 'sending');
  await assert.rejects(to(rid(1), 'sent'), /needs evidence/);
  await to(rid(1), 'unknown', { note: 'x' });
  await assert.rejects(to(rid(1), 'sent', { gmail_message_id: '' }), /needs evidence/);
  await to(rid(1), 'sent', { gmail_message_id: 'm1' });
  await assert.rejects(svc(`update public.send_approvals set evidence = null`), /evidence is immutable/);
});

test('送り始められるのは1回だけ（2回目は 0 件）', async () => {
  await clean();
  const a = await create(rid(1));
  await press(rid(1), a.content_hash);
  const claim = () => svc(`update public.send_approvals set state = 'sending', claimed_by = 'x' where id = $1 and state = 'pressed' returning id`, [rid(1)]);
  assert.equal((await claim()).length, 1);
  assert.equal((await claim()).length, 0);
  assert.equal((await press(rid(1), a.content_hash)).reason, 'already');
});

test('機械欄: 形の違う物・改行入り・試しの宛先が複数の物は作れない。人が読む宛先は機械の宛先から作る', async () => {
  await clean();
  const bad = [
    { to: [] }, { to: ['x'] }, { to: ['a@example.com\nBcc: b@example.com'] }, { to: ['a@example.com, b@example.com'] }, { to: 'a@example.com' },
    { from: '' }, { from_account: 'other' }, { subject: 'a\r\nBcc: x@example.com' }, { subject: ' ' }, { in_reply_to: 'x' }, { references: ['x'] },
    { extra: 1 }, { trial: 'no' }, { trial: true }, { thread_id: '' },
    { attachments: [{ ...MAIL.attachments[0], sha256: 'x' }] }, { attachments: [{ ...MAIL.attachments[0], name: 'a\nb' }] }, { attachments: [{ name: 'x' }] },
  ];
  for (const b of bad) await assert.rejects(create(rid(1), { mail: { ...MAIL, ...b } }), /bad mail fields/, JSON.stringify(b));
  const { cc: _cc, ...missing } = MAIL;
  await assert.rejects(create(rid(1), { mail: missing }), /bad mail fields/);
  await assert.rejects(create(rid(1), { key: null }), /need channel=mail and case_key/);
  await assert.rejects(create(rid(1), { channel: 'form' }), /need channel=mail and case_key/);
  const ok = await create(rid(1), { mail: { ...MAIL, to: ['a@example.com', 'b@example.com'], in_reply_to: null, thread_id: null, triage_id: null, references: [], attachments: [] } });
  assert.equal(ok.destination, 'a@example.com, b@example.com');
  await create(rid(2), { key: 'trial', mail: { ...MAIL, cc: [], bcc: [], trial: true } });
});

test('権限: ログイン側・匿名は、表も補助の関数も使えない', async () => {
  for (const [role, uid] of [['anon', ''], ['authenticated', OWNER]]) {
    await assert.rejects(as(role, uid, `select public.send_approval_fld('a', 'b')`), /permission denied/);
    await assert.rejects(as(role, uid, `select public.send_approval_mail_error('{}')`), /permission denied/);
    await assert.rejects(as(role, uid, 'select * from public.send_approvals'), /permission denied/);
  }
  await assert.rejects(as('anon', '', `select public.send_approval_press('x', 'y')`), /permission denied/);
  await assert.rejects(svc(`select public.send_approval_press('x', 'y')`), /permission denied/);
});

test('戻す SQL: 終わっていないメールがあれば止まる。片付けてから流すと、前の形で動く', async () => {
  await clean();
  const rb = readFileSync(new URL('../supabase/rollback/20270110_send_approvals_versions_revert.sql', import.meta.url), 'utf8');
  await create(rid(1));
  await assert.rejects(db.exec(rb), /先に cancel/);
  await to(rid(1), 'cancelled');
  await db.exec(rb);
  await db.exec(mig('20270102_send_approvals.sql'));
  await create(rid(2), { key: null, mail: null, channel: 'form' });
  assert.equal((await press1(rid(2))).ok, true);
});
