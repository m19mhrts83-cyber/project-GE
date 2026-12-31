// 質問の予約・照会台帳（アイテム642）のマイグレーションを PGlite に当てて確かめる。架空の鍵だけを使う。
import { test, before, beforeEach } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { createHash } from 'node:crypto';
import { PGlite } from '@electric-sql/pglite';

const mig = (f) => readFileSync(new URL(`../supabase/migrations/${f}`, import.meta.url), 'utf8');
const sha = (s) => createHash('sha256').update(s).digest('hex');
const TOK = { banto: 'b'.repeat(64), jugemu: 'j'.repeat(64) };
const OPS = '20261229_ask_ledger_dup_mark_and_allowed_ops.sql';
const LAST = '20261230_ask_ledger_lookup_log.sql';
const NAMES = '20270107_ask_ledger_specialist_names.sql';
const K = ['zz_theme', 'zz_target', 'zz_go'];
let db;

before(async () => {
  db = new PGlite();
  await db.exec(`create role anon nologin; create role authenticated nologin; create role service_role nologin;
                 grant usage on schema public to anon, authenticated, service_role;
                 alter default privileges in schema public grant all on tables to anon, authenticated, service_role;
                 alter default privileges in schema public grant execute on functions to anon, authenticated, service_role;
                 create table public.owner_decisions (id bigserial primary key); insert into public.owner_decisions default values;`);
  // どれも2回当たる。ただし direct は read_only の前だけ（後は止まる。下のテスト）
  for (const f of ['20261227_ask_ledger.sql', '20261227_ask_ledger_direct.sql']) for (let i = 0; i < 2; i++) await db.exec(mig(f));
  for (let i = 0; i < 2; i++) await db.exec(mig('20261228_ask_ledger_direct_read_only.sql'));
  for (const f of [OPS, LAST, NAMES]) for (let i = 0; i < 2; i++) await db.exec(mig(f));
  for (const [agent, t] of Object.entries(TOK)) await db.query(`insert into ask_private.direct_tokens (agent,label,token_sha256) values ($1,'test',$2)`, [agent, sha(t)]);
});
beforeEach(async () => {
  await rpc('ask_purge_test');
  for (const [kind, code] of [['theme', 'zz_theme'], ['target', 'zz_target'], ['qtype', 'zz_go'], ['qtype', 'zz_when']]) await rpc('ask_key_add', kind, code, '試し', 'taisa', true);
});

const asRole = async (role, sql, params) => {
  await db.exec(`set role ${role}`);
  try { return (await db.query(sql, params)).rows[0]?.r; } finally { await db.exec('reset role'); }
};
const rpc = (fn, ...a) => asRole('service_role', `select public.${fn}(${a.map((_, i) => `$${i + 1}`).join(',')}) r`, a);
const days = (n) => new Date(Date.now() + n * 864e5).toISOString();
const take = (agent, key = K, o = {}) => rpc('ask_take', ...key, agent, '試しの質問', null, 60, o.req ?? null, o.by ?? null, o.note ?? null);
const lookup = (key = K) => rpc('ask_lookup', ...key);
const direct = async (tok, op, p = {}) => {
  await db.query(`select set_config('request.headers', $1, false)`, [JSON.stringify(tok ? { 'x-ask-token': TOK[tok] ?? tok } : {})]);
  try { return await asRole('anon', 'select public.ask_direct($1,$2) r', [op, p]); }
  finally { await db.exec(`select set_config('request.headers', '', false)`); }
};
const asked = async (agent = 'hawk') => {
  const { ask_id } = await take(agent);
  const { send_id } = await rpc('ask_send_begin', ask_id, agent, 'first', 'test_sink');
  const r = await rpc('ask_send_result', send_id, agent, 'sent', 'sink:1');
  return { ask_id, send_id, r };
};

test('① 回答済みは前の答えを使う・期限が過ぎた答えだけ聞ける', async () => {
  const { ask_id } = await take('taisa');
  assert.equal((await rpc('ask_answer', ask_id, 'taisa', 'answered', '進めてよい', '今月だけ', null, 'ref:1', 1, new Date(Date.now() + 5 * 3600e3).toISOString())).ok, true);
  const l = await lookup();
  assert.deepEqual([l.action, l.answer_summary, l.answer_condition, l.owner_decision_id], ['use_previous', '進めてよい', '今月だけ', 1]);
  const t = await take('hawk');
  assert.deepEqual([t.ok, t.action], [false, 'use_previous']);
  await rpc('ask_test_shift', ask_id, 6);
  assert.deepEqual([(await lookup()).action, (await lookup()).kind], ['ask_ok', 'answer_expired']);
});

test('② 言い回しが違っても鍵が同じなら止まる・問いの型だけ違う物は大佐が決める', async () => {
  await take('banto');
  const again = await rpc('ask_take', ...K, 'hawk', 'まったく違う言い回し');
  assert.deepEqual([again.ok, again.action, again.holder], [false, 'wait', 'banto']);
  const when = ['zz_theme', 'zz_target', 'zz_when'];
  assert.equal((await lookup(when)).kind, 'similar');
  assert.equal((await take('hawk', when)).ok, false);
  assert.equal((await take('hawk', when, { by: 'hawk', note: 'x' })).kind, 'invalid_clear');
  assert.equal((await take('hawk', when, { by: 'taisa' })).kind, 'invalid_clear');
  assert.equal((await take('hawk', when, { by: 'taisa', note: '別の質問' })).ok, true);
  // 生きている同じ鍵の行は、大佐の印があっても二重に取れない
  assert.equal((await take('hawk', K, { by: 'taisa', note: '別' })).ok, false);
});

test('一覧に無い鍵は「聞いてよい」にならない・試しの鍵は本番の行に使えない', async () => {
  assert.deepEqual([(await lookup(['nope', 'zz_target', 'zz_go'])).ok, (await lookup(['nope', 'zz_target', 'zz_go'])).fields], [false, 'theme']);
  assert.equal((await rpc('ask_lookup', ...K, false)).kind, 'unknown_key');
  assert.equal((await rpc('ask_key_add', 'theme', 'zz_x', 'x', 'hawk', true)).kind, 'not_allowed');
});

test('③ 取れるのは1体・表への直接の追加も索引が止める', async () => {
  assert.equal((await take('hawk')).ok, true);
  const b = await take('banto');
  assert.deepEqual([b.ok, b.kind, b.holder], [false, 'claimed', 'hawk']);
  await assert.rejects(() => db.query(`insert into ask_ledger (theme,target,qtype,holder,expires_at,is_test) values ('zz_theme','zz_target','zz_go','banto',now()+interval '1h',true)`), /ask_ledger_one_open/);
});

test('取っただけの行は期限で空く・期限が切れた担当は送れない', async () => {
  const a = await take('hawk');
  await rpc('ask_test_shift', a.ask_id, 2);
  assert.equal((await rpc('ask_send_begin', a.ask_id, 'hawk', 'first', 'test_sink')).kind, 'claim_expired');
  const b = await take('banto');
  assert.equal(b.ok, true);
  const rows = (await db.query('select id,status,prev_id from ask_ledger order by id')).rows;
  assert.deepEqual(rows.map((r) => r.status), ['expired', 'claimed']);
  assert.equal(rows[1].prev_id, a.ask_id);
});

test('④ 送信権は1回だけ。送信中・結果不明は時間が過ぎても空かず、取り直せない', async () => {
  const a = await take('hawk');
  const s = await rpc('ask_send_begin', a.ask_id, 'hawk', 'first', 'test_sink');
  assert.equal(s.ok, true);
  await rpc('ask_test_shift', a.ask_id, 72);
  for (const step of ['sending', 'unknown']) {
    assert.equal((await rpc('ask_send_begin', a.ask_id, 'hawk', 'first', 'test_sink')).kind, 'send_open');
    const l = await lookup();
    assert.deepEqual([l.action, l.kind, l.send_state], ['wait', 'sending', step]);
    assert.equal((await take('banto')).ok, false);
    if (step === 'sending') await rpc('ask_send_result', s.send_id, 'hawk', 'unknown');
  }
  assert.equal((await rpc('ask_send_result', s.send_id, 'banto', 'sent', 'x')).kind, 'not_holder');
  assert.equal((await rpc('ask_send_result', s.send_id, 'hawk', 'sent')).kind, 'place_ref_required');
  assert.equal((await rpc('ask_send_result', s.send_id, 'hawk', 'not_sent')).kind, 'evidence_required');
  assert.equal((await rpc('ask_send_result', s.send_id, 'hawk', 'sent', 'sink:1')).status, 'asked');
  assert.equal((await rpc('ask_send_begin', a.ask_id, 'hawk', 'first', 'test_sink')).kind, 'already_asked');
});

test('届いていないと確かめた時だけ、初回の送信権を取り直せる', async () => {
  const a = await take('hawk');
  const s = await rpc('ask_send_begin', a.ask_id, 'hawk', 'first', 'test_sink');
  assert.equal((await rpc('ask_send_result', s.send_id, 'hawk', 'not_sent', null, '試験先に質問IDなし')).status, 'claimed');
  assert.equal((await rpc('ask_send_begin', a.ask_id, 'hawk', 'first', 'test_sink')).ok, true);
});

test('⑤ 質問済みは24時間超でも空かない・フォローは翌日に1回だけ', async () => {
  const { ask_id, r } = await asked();
  const jst = new Date(new Date(r.next_followup_at).getTime() + 9 * 3600e3);
  assert.equal(jst.toISOString().slice(11, 16), '08:00');
  assert.equal(jst.toISOString().slice(0, 10), new Date(Date.now() + 33 * 3600e3).toISOString().slice(0, 10));
  assert.equal((await rpc('ask_send_begin', ask_id, 'hawk', 'followup', 'test_sink')).kind, 'followup_not_due');
  await rpc('ask_test_shift', ask_id, 33);
  assert.equal((await take('banto')).kind, 'asked');
  assert.equal((await rpc('ask_send_begin', ask_id, 'banto', 'followup', 'test_sink')).kind, 'not_holder');
  const f = await rpc('ask_send_begin', ask_id, 'hawk', 'followup', 'test_sink');
  assert.equal(f.ok, true);
  assert.equal((await rpc('ask_send_begin', ask_id, 'hawk', 'followup', 'test_sink')).kind, 'send_open');
  assert.equal((await rpc('ask_send_result', f.send_id, 'hawk', 'sent', 'sink:2')).status, 'waiting');
  await rpc('ask_test_shift', ask_id, 48);
  assert.equal((await rpc('ask_send_begin', ask_id, 'hawk', 'followup', 'test_sink')).kind, 'no_followup_waiting');
  assert.equal((await lookup()).kind, 'waiting');
});

test('⑤ 回答済み・不要・保留・交代後の旧担当はフォローを取れない。新担当は続きから', async () => {
  for (const outcome of ['answered', 'not_needed', 'on_hold']) {
    await rpc('ask_purge_test');
    for (const [k, c] of [['theme', K[0]], ['target', K[1]], ['qtype', K[2]]]) await rpc('ask_key_add', k, c, '試し', 'taisa', true);
    const { ask_id } = await asked();
    await rpc('ask_test_shift', ask_id, 33);
    assert.equal((await rpc('ask_answer', ask_id, 'jugemu', outcome, '要旨', null, null, 'ref', null, null, new Date(Date.now() + 36e5).toISOString())).ok, true);
    assert.equal((await rpc('ask_send_begin', ask_id, 'hawk', 'followup', 'test_sink')).kind, `no_followup_${outcome}`);
  }
  const l = await lookup();
  assert.deepEqual([l.action, l.kind], ['wait', 'on_hold']);
  await rpc('ask_test_shift', l.ask_id, 2);
  assert.equal((await lookup()).action, 'ask_ok');
  assert.equal((await take('banto')).ok, true);
  assert.equal((await db.query('select status from ask_ledger where id=$1', [l.ask_id])).rows[0].status, 'hold_over');
});

test('付け替えは大佐か番頭だけ・理由が要る・旧担当は0通、新担当は1通まで', async () => {
  const { ask_id } = await asked();
  await rpc('ask_test_shift', ask_id, 33);
  assert.equal((await rpc('ask_handover', ask_id, 'banto', 'hawk', '枠切れ')).kind, 'not_allowed');
  assert.equal((await rpc('ask_handover', ask_id, 'banto', 'taisa', ' ')).kind, 'reason_required');
  assert.equal((await rpc('ask_handover', ask_id, 'banto', 'taisa', '枠切れ')).ok, true);
  assert.equal((await rpc('ask_send_begin', ask_id, 'hawk', 'followup', 'test_sink')).kind, 'not_holder');
  assert.equal((await rpc('ask_send_begin', ask_id, 'banto', 'first', 'test_sink')).kind, 'already_asked');
  assert.equal((await rpc('ask_send_begin', ask_id, 'banto', 'followup', 'test_sink')).ok, true);
});

test('送っている間に回答が入っても、結果の記録で状態を戻さない', async () => {
  const a = await take('hawk');
  const s = await rpc('ask_send_begin', a.ask_id, 'hawk', 'first', 'test_sink');
  await rpc('ask_answer', a.ask_id, 'banto', 'answered', '了承', null, null, 'ref');
  const r = await rpc('ask_send_result', s.send_id, 'hawk', 'sent', 'sink:1');
  assert.deepEqual([r.status, r.next_followup_at], ['answered', null]);
  assert.equal((await rpc('ask_answer', a.ask_id, 'banto', 'answered', '別', null, null, 'ref')).kind, 'already_answered');
});

test('⑥ 同じ受付の依頼は2回処理しても1行・別の担当や鍵では使えない', async () => {
  const a = await take('miss_lemon', K, { req: 'slack:1' });
  const b = await take('miss_lemon', K, { req: 'slack:1' });
  assert.deepEqual([b.ok, b.kind, b.ask_id], [true, 'duplicate_request', a.ask_id]);
  assert.equal((await take('hawk', K, { req: 'slack:1' })).kind, 'request_mismatch');
});

test('試しの行は試験先だけ・本番の行は時刻を動かせず片付けでも消えない', async () => {
  const a = await take('hawk');
  assert.equal((await rpc('ask_send_begin', a.ask_id, 'hawk', 'first', 'slack_dm')).kind, 'dest_not_allowed');
  const live = await rpc('ask_take', 'ai_ops', 'general', 'policy', 'taisa', null, null, 60, null, null, null, null, false);
  assert.equal(live.ok, true);
  assert.equal((await rpc('ask_send_begin', live.ask_id, 'taisa', 'first', 'test_sink')).kind, 'dest_not_allowed');
  assert.equal((await rpc('ask_test_shift', live.ask_id, 5)).kind, 'not_test_row');
  await rpc('ask_purge_test');
  assert.equal((await db.query('select count(*)::int n from ask_ledger')).rows[0].n, 1);
  await rpc('ask_release', live.ask_id, 'taisa');
});

test('直接の口: 担当は鍵で決まり、名乗り・大佐だけの操作・知らない項目は拒否', async () => {
  assert.equal((await direct(null, 'keys')).kind, 'not_authorized');
  assert.equal((await direct('wrong', 'lookup', {})).kind, 'not_authorized');
  const key = { theme: K[0], target: K[1], qtype: K[2] };
  assert.equal((await direct('banto', 'take', { ...key, agent: 'jugemu' })).kind, 'field_not_allowed');
  assert.equal((await direct('banto', 'take', { ...key, cleared_by: 'taisa' })).kind, 'field_not_allowed');
  for (const op of ['handover', 'key_add', 'purge_test', null]) assert.equal((await direct('banto', op)).kind, 'op_not_allowed');
  const a = await direct('banto', 'take', key);
  assert.deepEqual([a.ok, a.holder], [true, 'banto']);
  assert.deepEqual([(await direct('jugemu', 'take', key)).ok, (await direct('jugemu', 'lookup', key)).holder], [false, 'banto']);
  assert.equal((await direct('jugemu', 'send_begin', { ask_id: a.ask_id, kind: 'first', dest: 'test_sink' })).kind, 'not_holder');
  const s = await direct('banto', 'send_begin', { ask_id: a.ask_id, kind: 'first', dest: 'test_sink' });
  assert.equal((await direct('banto', 'send_result', { send_id: s.send_id, result: 'sent', place_ref: 'sink:1' })).status, 'asked');
  assert.equal((await direct('jugemu', 'open')).items.length, 1);
  assert.equal((await direct('jugemu', 'answer', { ask_id: a.ask_id, outcome: 'answered', summary: '了承', ref: 'r', valid_until: days(30) })).ok, true);
  assert.equal((await direct('banto', 'answer', { ask_id: 'abc' })).kind, 'invalid_value');
  await db.exec(`update ask_private.direct_tokens set revoked_at=now() where agent='jugemu'`);
  assert.equal((await direct('jugemu', 'keys')).kind, 'not_authorized');
  await db.exec(`update ask_private.direct_tokens set revoked_at=null`);
});

test('直接の口: 試し専用の鍵は本番の行に触れない', async () => {
  const live = await rpc('ask_take', 'ai_ops', 'general', 'fact', 'banto', null, null, 60, null, null, null, null, false);
  assert.equal(live.ok, true);
  assert.equal((await direct('banto', 'release', { ask_id: live.ask_id })).kind, 'not_found');
  assert.equal((await direct('banto', 'answer', { ask_id: live.ask_id, outcome: 'answered', summary: 'x', ref: 'r' })).kind, 'not_found');
  assert.equal((await direct('banto', 'open')).items.length, 0);
  assert.equal((await direct('banto', 'lookup', { theme: 'ai_ops', target: 'general', qtype: 'fact' })).action, 'ask_ok');
});

test('権限: anon・authenticated が呼べるのは ask_direct だけ。service_role も表は読むだけ', async () => {
  const fns = (await db.query(`select p.proname f, r.rolname r from pg_proc p join pg_namespace n on n.oid=p.pronamespace, pg_roles r
    where n.nspname in ('public','ask_private') and (p.proname like 'ask\\_%' or n.nspname='ask_private') and r.rolname in ('anon','authenticated')
      and has_function_privilege(r.rolname, p.oid, 'execute')`)).rows;
  assert.deepEqual(fns, [{ f: 'ask_direct', r: 'anon' }]);
  const tbl = (await db.query(`select r.rolname||':'||t||':'||pr x from unnest(array['ask_ledger','ask_ledger_keys','ask_ledger_sends']) t,
    unnest(array['select','insert','update','delete','truncate']) pr, pg_roles r
    where r.rolname in ('anon','authenticated','service_role') and has_table_privilege(r.rolname, 'public.'||t, pr) order by 1`)).rows.map((r) => r.x);
  assert.deepEqual(tbl, ['service_role:ask_ledger:select', 'service_role:ask_ledger_keys:select', 'service_role:ask_ledger_sends:select']);
  await assert.rejects(() => asRole('anon', 'select id r from public.ask_ledger'), /permission denied/);
  await assert.rejects(() => asRole('anon', `select public.ask_take('a','b','c','banto') r`), /permission denied/);
});

test('点検1: 空・短い鍵は通らず、空の鍵の sha256 は登録できない', async () => {
  await assert.rejects(() => db.query(`insert into ask_private.direct_tokens (agent,label,token_sha256) values ('banto','空',$1)`, [sha('')]), /direct_tokens_not_empty/);
  // 仮に登録されていても、照合の前に長さで止まる
  await db.query(`insert into ask_private.direct_tokens (agent,label,token_sha256) values ('banto','短い',$1)`, [sha('x'.repeat(63))]);
  for (const t of [null, '', 'x'.repeat(63)]) {
    await db.query(`select set_config('request.headers', $1, false)`, [JSON.stringify(t == null ? {} : { 'x-ask-token': t })]);
    assert.deepEqual(await asRole('anon', `select public.ask_direct('keys') r`), { ok: false, kind: 'not_authorized' });
  }
  await db.exec(`select set_config('request.headers', '', false); select public.ask_direct('keys');`);
  await db.exec(`delete from ask_private.direct_tokens where label='短い'`);
});

test('点検2: 直接の口の返事に is_test が付き、指定と違えば何もしない', async () => {
  const key = { theme: K[0], target: K[1], qtype: K[2] };
  const r = await direct('banto', 'take', { ...key, expect_test: false });
  assert.deepEqual(r, { ok: false, kind: 'mode_mismatch', is_test: true });
  assert.equal((await db.query('select count(*)::int n from ask_ledger where is_test')).rows[0].n, 0);
  for (const p of [key, { ...key, expect_test: true }, { ...key, agent: 'x' }]) assert.equal((await direct('banto', 'lookup', p)).is_test, true);
  await db.exec(`update ask_private.direct_tokens set test_only=false where agent='banto'`);
  assert.equal((await direct('banto', 'lookup', { theme: 'ai_ops', target: 'general', qtype: 'done', expect_test: false })).is_test, false);
  await db.exec(`update ask_private.direct_tokens set test_only=true`);
});

test('点検3: 届いたか不明の送信が残る保留は、期限の後も空かない。確かめたら空く', async () => {
  for (const unknown of [false, true]) {
    const target = `zz_hold_${unknown}`;
    await rpc('ask_key_add', 'target', target, '試し', 'taisa', true);
    const key = [K[0], target, K[2]];
    const a = await take('hawk', key);
    const s = await rpc('ask_send_begin', a.ask_id, 'hawk', 'first', 'test_sink');
    if (unknown) await rpc('ask_send_result', s.send_id, 'hawk', 'unknown');
    await rpc('ask_answer', a.ask_id, 'banto', 'on_hold', '後で', null, null, 'r', null, null, days(1));
    await rpc('ask_test_shift', a.ask_id, 48);
    const l = await lookup(key);
    assert.deepEqual([l.action, l.kind, l.send_state], ['wait', 'on_hold', unknown ? 'unknown' : 'sending']);
    assert.equal((await take('banto', key)).ok, false);
    assert.equal((await lookup([K[0], target, 'zz_when'])).kind, 'similar');
    await rpc('ask_send_result', s.send_id, 'taisa', 'sent', 'sink:1');
    assert.deepEqual([(await lookup(key)).action, (await lookup(key)).kind], ['ask_ok', 'hold_over']);
    assert.equal((await take('banto', key)).ok, true);
  }
});

test('点検4: 直接の口の回答は、もう聞いた行だけ・期限は必須で90日まで・書いた者が照会に出る', async () => {
  const a = await take('hawk');
  const ans = (o = {}) => direct('jugemu', 'answer', { ask_id: a.ask_id, outcome: 'answered', summary: '了承', ref: 'r', valid_until: days(30), ...o });
  assert.equal((await ans()).kind, 'answer_not_allowed_claimed');
  const s = await rpc('ask_send_begin', a.ask_id, 'hawk', 'first', 'test_sink');
  assert.equal((await ans()).kind, 'answer_not_allowed_sending');
  await rpc('ask_send_result', s.send_id, 'hawk', 'sent', 'sink:1');
  for (const v of [null, days(-1), days(91), 'infinity']) assert.equal((await ans({ valid_until: v })).kind, 'until_required_within_90_days');
  assert.equal((await ans({ outcome: 'on_hold' })).kind, 'until_required_within_90_days');
  assert.equal((await ans()).ok, true);
  assert.equal((await lookup()).answer_recorded_by, 'jugemu');
});

test('点検6: 聞き直して保留になった後は、期限が過ぎても古い答えを復活させない', async () => {
  const old = await take('taisa');
  await rpc('ask_answer', old.ask_id, 'taisa', 'answered', '古い答え', null, null, 'r');
  // 大佐の印で取っただけ（聞いていない）なら、期限切れの後は古い答えのまま
  const idle = await take('hawk', K, { by: 'taisa', note: '条件が変わった' });
  await rpc('ask_test_shift', idle.ask_id, 2);
  assert.equal((await lookup()).action, 'use_previous');
  const b = await take('hawk', K, { by: 'taisa', note: '条件が変わった' });
  await rpc('ask_answer', b.ask_id, 'hawk', 'on_hold', '後で', null, null, 'r', null, null, days(1));
  await rpc('ask_test_shift', b.ask_id, 48);
  assert.deepEqual([(await lookup()).action, (await lookup()).kind], ['ask_ok', 'hold_over']);
  assert.equal((await lookup([K[0], K[1], 'zz_when'])).action, 'ask_ok');
  const c = await take('banto');
  assert.equal(c.ok, true);
  await rpc('ask_release', c.ask_id, 'banto');
  assert.equal((await lookup()).action, 'ask_ok');
});

test('点検7: 同じ受付の再処理は、終わった行・期限切れ・もう送った行で ok を返さない', async () => {
  const req = (n) => take('miss_lemon', K, { req: `slack:${n}` });
  const a = await req(1);
  await rpc('ask_release', a.ask_id, 'miss_lemon');
  assert.deepEqual(await req(1), { ok: false, kind: 'request_closed', ask_id: a.ask_id, status: 'released' });
  const b = await req(2);
  await rpc('ask_test_shift', b.ask_id, 2);
  assert.deepEqual([(await req(2)).kind, (await req(2)).status], ['request_closed', 'expired']);
  const c = await req(3);
  const s = await rpc('ask_send_begin', c.ask_id, 'miss_lemon', 'first', 'test_sink');
  await rpc('ask_send_result', s.send_id, 'miss_lemon', 'sent', 'sink:1');
  assert.deepEqual([(await req(3)).ok, (await req(3)).action, (await req(3)).kind], [false, 'wait', 'asked']);
  await rpc('ask_answer', c.ask_id, 'taisa', 'answered', '了承', null, null, 'r');
  assert.deepEqual([(await req(3)).kind, (await req(3)).status], ['request_closed', 'answered']);
});

test('read_only を足した後に direct を当て直すと止まり、関数・表・権限は変わらない', async () => {
  const state = async () => (await db.query(`select
    (select json_agg(json_build_array(p.oid::regprocedure::text, p.prosrc, p.proacl::text) order by p.oid) from pg_proc p
      where p.oid in ('public.ask_direct(text,jsonb)'::regprocedure, 'ask_private.direct_call(text,boolean,text,jsonb)'::regprocedure)) f,
    (select json_agg(json_build_array(conname, pg_get_constraintdef(oid)) order by conname) from pg_constraint where conrelid = 'ask_private.direct_tokens'::regclass) c,
    (select json_agg(t order by t.id) from ask_private.direct_tokens t) rows`)).rows[0];
  const before = await state();
  await assert.rejects(() => db.exec(mig('20261227_ask_ledger_direct.sql')), /20261228_ask_ledger_direct_read_only\.sql is already applied/);
  assert.deepEqual(await state(), before);
  await assert.rejects(() => db.exec(mig('20261228_ask_ledger_direct_read_only.sql')), /20261229_ask_ledger_dup_mark_and_allowed_ops\.sql is already applied/);
  await db.exec('rollback').catch(() => {});
  await assert.rejects(() => db.exec(mig(OPS)), /20261230_ask_ledger_lookup_log\.sql is already applied/);
  await db.exec('rollback').catch(() => {});
  assert.match(before.f.map((x) => x[1]).join(), /ask_lookup_logged/);
  assert.deepEqual(await state(), before);
  assert.match(before.f.map((x) => x[1]).join(), /read_only[^]*allowed_ops/);
});

test('ミス・レモンは絞った鍵でしか登録できず、読みだけの鍵では照会・一覧・未完了以外は断られる', async () => {
  const add = (ro, tok = 'l') => db.query(`insert into ask_private.direct_tokens (agent,label,token_sha256,read_only) values ('miss_lemon','test',$1,$2)`, [sha(tok.repeat(64)), ro]);
  await assert.rejects(() => add(false), /direct_tokens_miss_lemon_limited/);
  await assert.rejects(() => db.query(`insert into ask_private.direct_tokens (agent,label,token_sha256) values ('miss_lemon','test',$1)`, [sha('l'.repeat(64))]), /direct_tokens_miss_lemon_limited/);
  await add(true);
  await assert.rejects(() => db.exec(`update ask_private.direct_tokens set read_only=false where agent='miss_lemon'`), /direct_tokens_miss_lemon_limited/);
  await assert.rejects(() => db.query(`insert into ask_private.direct_tokens (agent,label,token_sha256) values ('hawk','x',$1)`, [sha('h'.repeat(64))]), /direct_tokens_agent_check/);
  const lemon = 'l'.repeat(64);
  const key = { theme: K[0], target: K[1], qtype: K[2] };
  const a = await take('banto');
  assert.deepEqual([(await direct(lemon, 'lookup', key)).action, (await direct(lemon, 'keys')).ok], ['wait', true]);
  assert.deepEqual([(await direct(lemon, 'open')).me, (await direct(lemon, 'open')).items.length], ['miss_lemon', 1]);
  const writes = { take: key, release: { ask_id: a.ask_id }, send_begin: { ask_id: a.ask_id, kind: 'first', dest: 'test_sink' }, send_result: { send_id: 1, result: 'unknown' }, answer: { ask_id: a.ask_id }, dup_mark: { ask_id: a.ask_id }, handover: {} };
  for (const [op, p] of [...Object.entries(writes), [null, {}], ['LOOKUP', key]]) {
    assert.deepEqual(await direct(lemon, op, p), { ok: false, kind: 'op_not_allowed', is_test: true }, String(op));
  }
  // 自分の名前の行（代行で登録した物）も、この鍵では動かせない
  await rpc('ask_release', a.ask_id, 'banto');
  const mine = await take('miss_lemon');
  assert.equal((await direct(lemon, 'release', { ask_id: mine.ask_id })).kind, 'op_not_allowed');
  // 読みだけの印は担当の名前によらず効き、付いていない鍵は今までどおり書ける
  await db.exec(`update ask_private.direct_tokens set read_only=true where agent='banto'`);
  try { assert.equal((await direct('banto', 'take', key)).kind, 'op_not_allowed'); }
  finally { await db.exec(`update ask_private.direct_tokens set read_only=false where agent='banto'`); }
  await rpc('ask_release', mine.ask_id, 'miss_lemon');
  assert.equal((await direct('banto', 'take', key)).ok, true);
});

const LEMON = 'z'.repeat(64);
const LEMON_OPS = ['lookup', 'keys', 'open', 'take', 'send_begin', 'send_result', 'answer', 'dup_mark'];
const lemonKey = async (ops = LEMON_OPS) => {
  await db.exec(`delete from ask_private.direct_tokens where agent='miss_lemon'`);
  await db.query(`insert into ask_private.direct_tokens (agent,label,token_sha256,allowed_ops) values ('miss_lemon','test',$1,$2)`, [sha(LEMON), ops]);
};

test('ミス・レモンの限った書き: 取る→送信権→結果→回答が通り、返却・付け替え・一覧に足すは断られる', async () => {
  for (const bad of [null, [], [...LEMON_OPS, 'release'], ['handover'], ['lookup', null]]) await assert.rejects(() => lemonKey(bad), /direct_tokens_(miss_lemon_limited|allowed_ops_known)/, String(bad));
  await lemonKey();
  const key = { theme: K[0], target: K[1], qtype: K[2] };
  const a = await direct(LEMON, 'take', { ...key, summary: '試し', request_id: 'r1' });
  assert.deepEqual([a.ok, a.holder, a.is_test], [true, 'miss_lemon', true]);
  for (const [op, p] of [['release', { ask_id: a.ask_id }], ['handover', { ask_id: a.ask_id }], ['key_add', {}], ['test_shift', {}], [null, {}]]) {
    assert.deepEqual(await direct(LEMON, op, p), { ok: false, kind: 'op_not_allowed', is_test: true }, String(op));
  }
  const s = await direct(LEMON, 'send_begin', { ask_id: a.ask_id, kind: 'first', dest: 'test_sink' });
  assert.equal(s.kind, 'send_right');
  assert.equal((await direct(LEMON, 'send_result', { send_id: s.send_id, result: 'sent', place_ref: 'sink:1' })).kind, 'recorded');
  assert.equal((await direct(LEMON, 'answer', { ask_id: a.ask_id, outcome: 'answered', summary: '了承', ref: 'r', valid_until: days(5) })).kind, 'answered');
  const l = (await db.query('select holder, answer_recorded_by from public.ask_ledger where id=$1', [a.ask_id])).rows[0];
  assert.deepEqual(l, { holder: 'miss_lemon', answer_recorded_by: 'miss_lemon' });
});

test('ミス・レモンはほかの AI の行を送れず、名乗れず、本番の行に触れない', async () => {
  await lemonKey();
  const other = await take('jugemu');
  assert.deepEqual([(await direct(LEMON, 'send_begin', { ask_id: other.ask_id, kind: 'first', dest: 'test_sink' })).kind], ['not_holder']);
  const s = await rpc('ask_send_begin', other.ask_id, 'jugemu', 'first', 'test_sink');
  assert.equal((await direct(LEMON, 'send_result', { send_id: s.send_id, result: 'sent', place_ref: 'x' })).kind, 'not_holder');
  assert.equal((await direct(LEMON, 'take', { theme: 'a', target: 'b', qtype: 'c', agent: 'taisa' })).kind, 'field_not_allowed');
  assert.equal((await direct(LEMON, 'lookup', { theme: 'a', target: 'b', qtype: 'c', expect_test: false })).kind, 'mode_mismatch');
  // 一覧の無い鍵（番頭・ジュゲム）は今までどおり返せる。読みだけの印は一覧より先に効く
  await rpc('ask_send_result', s.send_id, 'jugemu', 'not_sent', null, '確かめた');
  assert.equal((await direct('jugemu', 'release', { ask_id: other.ask_id })).kind, 'released');
  await db.exec(`update ask_private.direct_tokens set read_only=true where agent='miss_lemon'`);
  assert.equal((await direct(LEMON, 'take', { theme: K[0], target: K[1], qtype: K[2] })).kind, 'op_not_allowed');
});

test('重複の印: 自分が送って届いた質問か、質問ID なしの1行だけ', async () => {
  const mine = await take('banto');
  const mark = (tok, p) => direct(tok, 'dup_mark', p);
  assert.equal((await mark('banto', { ask_id: mine.ask_id })).kind, 'not_sender'); // まだ送っていない
  const s = await rpc('ask_send_begin', mine.ask_id, 'banto', 'first', 'test_sink');
  assert.equal((await mark('banto', { ask_id: mine.ask_id })).kind, 'not_sender'); // 届いたか分からない
  await rpc('ask_send_result', s.send_id, 'banto', 'sent', 'sink:1');
  assert.equal((await mark('jugemu', { ask_id: mine.ask_id })).kind, 'not_sender');
  const m = await mark('banto', { ask_id: mine.ask_id });
  assert.deepEqual([m.ok, m.kind, m.ask_id, m.in_ledger, m.is_test], [true, 'dup_marked', mine.ask_id, true, true]);
  assert.deepEqual([(await mark('banto', { ask_id: mine.ask_id })).kind, (await mark('banto', { ask_id: mine.ask_id })).mark_id], ['already_marked', m.mark_id]);
  assert.equal((await mark('banto', {})).kind, 'request_id_required');
  const n = await mark('banto', { request_id: 'c1', place: 'slack_dm' });
  assert.deepEqual([n.kind, n.ask_id, n.in_ledger], ['dup_marked', null, false]);
  assert.equal((await mark('banto', { request_id: 'c1' })).mark_id, n.mark_id);
  assert.notEqual((await mark('jugemu', { request_id: 'c1' })).mark_id, n.mark_id);
  assert.equal((await mark('banto', { request_id: 'c2', place: 'slack_channel' })).kind, 'invalid_value');
  assert.equal((await mark('banto', { request_id: 'c2', said_at: 'x' })).kind, 'invalid_value');
  for (const d of [-20, 2]) assert.equal((await mark('banto', { request_id: 'c2', said_at: days(d) })).kind, 'said_at_out_of_range');
  assert.equal((await mark('banto', { request_id: 'c2', note: '文' })).kind, 'field_not_allowed');
  assert.equal((await mark('banto', { ask_id: 999999 })).kind, 'not_found');
  // 試し/本番が違う行には付けられない（大佐側の口）
  assert.equal((await rpc('ask_dup_mark', 'banto', mine.ask_id, 'direct_chat', null, null, false)).kind, 'not_found');
  assert.equal((await rpc('ask_dup_mark', 'nobody', null, 'direct_chat', null, 'c9')).kind, 'invalid_agent');
  // 印を付けても質問の状態は変わらない。表は service_role でも読むだけ
  assert.equal((await lookup()).kind, 'asked');
  await assert.rejects(() => asRole('service_role', `insert into public.ask_ledger_dup_marks (agent,place,request_id) values ('taisa','direct_chat','x')`), /permission denied/);
  for (const role of ['anon', 'authenticated']) {
    await assert.rejects(() => asRole(role, 'select count(*) r from public.ask_ledger_dup_marks'), /permission denied/);
    await assert.rejects(() => asRole(role, `select public.ask_dup_mark('taisa',null,'direct_chat',null,'x') r`), /permission denied/);
  }
  await rpc('ask_purge_test');
  assert.equal((await db.query('select count(*)::int n from public.ask_ledger_dup_marks')).rows[0].n, 0);
});

const logs = async () => (await db.query('select agent, run_kind, candidate_id, action, after_send, is_test from public.ask_ledger_lookups where is_test order by id')).rows;

test('照会の記録: 3つの答えと引けない鍵が本文なしで1行ずつ残り、判定は ask_lookup と同じ', async () => {
  const key = { theme: K[0], target: K[1], qtype: K[2] };
  const look = (tok, o = {}) => direct(tok, 'lookup', { ...key, ...o });
  const a = await look('banto', { run_kind: 'morning_brief', candidate_id: 'b-1' });
  assert.deepEqual([a.action, a.logged], ['ask_ok', true]);
  const t = await take('banto', K, { req: 'b-1' });
  assert.equal((await look('jugemu', { run_kind: 'patrol', candidate_id: 'p:1.2' })).action, 'wait');
  await rpc('ask_answer', t.ask_id, 'taisa', 'answered', '秘密の答え', null, null, 'r');
  const { logged, is_test, ...same } = await look('jugemu', { after_send: true });
  assert.deepEqual([logged, is_test], [true, true]);
  assert.deepEqual(same, await lookup());
  assert.equal((await direct('banto', 'lookup', { ...key, theme: 'nai' })).kind, 'unknown_key');
  assert.deepEqual((await logs()).map((r) => Object.values(r)), [
    ['banto', 'morning_brief', 'b-1', 'ask_ok', false, true], ['jugemu', 'patrol', 'p:1.2', 'wait', false, true],
    ['jugemu', 'unknown', null, 'use_previous', true, true], ['banto', 'unknown', null, 'unknown_key', false, true]]);
  const cols = (await db.query(`select column_name c from information_schema.columns where table_name='ask_ledger_lookups' order by 1`)).rows.map((r) => r.c);
  assert.deepEqual(cols, ['action', 'after_send', 'agent', 'at', 'candidate_id', 'id', 'is_test', 'run_kind']); // 質問・答え・鍵の列は無い
});

test('照会の記録: 言葉は印に入れられず、名乗れず、読みだけの線は変わらない', async () => {
  const key = { theme: K[0], target: K[1], qtype: K[2] };
  for (const o of [{ candidate_id: '物件の件' }, { candidate_id: 'a b' }, { candidate_id: '' }, { candidate_id: 'x'.repeat(61) }, { run_kind: 'brief' }, { after_send: 'たぶん' }]) {
    assert.equal((await direct('banto', 'lookup', { ...key, ...o })).kind, 'invalid_value', JSON.stringify(o));
  }
  assert.equal((await direct('banto', 'lookup', { ...key, agent: 'taisa' })).kind, 'field_not_allowed');
  assert.equal((await rpc('ask_lookup_logged', ...K, 'nobody')).kind, 'invalid_value');
  assert.equal((await logs()).length, 0);
  // ask_lookup は stable のまま。記録を残さない
  assert.equal((await db.query(`select provolatile v from pg_proc where proname='ask_lookup'`)).rows[0].v, 's');
  await lookup();
  assert.equal((await logs()).length, 0);
  // 読みだけの鍵: 照会は残るが、書く操作は断られ、台帳・送信の行は増えない
  await db.exec(`update ask_private.direct_tokens set read_only=true where agent='banto'`);
  try {
    assert.equal((await direct('banto', 'lookup', key)).logged, true);
    assert.equal((await direct('banto', 'take', key)).kind, 'op_not_allowed');
  } finally { await db.exec(`update ask_private.direct_tokens set read_only=false where agent='banto'`); }
  assert.equal((await db.query('select count(*)::int n from public.ask_ledger where is_test')).rows[0].n, 0);
  await assert.rejects(() => asRole('service_role', `insert into public.ask_ledger_lookups (action) values ('wait')`), /permission denied/);
  for (const role of ['anon', 'authenticated']) {
    await assert.rejects(() => asRole(role, 'select count(*) r from public.ask_ledger_lookups'), /permission denied/);
    await assert.rejects(() => asRole(role, `select public.ask_lookup_logged('a','b','c') r`), /permission denied/);
  }
  // 記録に失敗しても、照会の答えは返る
  await db.exec(`alter table public.ask_ledger_lookups add constraint zz_stop check (agent <> 'jugemu') not valid`);
  try { assert.deepEqual([(await direct('jugemu', 'lookup', key)).action, (await direct('jugemu', 'lookup', key)).logged], ['ask_ok', false]); }
  finally { await db.exec('alter table public.ask_ledger_lookups drop constraint zz_stop'); }
  await rpc('ask_purge_test');
  assert.equal((await logs()).length, 0);
});

test('スペシャリスト6体の名前だけが増え、前からの名前・権限・直接の口の鍵は変わらない', async () => {
  const ok = async (n) => (await db.query('select ask_private.agent_ok($1) r', [n])).rows[0].r;
  for (const n of ['taisa', 'banto', 'hawk', 'jugemu', 'miss_lemon', 'captain_300', 'specialist_001', 'specialist_006']) assert.equal(await ok(n), true, n);
  for (const n of ['specialist_000', 'specialist_007', 'specialist_0011', 'xspecialist_001', 'specialist_001\n', 'specialist', '', null]) assert.equal(await ok(n), false, String(n));
  assert.equal((await take('specialist_004')).holder, 'specialist_004');
  await rpc('ask_lookup_logged', ...K, 'specialist_004', 'adhoc', 'c-1', false, true);
  assert.equal((await db.query('select agent from public.ask_ledger_lookups order by id desc limit 1')).rows[0].agent, 'specialist_004');
  await assert.rejects(() => db.query(`insert into ask_private.direct_tokens (agent,label,token_sha256) values ('specialist_004','x',$1)`, [sha('s'.repeat(64))]), /direct_tokens_agent_check/);
  await assert.rejects(() => asRole('anon', `select ask_private.agent_ok('taisa') r`), /permission denied/);
});
