// 11/29 松野さん: 「探して」と聞いた時の「関連しそうな講座」が、講座・動画・解説などの言葉で関係ない講座になっていた。
import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import vm from 'node:vm';
import { fileURLToPath } from 'node:url';

const here = path.dirname(fileURLToPath(import.meta.url));
const dir = path.join(here, '../../../215_kamiooya/C1_cursor/1c_神・大家さん倶楽部_AI推進/神・大家さん倶楽部情報Q&Aチャットボット');
const ctx = { window: {} };
vm.createContext(ctx);
vm.runInContext(fs.readFileSync(path.join(dir, 'course_catalog.js'), 'utf8'), ctx);
const app = fs.readFileSync(path.join(dir, 'app.js'), 'utf8');
const body = app.match(/answerWaitCourses: \(query\) => \{[\s\S]*?\n  \},/)[0];
const pick = vm.runInContext('({' + body + '})', ctx).answerWaitCourses;
const titles = (q) => pick(q).map((r) => r.title);

test('related lessons follow the topic word, not 講座/動画/解説', () => {
  const t = titles('公庫について解説している講座の動画を探して');
  assert.ok(t.length > 0 && t.every((x) => x.includes('公庫')), t.join(' / '));
  assert.ok(!/グルコン/.test(t[0]), 'dedicated lesson first: ' + t[0]);
  assert.ok(titles('空室対策の講座を探してます').every((x) => x.includes('空室対策')));
  assert.equal(titles('おすすめの講座を教えて').length, 0);
});
