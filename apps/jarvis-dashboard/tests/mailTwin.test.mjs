import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import vm from 'node:vm';
import ts from 'typescript';

// 双子（取込の経路が違う同じメール）の見分けと閉じ方（アイテム660）。
// 見分けの答えは Python（scripts/tests/test_mail_twin_close.py）と同じ fixtures/mailTwinCases.json で確かめる。
function load() {
  const source = readFileSync(new URL('../lib/mailTwin.ts', import.meta.url), 'utf8');
  const code = ts.transpileModule(source, { compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022 } }).outputText;
  const exports = {};
  vm.runInNewContext(code, { exports, console, require: (name) => { throw new Error(`Unexpected dependency ${name}`); } });
  return exports;
}

const m = load();
const CASES = JSON.parse(readFileSync(new URL('./fixtures/mailTwinCases.json', import.meta.url), 'utf8'));
const BASE = CASES[0];

test('Python と同じ答え（共有の見本）', () => {
  assert.ok(CASES.length >= 15);
  for (const c of CASES) {
    assert.equal(m.sameMailTwin(c.a, c.b), c.twin, c.name);
    assert.equal(m.sameMailTwin(c.b, c.a), c.twin, `${c.name}（逆順）`);
  }
});

// supabase-js の select/update の連鎖だけを真似る
function fakeSb(rows, { failSelect = false } = {}) {
  const table = new Map(rows.map((r) => [r.id, structuredClone(r)]));
  return {
    table,
    from() {
      const filters = [];
      let op = 'select';
      let patch = null;
      const q = {
        select() { return q; },
        eq(k, v) { filters.push((r) => r[k] === v); return q; },
        limit() { return run(); },
        update(p) { op = 'update'; patch = p; return q; },
      };
      function run() {
        if (failSelect && op === 'select') return Promise.resolve({ data: null, error: { message: 'down' } });
        const hit = [...table.values()].filter((r) => filters.every((f) => f(r)));
        if (op === 'update') for (const r of hit) Object.assign(r, structuredClone(patch));
        return Promise.resolve({ data: structuredClone(hit), error: null });
      }
      // update(...).eq().eq().select('id') で実行
      const origSelect = q.select;
      q.select = (...a) => (op === 'update' ? run() : origSelect(...a));
      return q;
    },
  };
}

const gha = (over = {}) => ({ ...BASE.a, id: 'gha-a', status: 'pending', payload: {}, ...over });
const mac = (over = {}) => ({ ...BASE.b, id: 'b', status: 'pending', payload: { slack_ma_digest_ts: '9.9', slack_ma_digest_channel: 'C9' }, ...over });

test('pending の双子だけを同じ状態にし、閉じた印を残す', async () => {
  const sb = fakeSb([gha({ status: 'skipped' }), mac()]);
  const closed = await m.closePendingTwins(sb, gha(), { status: 'skipped', action: 'skip', source: 'slack_ma', now: 'T' });
  assert.deepEqual(JSON.parse(JSON.stringify(closed)), [{ id: 'b', digestChannel: 'C9', digestTs: '9.9' }]);
  const r = sb.table.get('b');
  assert.equal(r.status, 'skipped');
  assert.equal(r.payload.twin_synced_from, 'gha-a');
  assert.deepEqual(JSON.parse(JSON.stringify(r.payload.slack_ma_twin_closed)), {
    by: 'gha-a', action: 'skip', status: 'skipped', prev_status: 'pending', at: 'T', source: 'slack_ma', rule: 'same_mail_twin',
  });
});

test('もう状態が変わった双子は上書きしない', async () => {
  for (const st of ['sent', 'todoist', 'snoozed', 'skipped']) {
    const sb = fakeSb([gha({ status: 'sent' }), mac({ status: st, payload: { k: 1 } })]);
    assert.equal((await m.closePendingTwins(sb, gha(), { status: 'sent', action: 'reply', source: 'x' })).length, 0);
    assert.equal(sb.table.get('b').status, st);
  }
});

test('続きの返信・別のメールは閉じない。sibling の印だけでも閉じない', async () => {
  const followup = mac({ id: 'c', subject: `Re: ${BASE.a.subject}`, original_body: 'ご返信ありがとうございます。では工期を一週間後ろにずらして進めます。よろしくお願いします。' });
  const stamped = mac({ id: 'd', original_body: '全く別の内容のメールです。来月の点検日程についてのご案内をお送りします。', payload: { slack_ma_dedupe_sibling_of: 'gha-a' } });
  const sb = fakeSb([gha({ status: 'sent' }), followup, stamped]);
  assert.equal((await m.closePendingTwins(sb, gha(), { status: 'sent', action: 'reply', source: 'x' })).length, 0);
  assert.equal(sb.table.get('c').status, 'pending');
  assert.equal(sb.table.get('d').status, 'pending');
});

test('読めない時は閉じない', async () => {
  const sb = fakeSb([mac()], { failSelect: true });
  assert.equal((await m.closePendingTwins(sb, gha(), { status: 'sent', action: 'reply', source: 'x' })).length, 0);
  assert.equal(sb.table.get('b').status, 'pending');
});

test('返信・見送り・回答済みでは双子を閉じ、Todoist では閉じない', () => {
  const src = readFileSync(new URL('../lib/mailActionSlackAction.ts', import.meta.url), 'utf8');
  const calls = [...src.matchAll(/closeTwinsAfterAction\(sb, row, "(\w+)", action/g)].map((x) => x[1]);
  assert.deepEqual(calls, ['skipped', 'sent', 'sent']); // 見送り・回答済み・メール返信の順
  const todoist = src.slice(src.indexOf('if (action === "todoist")'), src.indexOf('if (action === "done")'));
  assert.ok(!todoist.includes('closeTwinsAfterAction'));
});
