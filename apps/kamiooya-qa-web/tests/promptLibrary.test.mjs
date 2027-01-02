import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { createRaimoAuthGateway } from '../lib/raimoAuthGateway.ts';
import { publicPromptLibrary, PROMPT_LIBRARY_FEATURE } from '../lib/promptLibrary.ts';
import { PROMPT_LIBRARY_ENTRIES } from '../lib/promptLibraryData.ts';

const origin = 'https://offline.example';
const owner = { id: 'o1', email: 'owner@example.test', role: 'master_admin', status: 'approved', authVersion: '1' };
const admin = { id: 'a2', email: 'staff@example.test', role: 'admin', status: 'approved', authVersion: '1' };
const member = { id: 'u3', email: 'member@example.test', role: 'user', status: 'approved', authVersion: '1' };
const T = { o1: 'a'.repeat(64), a2: 'b'.repeat(64), u3: 'c'.repeat(64) };

function gateway(stage, extra = {}) {
  const tokens = new Map(Object.entries(T).map(([k, v]) => [v, k]));
  const handler = createRaimoAuthGateway({ origin, member: async id => ({ o1: owner, a2: admin, u3: member })[id] || null,
    sessions: { get: async t => tokens.has(t) ? { uid: tokens.get(t), authVersion: '1', expires: Date.now() + 60000 } : null, put: async () => {}, delete: async () => {} },
    authenticate: async () => null, allowLogin: async () => true, chatOwner: async () => null, forward: async () => ({}), attachmentSession: async () => ({}),
    featureFlags: async () => [{ feature: 'prompt_library', stage, owner_ids: ['owner@example.test'], reviewer_ids: [] }], ...extra });
  const req = (path, uid) => handler(new Request('https://g.example' + path, { headers: { Origin: origin, Authorization: 'Bearer ' + T[uid] } }));
  return { get: uid => req('/prompt-library', uid), features: uid => req('/features', uid) };
}

test('プロンプト集: 最初の段階（owner）は松野さんだけ。ほかの管理者・会員には「無い」と同じ 404', async () => {
  const g = gateway('owner');
  const ok = await g.get('o1');
  assert.equal(ok.status, 200);
  const body = await ok.json();
  assert.deepEqual(body.entries.map(e => e.id), ['area_research', 'area_map', 'listing_copy']);
  assert.equal((await g.get('a2')).status, 404);
  assert.equal((await g.get('u3')).status, 404);
  // 画面の出し分けに使う /features にも、見えない人には出ない
  assert.ok((await (await g.features('o1')).json()).features.prompt_library);
  assert.equal((await (await g.features('u3')).json()).features.prompt_library, undefined);
  assert.equal((await (await g.features('a2')).json()).features.prompt_library, undefined);
});

test('プロンプト集: スイッチ off・行が無い・壊れた段階では誰にも出ない。admins なら管理者だけ', async () => {
  assert.equal((await gateway('off').get('o1')).status, 404);
  assert.equal((await gateway('bogus').get('o1')).status, 404);
  const none = createRaimoAuthGateway({ origin, member: async () => owner,
    sessions: { get: async () => ({ uid: 'o1', authVersion: '1', expires: Date.now() + 60000 }), put: async () => {}, delete: async () => {} },
    authenticate: async () => null, allowLogin: async () => true, chatOwner: async () => null, forward: async () => ({}), attachmentSession: async () => ({}),
    featureFlags: async () => { throw new Error('db down'); } });
  assert.equal((await none(new Request('https://g.example/prompt-library', { headers: { Origin: origin, Authorization: 'Bearer ' + T.o1 } }))).status, 404);
  const g = gateway('admins');
  assert.equal((await g.get('a2')).status, 200);
  assert.equal((await g.get('u3')).status, 404);
});

test('プロンプト集: 中身の差し替え口（promptLibrary）を使い、壊れた行は落として長さを切る', async () => {
  const g = gateway('owner', { promptLibrary: async () => [
    { id: 'ok_one', title: 't', version: 'v1', updated_on: '2026-12-21', prompts: [{ label: '本文', text: 'x'.repeat(13000) }] },
    { id: 'BAD ID', title: 't', prompts: [{ text: 'x' }] },
    { id: 'no_body', title: 't', prompts: [] },
  ] });
  const body = await (await g.get('o1')).json();
  assert.deepEqual(body.entries.map(e => e.id), ['ok_one']);
  assert.equal(body.entries[0].prompts[0].text.length, 12000);
  assert.deepEqual(publicPromptLibrary(null), []);
});

test('プロンプト集の中身: 3本とも8つの欄と見本（入れた例→出てきた例→確かめた所）がそろっている', () => {
  const shaped = publicPromptLibrary(PROMPT_LIBRARY_ENTRIES);
  assert.equal(shaped.length, 3);
  for (const e of shaped) {
    assert.match(e.version, /^v\d/, e.id);
    assert.match(e.updated_on, /^\d{4}-\d{2}-\d{2}$/, e.id);
    // 版の欄は返事で300字に切られるので、その中に収める
    assert.ok(!e.version_note || e.version_note.length < 300, e.id + ' version_note');
    for (const k of ['benefit', 'suitable_ai']) assert.ok(e[k], e.id + ' ' + k);
    for (const k of ['prepare', 'prompts', 'follow_ups', 'checks', 'forbidden']) assert.ok(e[k].length > 0, e.id + ' ' + k);
    assert.ok(e.example && e.example.input && e.example.output && e.example.checked, e.id + ' example');
    // 会員が埋める所は ［　］。貼る先は本人の契約・利用枠。会員の投稿・添付は貼らない
    assert.ok(e.prompts.some(p => /［[^］]*］/.test(p.text)), e.id + ' 埋め欄');
    assert.match(e.suitable_ai, /契約・利用枠/);
    assert.ok(e.forbidden.some(f => /投稿/.test(f)), e.id + ' 投稿');
  }
  // 元が松野さんの実物か、仮の下書きかを版の欄に出す
  assert.match(shaped.find(e => e.id === 'area_research').version_note, /実物/);
  assert.match(shaped.find(e => e.id === 'area_map').version_note, /実物/);
  assert.match(shaped.find(e => e.id === 'listing_copy').version_note, /下書き.*差し替え/);
  // 1/2 松野さん: 確かめられない時は「不明」と書いて止まって聞く（エリア調査・周辺MAP Step1.1/1.2）。募集の文面は「確認が必要な表現」を言い回しだけに
  const txt = id => shaped.find(e => e.id === id).prompts.map(p => p.text);
  assert.match(txt('area_research')[0], /不明.*止まって/);
  assert.ok(txt('area_map').every(s => /不明.*止まって/.test(s)));
  assert.match(txt('listing_copy')[0], /確認が必要な表現」には、本文の中の言い回し/);
  // 周辺MAPは「調べる→確かめる」の2段
  assert.equal(shaped.find(e => e.id === 'area_map').prompts.length, 2);
  // 見本・本文に、メール・電話番号・金額（円）の形を入れない（実例は伏せ字）
  const all = JSON.stringify(PROMPT_LIBRARY_ENTRIES);
  assert.doesNotMatch(all, /[\w.+-]+@[\w-]+\.[\w.]+/);
  assert.doesNotMatch(all, /0\d{1,4}-\d{1,4}-\d{3,4}/);
  assert.doesNotMatch(all, /\d[\d,]*\s*(万円|円)/);
  // 入力欄の {変数} は残さない（［　］にする）
  assert.doesNotMatch(all, /\{[^}\n]{1,40}\}/);
  // 元にない URL（チャプロ・Raimo の入口）を会員に案内しない
  assert.doesNotMatch(all, /chapro\.jp|raimo\.buzz/);
});

test('プロンプト集のスイッチ: migration は owner だけで足し、既存の行は上書きしない', () => {
  const sql = readFileSync(new URL('../supabase/migrations/20261221_qa_feature_prompt_library.sql', import.meta.url), 'utf8');
  assert.equal(PROMPT_LIBRARY_FEATURE, 'prompt_library');
  assert.match(sql, /'prompt_library', 'owner', owner_ids, '\{\}'::text\[\]/);
  assert.match(sql, /on conflict \(feature\) do nothing/);
  assert.doesNotMatch(sql, /'(all|admins)'/);
});
