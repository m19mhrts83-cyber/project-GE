// 送る権利（アイテム835）: 1つの元メールへの返信は、どの道からでも1回しか送り始められない（PGlite）。架空の値だけ。
import { test, before } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { PGlite } from '@electric-sql/pglite';

const OWNER = '00000000-0000-0000-0000-000000000001';
const mig = (f) => readFileSync(new URL(`../supabase/migrations/${f}`, import.meta.url), 'utf8');
let db;
let n = 0;
const sa = () => 'sa-' + String(++n).padStart(16, 'a');
const sd = () => 'sd-' + String(++n).padStart(16, 'a');
const newKey = () => `mid:<o${++n}@example.com>`;
const as = async (role, uid, sql, params) => {
  await db.query(`select set_config('test.uid', $1, false)`, [uid]);
  await db.exec(`set role ${role}`);
  try { return (await db.query(sql, params)).rows; } finally { await db.exec('reset role'); }
};
const svc = (sql, params) => as('service_role', '', sql, params);
const version = async (key, triage = 'triage-1') => {
  const id = sa();
  const mail = { from_account: 'estate', from: 's@example.com', to: ['t@example.com'], cc: [], bcc: [], subject: 'Re: 件', in_reply_to: '<o@example.com>', references: [], thread_id: null, triage_id: triage, trial: false, attachments: [] };
  await svc(`insert into public.send_approvals (id, requested_by, channel, title, destination, body, expires_at, case_key, mail)
    values ($1, '001', 'mail', '題', 'x', '本文', now() + interval '1 hour', $2, $3)`, [id, key, JSON.stringify(mail)]);
  return id;
};
const row = async (id) => (await db.query('select * from public.send_approvals where id = $1', [id])).rows[0];
const right = async (key) => (await db.query('select * from public.send_rights where case_key = $1', [key])).rows[0];
const press = async (id) => assert.equal((await as('authenticated', OWNER, 'select public.send_approval_press($1, $2) r', [id, (await row(id)).content_hash]))[0].r.ok, true);
const byHand = (id, s, ev = null) => svc('update public.send_approvals set state = $2, evidence = coalesce($3::jsonb, evidence) where id = $1', [id, s, ev && JSON.stringify(ev)]);
const claim = (id) => svc(`update public.send_approvals set state = 'sending', claimed_by = $2, claimed_at = now() where id = $1`, [id, `工兵#${id}`]);
const done = async (id, s, ev = null, mark = `工兵#${id}`) => (await svc('select public.send_approval_finish($1, $2, $3, null, $4) r', [id, mark, s, ev && JSON.stringify(ev)]))[0].r;
/** 送る処理と同じ進め方（取る → 自分の印で閉じる） */
const move = async (id, s, ev = null) => (s === 'sending' ? claim(id) : assert.equal(await done(id, s, ev), true));
const take = async (key, holder = sd(), triage = 'triage-1') => ({ holder, ...(await svc(`select public.send_right_take($1, $2, 'loopware_desk', 'estate', $3) r`, [key, holder, triage]))[0].r });
const finish = async (holder, s, ev = null) => (await svc('select public.send_right_finish($1, $2, $3, null) r', [holder, s, ev && JSON.stringify(ev)]))[0].r;
const EV = { gmail_message_id: 'g1' };

before(async () => {
  db = new PGlite();
  await db.exec(`create role anon nologin; create role authenticated nologin; create role service_role nologin bypassrls;
    grant usage on schema public to anon, authenticated, service_role;
    alter default privileges in schema public grant all on tables to anon, authenticated, service_role;
    alter default privileges in schema public grant execute on functions to anon, authenticated, service_role;
    create schema auth; grant usage on schema auth to anon, authenticated, service_role;
    create table auth.users (id uuid primary key);
    create function auth.uid() returns uuid language sql stable as $$ select nullif(current_setting('test.uid', true), '')::uuid $$;
    insert into auth.users values ('${OWNER}');`);
  await db.exec(mig('20261129_app_members_a_table.sql'));
  await db.exec(`insert into private.app_members (user_id, role) values ('${OWNER}', 'owner')`);
  await db.exec(mig('20261107_owner_decisions.sql').split('create or replace function')[0]);
  await db.exec(mig('20261108_owner_decisions_idem_key.sql'));
  await db.exec(mig('20270102_send_approvals.sql'));
  await db.exec(mig('20270110_send_approvals_versions.sql'));
  await db.exec(mig('20270111_send_rights.sql'));
  await db.exec(mig('20270112_send_right_release.sql'));
  await db.exec(mig('20270113_send_right_wait.sql'));
  for (let i = 0; i < 2; i++) await db.exec(mig('20270114_send_right_resolve_atomic.sql'));
});

test('直接の道: 1回だけ取れる。別の行（同じ元メール）からも、送った後も取れない', async () => {
  const key = newKey();
  const a = await take(key);
  assert.equal(a.ok, true);
  assert.deepEqual(plain(await take(key, sd(), 'triage-2')), { ok: false, by: 'direct', state: 'sending' });
  await assert.rejects(finish(a.holder, 'sent'), /evidence/);
  assert.equal(await finish(a.holder, 'sent', EV), true);
  assert.deepEqual(plain(await take(key, sd(), 'triage-2')), { ok: false, by: 'direct', state: 'sent' });
  assert.equal(await finish(a.holder, 'released'), false, '送った後は戻せない');
  await assert.rejects(version(key), /case is sent/);
});
const plain = ({ holder: _, ...x }) => x;

test('直接の道: 不明の間は両方止まる。送っていないと分かれば、どちらの道でも送れる', async () => {
  const key = newKey();
  const a = await take(key);
  await assert.rejects(version(key), /case is sending/);
  await finish(a.holder, 'unknown');
  assert.equal((await take(key)).state, 'unknown');
  await assert.rejects(version(key), /case is unknown/);
  assert.equal(await finish(a.holder, 'released'), true);
  const v = await version(key);
  assert.equal((await row(v)).state, 'waiting');
  const b = await take(key);
  assert.deepEqual([b.ok, b.cancelled_version], [true, 1]);
  assert.equal(await finish(a.holder, 'sent', EV), false, '前に取った人は、もう閉じられない');
  assert.equal((await right(key)).holder, b.holder);
});

test('待ちの版がある時に直接送る: 権利を取ることと取り消しが一括。取り消された版は押せない', async () => {
  const key = newKey();
  const v = await version(key);
  const a = await take(key);
  assert.equal(a.ok, true);
  assert.equal((await row(v)).state, 'cancelled');
  const r = (await as('authenticated', OWNER, 'select public.send_approval_press($1, $2) r', [v, (await row(v)).content_hash]))[0].r;
  assert.deepEqual([r.ok, r.reason], [false, 'already']);
});

test('権利を取れない時は、待ちの版も取り消さない', async () => {
  const key = newKey();
  const v = await version(key);
  await db.query(`insert into public.send_rights (case_key, holder, via, state) values ($1, $2, 'x', 'unknown')`, [key, sd()]);
  assert.equal((await take(key)).ok, false);
  assert.equal((await row(v)).state, 'waiting');
  // その版が押されても、送り始められない
  await press(v);
  await assert.rejects(move(v, 'sending'), /case is unknown/);
  assert.equal((await row(v)).state, 'pressed');
});

test('承認の道: 押された後・送っている間・不明・送った後は、直接の道を止める。結果は権利にも写る', async () => {
  const key = newKey();
  const v = await version(key);
  await press(v);
  const blocked = async (state) => assert.deepEqual(plain(await take(key, sd(), 'triage-9')), { ok: false, by: 'approval', state, version: 1 });
  await blocked('pressed');
  assert.equal(await right(key), undefined);
  await move(v, 'sending');
  assert.deepEqual([(await right(key)).holder, (await right(key)).state, (await right(key)).account], [v, 'sending', 'estate']);
  await blocked('sending');
  await move(v, 'unknown');
  await blocked('unknown');
  assert.equal((await right(key)).state, 'unknown');
  await move(v, 'sent', EV);
  await blocked('sent');
  assert.deepEqual([(await right(key)).state, (await right(key)).evidence], ['sent', EV]);
  await assert.rejects(finish(v, 'released'), /bad finish/, '承認の版の権利は、直接の道の関数では閉じられない');
});

test('承認の道: 送っていない（failed）なら権利が戻り、次の版も直接の道も使える', async () => {
  const key = newKey();
  const v = await version(key);
  await press(v);
  await move(v, 'sending');
  await move(v, 'failed');
  assert.equal((await right(key)).state, 'released');
  const v2 = await version(key);
  await press(v2);
  await move(v2, 'sending');
  assert.equal((await right(key)).holder, v2);
});

test('送っている途中は、取った処理だけが閉じられる。手の failed は unknown からだけ効き、その時だけ権利が戻る', async () => {
  const key = newKey();
  const v = await version(key);
  await press(v);
  await assert.rejects(byHand(v, 'sending'), /claim needs/);
  await claim(v);
  for (const s of ['failed', 'unknown']) await assert.rejects(byHand(v, s), /still sending/);
  await assert.rejects(byHand(v, 'sent', EV), /still sending/);
  await assert.rejects(svc(`update public.send_approvals set claimed_by = 'x' where id = $1`, [v]), /claim is immutable/);
  assert.equal(await done(v, 'failed', null, '別の人#1'), false);
  await assert.rejects(done(v, 'failed', null, ''), /bad finish/);
  assert.deepEqual([(await row(v)).state, (await right(key)).state], ['sending', 'sending']);
  await assert.rejects(byHand(v, 'failed'), /still sending/, '印は、関数が終わると残らない');
  assert.equal(await done(v, 'unknown'), true);
  assert.equal((await take(key)).ok, false);
  await byHand(v, 'failed');
  assert.equal((await right(key)).state, 'released');
});

test('落ちた処理: 9分たてば、見回りが unknown にできる（failed にはできない）。遅れて終わった処理は sent にできる', async () => {
  const key = newKey();
  const v = await version(key);
  await press(v);
  await svc(`update public.send_approvals set state = 'sending', claimed_by = 'w#1', claimed_at = now() - interval '10 minutes' where id = $1`, [v]);
  await assert.rejects(byHand(v, 'failed'), /still sending/);
  await byHand(v, 'unknown');
  assert.equal(await done(v, 'sent', EV, 'w#1'), true);
  assert.equal((await right(key)).state, 'sent');
});

const later = (key) => db.query(`update public.send_rights set finished_at = now() - interval '31 minutes' where case_key = $1`, [key]);

test('見回りが unknown にした物は、30分たつまで手で戻せない（承認の道）。送信済みを見つけて sent にするのは、いつでもできる', async () => {
  const stuck = async () => {
    const key = newKey();
    const v = await version(key);
    await press(v);
    await svc(`update public.send_approvals set state = 'sending', claimed_by = 'w#1', claimed_at = now() - interval '5 hours' where id = $1`, [v]);
    await byHand(v, 'unknown');
    return [key, v];
  };
  const [key, v] = await stuck();
  assert.equal((await right(key)).sender_done, false);
  await assert.rejects(byHand(v, 'failed'), /may still be running/, '5時間前に取った物でも、unknown になってから数える');
  await assert.rejects(byHand(v, 'failed', { elsewhere: 'sent' }), /may still be running/);
  assert.deepEqual([(await row(v)).state, (await right(key)).state, (await take(key)).ok], ['unknown', 'unknown', false]);
  await later(key);
  await byHand(v, 'failed');
  assert.equal((await right(key)).state, 'released');
  // 古い処理が起きて、自分で「送っていない」と決めた時は待たない
  const [k2, w] = await stuck();
  assert.equal(await done(w, 'failed', null, 'w#1'), true);
  assert.equal((await right(k2)).state, 'released');
  const [k3, x] = await stuck();
  await byHand(x, 'sent', EV);
  assert.equal((await right(k3)).state, 'sent');
});

test('見回りが unknown にした直接の送信も、30分たつまで手で戻せない', async () => {
  const resolve = async (h, s, ev = null) => (await svc('select public.send_right_resolve($1, $2, $3, null) r', [h, s, ev && JSON.stringify(ev)]))[0].r;
  const key = newKey();
  const a = await take(key);
  await db.query(`update public.send_rights set taken_at = now() - interval '5 hours' where case_key = $1`, [key]);
  await svc('select public.send_right_stop_stuck()');
  await assert.rejects(resolve(a.holder, 'released'), /may still be running/);
  assert.equal((await right(key)).state, 'unknown');
  await later(key);
  assert.equal(await resolve(a.holder, 'released'), true);
  // 次に取った人が自分で unknown にした物は待たない
  const b = await take(key);
  await finish(b.holder, 'unknown');
  assert.equal(await resolve(b.holder, 'released'), true);
});

test('ほかの経路でもう返信が出ていた時: この版は failed でも、案件は送信済みとして止まる', async () => {
  const key = newKey();
  const v = await version(key);
  await press(v);
  await claim(v);
  await done(v, 'failed', { elsewhere: 'sent', account: 'admin', other_gmail_message_id: 'g7' });
  assert.deepEqual([(await row(v)).state, (await right(key)).state], ['failed', 'sent']);
  assert.deepEqual(plain(await take(key, sd(), 'triage-2')), { ok: false, by: 'direct', state: 'sent' });
  await assert.rejects(version(key), /case is sent/);
  // 確認待ちにした物を、人が「返信済み」と決めた時も同じ
  const k2 = newKey();
  const w = await version(k2);
  await press(w);
  await claim(w);
  await done(w, 'unknown', { elsewhere: 'maybe' });
  assert.equal((await take(k2)).state, 'unknown');
  await byHand(w, 'failed', { elsewhere: 'sent' });
  assert.equal((await right(k2)).state, 'sent');
});

test('直接の送信を手で決着させるのは、unknown からだけ', async () => {
  const resolve = async (h, s, ev = null) => (await svc('select public.send_right_resolve($1, $2, $3, null) r', [h, s, ev && JSON.stringify(ev)]))[0].r;
  const key = newKey();
  const a = await take(key);
  assert.equal(await resolve(a.holder, 'released'), false);
  assert.equal(await resolve(a.holder, 'sent', EV), false);
  assert.equal((await right(key)).state, 'sending');
  await finish(a.holder, 'unknown');
  await assert.rejects(resolve(a.holder, 'sent'), /evidence/);
  assert.equal(await resolve(a.holder, 'released'), true);
  assert.equal(await resolve(a.holder, 'sent', EV), false);
});

test('途中で落ちた直接の送信: 10分で unknown。承認の版の分は触らない', async () => {
  const [k1, k2, k3] = [newKey(), newKey(), newKey()];
  await take(k1);
  await take(k2);
  const v = await version(k3);
  await press(v);
  await move(v, 'sending');
  await db.query(`update public.send_rights set taken_at = now() - interval '11 minutes' where case_key = any($1)`, [[k1, k3]]);
  assert.equal((await svc('select public.send_right_stop_stuck() n'))[0].n, 1);
  assert.deepEqual([(await right(k1)).state, (await right(k2)).state, (await right(k3)).state], ['unknown', 'sending', 'sending']);
});

test('権限: 表は service_role も読むだけ。ほかの人は表も関数も使えない', async () => {
  await svc('select * from public.send_rights');
  await assert.rejects(svc(`update public.send_rights set state = 'released'`), /permission denied/);
  await assert.rejects(svc('delete from public.send_rights'), /permission denied/);
  for (const role of ['anon', 'authenticated']) {
    await assert.rejects(as(role, OWNER, 'select * from public.send_rights'), /permission denied/);
    await assert.rejects(as(role, OWNER, `select public.send_right_take('k', '${sd()}', 'v', 'estate', null)`), /permission denied/);
    await assert.rejects(as(role, OWNER, `select public.send_right_finish('${sd()}', 'released', null, null)`), /permission denied/);
    await assert.rejects(as(role, OWNER, 'select public.send_right_stop_stuck()'), /permission denied/);
    await assert.rejects(as(role, OWNER, `select public.send_approval_finish('a', 'b', 'failed', null, null)`), /permission denied/);
    await assert.rejects(as(role, OWNER, `select public.send_right_resolve('${sd()}', 'released', null, null)`), /permission denied/);
  }
});

test('案件の鍵が無い前の形の依頼は、今までどおり押して送れる。権利の表には載らない', async () => {
  const id = sa();
  await svc(`insert into public.send_approvals (id, requested_by, channel, title, destination, body, expires_at) values ($1, '001', 'mail', '題', 'x', '本文', now() + interval '1 hour')`, [id]);
  const before = (await db.query('select count(*)::int c from public.send_rights')).rows[0].c;
  await press(id);
  await byHand(id, 'sending');
  await byHand(id, 'sent');
  assert.equal((await db.query('select count(*)::int c from public.send_rights')).rows[0].c, before);
});

test('戻す SQL: 承認の道は前と同じに動き、記録は残る', async () => {
  await db.exec('begin');
  const run = async (dir, f) => db.exec(readFileSync(new URL(`../supabase/${dir}/${f}`, import.meta.url), 'utf8').replace(/^(begin|commit);$/gm, ''));
  await run('migrations', '20270111_send_rights.sql');
  await run('migrations', '20270112_send_right_release.sql');
  await run('rollback', '20270113_send_right_wait_revert.sql');
  const w = await version(newKey());
  await press(w);
  await move(w, 'sending');
  await move(w, 'unknown');
  await byHand(w, 'failed');
  await run('rollback', '20270112_send_right_release_revert.sql');
  await run('rollback', '20270111_send_rights_revert.sql');
  const v = await version(newKey());
  await press(v);
  await byHand(v, 'sending');
  await byHand(v, 'sent', EV);
  assert.ok((await db.query('select count(*)::int c from public.send_rights')).rows[0].c > 0);
  await db.exec('rollback');
});
