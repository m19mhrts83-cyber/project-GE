import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import vm from 'node:vm';
import ts from 'typescript';
import { loadLib } from './load.mjs';

function fixture(row, { error = null, configured = true } = {}) {
  const calls = [];
  const query = { select() { return this; }, eq() { return this; },
    async maybeSingle() { return { data: row, error }; } };
  const modules = {
    'next/server': { NextResponse: { json: (body, options = {}) => ({ body, status: options.status || 200 }) } },
    '@/lib/actor': { botForbidden: async () => null },
    '@/lib/supabase': { serviceClient: () => configured ? { from: () => query } : null },
    '@/lib/ownerDecisionLog': { writeDecision: async () => { calls.push('log'); } },
    '@/lib/deskCore': loadLib('deskCore'),
    '@/lib/desk': {
      sendViaDashboard: async () => { calls.push('send'); return { ok: true }; },
      draftViaDashboard: async () => { calls.push('draft'); return { ok: true }; },
    },
  };
  const code = ts.transpileModule(readFileSync(new URL('../app/api/desk/reply/route.ts', import.meta.url), 'utf8'), {
    compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022 },
  }).outputText;
  const exports = {};
  vm.runInNewContext(code, { exports, require(key) {
    assert.ok(key in modules, `Unexpected module ${key}`);
    return modules[key];
  } });
  return { calls, post: (op) => exports.POST({ json: async () => ({
    itemId: 'fictional-reply', op, draft: '架空の返信', instruction: '架空の指示',
  }) }) };
}

test('未確認・表示上限超過・DB取得不可は返信APIでも止め、送信・下書き・ログを呼ばない', async () => {
  for (const op of ['compose', 'proofread', 'revise', 'send', 'gmail_draft']) {
    for (const row of [null, { original_body: '' }, { original_body: 'x'.repeat(3500) },
      { original_body: 'x'.repeat(8000) }, { original_body: 'x'.repeat(12001) },
      { original_body: '原文の一部', payload: { original_body_truncated: true } },
      { original_body: '原文の一部', payload: { original_body_length: 9000 } }]) {
      const f = fixture(row);
      assert.equal((await f.post(op)).status, 409);
      assert.deepEqual(f.calls, []);
    }
    for (const options of [{ error: { message: 'fixture error' } }, { configured: false }]) {
      const f = fixture({ original_body: '架空原文' }, options);
      assert.ok((await f.post(op)).status >= 400);
      assert.deepEqual(f.calls, []);
    }
  }
});

test('全文を表示できる8000〜12000字のメールは既存の返信処理へ渡す', async () => {
  for (const length of [8000, 9004, 12000]) {
    const f = fixture({ original_body: 'あ'.repeat(length - 4) + '末尾条件', payload: {
      original_body_version: 2, original_body_complete: true, original_body_length: length,
    } });
    assert.equal((await f.post('send')).status, 200);
    assert.deepEqual(f.calls, ['send']);
  }
});
