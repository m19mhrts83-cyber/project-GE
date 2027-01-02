// 写真つきの依頼の通し稽古（アイテム855・手順83）: 手元の DB（PGlite）と架空の写真だけ。本番の表は読み書きせず、何も送らない。
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import { mkdtempSync, readFileSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { deflateSync } from 'node:zlib';
import { PGlite } from '@electric-sql/pglite';
import { renderApprovalPage } from '../lib/sendApproval.ts';

const OWNER = '00000000-0000-0000-0000-000000000001';
const BOT = '00000000-0000-0000-0000-000000000002';
const SCRIPTS = fileURLToPath(new URL('../../../scripts/', import.meta.url));
const mig = (f) => readFileSync(new URL(`../supabase/migrations/${f}`, import.meta.url), 'utf8');
const py = (code, input) => execFileSync('python3', ['-c', `import sys, json; sys.path.insert(0, ${JSON.stringify(SCRIPTS)}); import send_approval as s\n${code}`], { input: JSON.stringify(input), encoding: 'utf8' });

// 表示できる架空の写真（320×180 の PNG）。色と白い帯の数で、どの依頼の写真かが目で分かる
const crc = (buf) => {
  let c = ~0;
  for (const x of buf) { c ^= x; for (let i = 0; i < 8; i++) c = (c >>> 1) ^ (0xedb88320 & -(c & 1)); }
  return ~c >>> 0;
};
const chunk = (type, data) => {
  const body = Buffer.concat([Buffer.from(type), data]);
  const out = Buffer.alloc(body.length + 8);
  out.writeUInt32BE(data.length, 0); body.copy(out, 4); out.writeUInt32BE(crc(body), body.length + 4);
  return out;
};
const png = (rgb, bars) => {
  const w = 320, h = 180;
  const head = Buffer.alloc(13);
  head.writeUInt32BE(w, 0); head.writeUInt32BE(h, 4); head.set([8, 2, 0, 0, 0], 8);
  const line = Buffer.concat([Buffer.from([0]), ...Array.from({ length: w }, (_, x) => Buffer.from(x % 80 >= 30 && x % 80 < 50 && x / 80 < bars ? [255, 255, 255] : rgb))]);
  return Buffer.concat([Buffer.from('89504e470d0a1a0a', 'hex'), chunk('IHDR', head), chunk('IDAT', deflateSync(Buffer.concat(Array(h).fill(line)))), chunk('IEND', Buffer.alloc(0))]);
};

// 作る: 本物の load_image と build_row（写真のファイルから行を組む）
const BUILD = `a = json.load(sys.stdin)
print(json.dumps(s.build_row(by="001", channel="form", title=a["title"], destination="架空のフォーム", body=a["body"], images=[s.load_image(a["image"])])))`;
// 取る: 本物の claim コマンド。保存先だけを、手元の DB の行を返す物に差し替える
const CLAIM = `a = json.load(sys.stdin)
class Fake:
    def __init__(self, *x, **k): pass
    def get(self, aid, cols="*"): return dict(a["row"])
    def move(self, aid, frm, fields, cols=""): return {**a["row"], **fields} if a["row"]["state"] in frm else None
# 手元の保存先とメール箱の代わりを渡す（本番の設定は使わない）
sys.exit(s.main(["claim", a["row"]["id"], "--by", "工兵"], store=Fake(), box_of=object()))`;

test('写真の依頼2件: 本人の画面に自分の写真が出る → 本人だけが押せる → claim は押した1件を枚数だけで返す', async () => {
  const dir = mkdtempSync(join(tmpdir(), 'rehearsal-'));
  const db = new PGlite();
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
  const as = async (role, uid, sql, params) => {
    await db.query(`select set_config('test.uid', $1, false)`, [uid]);
    await db.exec(`set role ${role}`);
    try { return (await db.query(sql, params)).rows; } finally { await db.exec('reset role'); }
  };
  const get = async (id) => (await db.query('select * from public.send_approvals where id = $1', [id])).rows[0];

  const made = [];
  for (const n of [1, 2]) {
    const file = join(dir, `photo${n}.png`);
    writeFileSync(file, n === 1 ? png([200, 40, 40], 1) : png([30, 80, 200], 2));
    const row = JSON.parse(py(BUILD, { title: `架空の依頼${n}`, body: `架空の本文${n}`, image: `${file}::架空の写真${n}` }));
    const cols = Object.keys(row);
    await as('service_role', '', `insert into public.send_approvals (${cols.join(',')}) values (${cols.map((_, i) => `$${i + 1}`).join(',')})`,
      cols.map((c) => (c === 'images' ? JSON.stringify(row[c]) : row[c])));
    made.push({ id: row.id, b64: readFileSync(file).toString('base64') });
  }
  const [a, b] = made;

  for (const [mine, other] of [[a, b], [b, a]]) {
    const html = renderApprovalPage(await get(mine.id), { url: `/send-approval/${mine.id}`, token: 't', viewer: 'owner', nowMs: Date.now() });
    assert.ok(html.includes(`data:image/png;base64,${mine.b64}`) && !html.includes(other.b64));
    assert.match(html, /この内容で送信する/);
    // 目で確かめる時だけ、画面の HTML を書き出す
    if (process.env.REHEARSAL_OUT) writeFileSync(join(process.env.REHEARSAL_OUT, `page${mine === a ? 1 : 2}.html`), html);
  }
  const press = async (uid, id) => (await as('authenticated', uid, 'select public.send_approval_press($1) r', [id]))[0].r;
  assert.equal((await press(BOT, a.id)).reason, 'not_owner');
  await assert.rejects(as('service_role', '', `update public.send_approvals set images = (select images from public.send_approvals where id = $2) where id = $1`, [a.id, b.id]), /immutable/);
  assert.equal((await press(OWNER, a.id)).ok, true);
  assert.deepEqual([(await get(a.id)).state, (await get(b.id)).state], ['pressed', 'waiting']);

  const out = py(CLAIM, { row: await get(a.id) });
  const got = JSON.parse(out);
  assert.deepEqual([got.id, got.body, got.images], [a.id, '架空の本文1', 1]);
  assert.ok(!out.includes(a.b64) && !out.includes('b64'));
  const waiting = await get(b.id);
  assert.throws(() => execFileSync('python3', ['-c', `import sys, json; sys.path.insert(0, ${JSON.stringify(SCRIPTS)}); import send_approval as s\n${CLAIM}`], { input: JSON.stringify({ row: waiting }), stdio: 'pipe' }));
  // 2件目も押して取ると、2件目の中身が返る（1件目と入れ替わらない）
  assert.equal((await press(OWNER, b.id)).ok, true);
  const second = JSON.parse(py(CLAIM, { row: await get(b.id) }));
  assert.deepEqual([second.id, second.body, second.images], [b.id, '架空の本文2', 1]);
  assert.deepEqual([(await get(a.id)).images[0].b64, (await get(b.id)).images[0].b64], [a.b64, b.b64]);
});
