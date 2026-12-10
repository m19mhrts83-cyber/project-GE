import test from 'node:test';
import assert from 'node:assert/strict';
import {resolveNamedLesson,lessonExcerpts,mayBeNamedLessonRequest} from '../lib/namedLesson.ts';
const title='【実践】AGビジネスサポート、または類似の不動産担保ローンの活用';
const rows=[{id:121,title:title+'（動画912422910）',meta_json:{lesson_slug:'agbusinesssupport_loan'}},
 {id:2,title:'公庫の担保ローン',meta_json:{lesson_slug:'other'}}];
test('explicit title, normalized full title and URL identify the lesson rather than its topic',()=>{
 for(const q of [`講座内の「${title}」動画の内容を要約して`,`${title}を要約して`,
 'https://westudy.co.jp/lesson/agbusinesssupport_loan?x=1 の内容を要約して']){
  assert.deepEqual(resolveNamedLesson(q,rows).rows.map(r=>r.id),[121]);
 }
 assert.equal(resolveNamedLesson('不動産担保ローンの注意点は',rows).requested,false);
 assert.equal(resolveNamedLesson('公庫の講座を探して',rows).requested,false);
 assert.deepEqual(resolveNamedLesson('「未登録の講座タイトル」動画の内容を要約して',rows),{requested:true,rows:[]});
 assert.deepEqual(resolveNamedLesson('https://westudy.co.jp/lesson/unknown を要約して',rows),{requested:true,rows:[]});
 assert.equal(resolveNamedLesson('https://evil.test/lesson/agbusinesssupport_loan を要約して',rows).requested,false);
});
test('long transcripts include the ending and disclose excerpting; short ones keep all text',()=>{
 const short=[{content:'a'.repeat(1000)}]; assert.deepEqual(lessonExcerpts(short),{rows:short,partial:false});
 const long=Array.from({length:700},(_,i)=>({i,content:'a'.repeat(1000)}));
 const out=lessonExcerpts(long); assert.equal(out.partial,true);assert.equal(out.rows[0].i,0);
 assert.equal(out.rows.at(-1).i,699); assert.ok(out.rows.reduce((n,r)=>n+r.content.length,0)<=60000);
});
test('summary-like requests skip the shared cache lookup; ordinary questions do not',()=>{
 for(const q of ['「家賃査定の基本」を要約して','https://westudy.co.jp/lesson/x の内容','融資の講座をまとめて'])assert.equal(mayBeNamedLessonRequest(q),true);
 for(const q of ['question','外壁塗装の時期は？','原状回復の費用を教えて'])assert.equal(mayBeNamedLessonRequest(q),false);
});
