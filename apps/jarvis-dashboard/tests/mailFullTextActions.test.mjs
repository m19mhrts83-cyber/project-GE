import {test} from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import vm from 'node:vm';
import ts from 'typescript';
import * as fullText from '../lib/maFullTextView.ts';

function fixture(row) {
  let reminders = 0;
  const query = {select() {return this;}, eq() {return this;},
    async maybeSingle() {return {data: row, error: null};}};
  const modules = {
    '@/lib/maFullTextView': fullText,
    '@/lib/supabase/admin': {createServiceClient: () => ({from: () => query})},
    '@/lib/inquiryReminder': {applyInquiryReminder: async () => {reminders++; return {ok: true, message: '架空送信結果'};}},
    'next/cache': {revalidatePath: () => {}},
  };
  const code = ts.transpileModule(readFileSync(new URL('../lib/mailActionSlackAction.ts', import.meta.url), 'utf8'), {
    compilerOptions: {module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022},
  }).outputText;
  const exports = {};
  vm.runInNewContext(code, {exports, process: {env: {}}, require(key) {
    return modules[key] || new Proxy({}, {get: (_, name) => () => {throw Error(`Unexpected call ${key}:${String(name)}`);}});
  }});
  return {apply: exports.applyMailActionSlack, reminders: () => reminders};
}

test('催促行は原文なしでも既存の個別了承処理へ進む', async () => {
  const f = fixture({id: 'fictional-reminder', status: 'pending', payload: {inquiry_reminder: {state: 'ready'}}});
  const result = await f.apply('fictional-reminder', 'reply', {source: 'slack_modal', body: '架空の催促文'});
  assert.equal(result.ok, true);
  assert.equal(f.reminders(), 1);
});

test('原文なしの受信メールは判断できず、長い原文も返信画面から送れない', async () => {
  for (const body of ['', 'x'.repeat(12001)]) {
    const f = fixture({id: 'fictional-inbound', status: 'pending', original_body: body, payload: {}});
    const result = await f.apply('fictional-inbound', 'reply', {source: 'slack_modal', body: '架空返信'});
    assert.equal(result.ok, false);
    assert.equal(f.reminders(), 0);
  }
});
