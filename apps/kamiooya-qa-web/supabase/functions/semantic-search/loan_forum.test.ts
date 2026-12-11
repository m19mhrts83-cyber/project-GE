// 12/9 第5回運営協議: コミュニティの「融資情報1・2」を検索・回答の根拠から外す。融資情報を探す質問には決まった文面だけを返す。
import assert from 'node:assert/strict';
import {handleSemanticSearch,buildAnswerPrompt} from './handler.ts';
import {isExcludedForumCategory,isLoanInfoRequest,isLoanCaseRequest,withLoanCaseFooter,LOAN_CASE_FOOTER,applyLoanInfoMarker,LOAN_INFO_EXCLUDED_ANSWER,LOAN_INFO_LEAK_NOTICE,LOAN_INFO_MARKER,withoutExcludedForum} from '../../../lib/loanForum.ts';

const EXPECTED = 'コミュニティの「融資情報」は、神大家さん倶楽部の会員の皆さまだけで共有している大切な情報のため、AIナビのチャットではお答えしていません。投稿は検索タブのキーワード検索や、会員サイトのコミュニティでご確認ください。\n'
  + '神大家の情報を神大家の外へ持ち出すことは禁止しています。持ち出された場合は、法的な対応も検討いたします。\n'
  + '講座動画の中で融資について話している箇所なら、お探しできます。';

Deno.test('the fixed answer is exactly the agreed text, and its 2nd paragraph comes from one constant',()=>{
 assert.equal(LOAN_INFO_EXCLUDED_ANSWER,EXPECTED);
 assert.equal(LOAN_INFO_EXCLUDED_ANSWER.split('\n')[1],LOAN_INFO_LEAK_NOTICE);
});

Deno.test('only 融資情報1 and 融資情報2 are excluded; 資金調達 and others stay',()=>{
 for(const c of ['融資情報1','融資情報2(不動産会社提携ローン)','融資情報２（不動産会社提携ローン）',' 融資情報1 '])assert.ok(isExcludedForumCategory(c),c);
 for(const c of ['資金調達（補助金・助成金・特殊な融資）','公庫融資を見込む創業セミナー、士業紹介','DIY部','',null,undefined])assert.ok(!isExcludedForumCategory(c),String(c));
 assert.deepEqual(withoutExcludedForum([{forum_category:'融資情報1'},{forum_category:'保険'}]),[{forum_category:'保険'}]);
});

Deno.test('loan info searches are recognised; questions about loans in lesson videos are not',()=>{
 for(const q of ['最近の融資情報で金利が低い銀行は？','融資情報を教えて','今どこの銀行が融資してくれる？','金利が低い金融機関はどこ？'])assert.ok(isLoanInfoRequest(q),q);
 for(const q of ['講座動画で融資について話している所は？','融資の審査について解説している動画を探して','2026年11月のグルコンの融資情報を一覧にして','公庫の融資を受けるための準備は？','火災保険の見直し方','金利上昇のリスクへの備え方'])assert.ok(!isLoanInfoRequest(q),q);
});

// 12/10 松野さん決定「中（今村さん案）」: 決まった答えは"最新の融資情報そのもの"だけ。事例・体験は通常の検索で答え、末尾に1行。
Deno.test('only requests for the latest loan info get the fixed answer; case/experience questions are answered normally',()=>{
 const latest=['最近の融資情報で金利が低い銀行は？','最新の融資情報を一覧化して','滋賀銀行の最新の融資条件・金利は？','今どこの銀行が融資してくれる？','融資を受けたいのですが、どこの銀行がいい？'];
 for(const q of latest){assert.ok(isLoanInfoRequest(q),q);assert.ok(!isLoanCaseRequest(q),q);}
 const cases=['築10年前後の木造アパートへの滋賀銀行の融資事例を調べて','滋賀銀行で融資を受けた事例','地銀から融資を借りられた体験談はある？','信金の融資実績を教えて','公庫で融資を受けた人の成果報告'];
 for(const q of cases){assert.ok(!isLoanInfoRequest(q),q);assert.ok(isLoanCaseRequest(q),q);}
 for(const q of ['火災保険の見直し方','講座動画で融資を受けた事例を話している所は？','公庫の融資を受けるための準備は？'])assert.ok(!isLoanCaseRequest(q),q);
});

// 12/11 目黒さん依頼: 成果報告・事例・実績を材料に指定した質問は、「最新」「金利」が付いても成果報告から答える側。
Deno.test('questions that name 成果報告・事例・実績 as the source go to the case side even with 最新・金利',()=>{
 const cases=['最新の成果報告から、オリックス銀行の金利情報を出して','成果報告から、オリックス銀行で購入した実績を出して',
  '成果報告から、地銀の融資条件を出して','最新の融資事例を一覧にして','最近、地銀で融資が通った例はある？','最新の成果報告で金利が低い銀行は？',
  '成果報告から最新の融資情報を出して'];
 for(const q of cases){assert.ok(!isLoanInfoRequest(q),q);assert.ok(isLoanCaseRequest(q),q);}
 const fixed=['最新の融資情報を教えて','融資情報1を一覧にして','融資情報の投稿を一覧にして','融資情報2の最新の投稿をまとめて',
  '最新のオリックス銀行の金利は？','滋賀銀行の最新の融資条件・金利は？','融資情報の投稿から事例を出して','最近の融資情報で実績のある銀行は？'];
 for(const q of fixed){assert.ok(isLoanInfoRequest(q),q);assert.ok(!isLoanCaseRequest(q),q);}
 assert.ok(buildAnswerPrompt('q','ctx','' as any,'',true).includes('成果報告を材料に指定している時'));
});

Deno.test('the case footer is one line from one constant and is not doubled',()=>{
 assert.equal(LOAN_CASE_FOOTER,'最新の融資情報はコミュニティで直接ご確認ください');
 assert.equal(withLoanCaseFooter('回答'),'回答\n\n'+LOAN_CASE_FOOTER);
 assert.equal(withLoanCaseFooter(withLoanCaseFooter('回答')),'回答\n\n'+LOAN_CASE_FOOTER);
 assert.equal(withLoanCaseFooter(''),'');
});

Deno.test('a marker from the model is replaced by the fixed answer',()=>{
 assert.deepEqual(applyLoanInfoMarker(LOAN_INFO_MARKER),{answer:EXPECTED,excluded:true});
 assert.deepEqual(applyLoanInfoMarker('ふつうの回答'),{answer:'ふつうの回答',excluded:false});
 assert.ok(buildAnswerPrompt('q','ctx','' as any,'',true).includes(LOAN_INFO_MARKER));
 assert.ok(!buildAnswerPrompt('q','ctx').includes(LOAN_INFO_MARKER)); // 会員（loan_policy なし）は今までどおり
});

function withFixture(handler:(url:URL,body:any)=>Response|Promise<Response>){
 const keys=['GEMINI_API_KEY','SUPABASE_URL','SUPABASE_SERVICE_ROLE_KEY','QA_OPS_SERVER_SECRET','SEMANTIC_SEARCH_DISABLED'];
 const saved=keys.map(k=>Deno.env.get(k)),originalFetch=globalThis.fetch;
 ['fixture-provider','https://fixture.supabase.co','fixture-service','fixture-ops-secret-0123456789abcdef','0'].forEach((v,i)=>Deno.env.set(keys[i],v));
 globalThis.fetch=async(input,init)=>{
  const url=new URL(input instanceof Request?input.url:String(input));
  const body=typeof (init as any)?.body==='string'?JSON.parse((init as any).body):{};
  return handler(url,body);
 };
 return ()=>{globalThis.fetch=originalFetch;keys.forEach((k,i)=>saved[i]===undefined?Deno.env.delete(k):Deno.env.set(k,saved[i]!));};
}
const call=(body:unknown)=>handleSemanticSearch(new Request('https://fixture.supabase.co/functions/v1/semantic-search',{method:'POST',headers:{'x-qa-ops-secret':'fixture-ops-secret-0123456789abcdef'},body:JSON.stringify(body)}));

Deno.test('a loan info question gets the fixed answer without AI or retrieval',async()=>{
 const events:any[]=[];
 const restore=withFixture((url,body)=>{
  if(url.pathname.endsWith('/app_qa_search_events')){events.push(body);return Response.json([],{status:201});}
  if(url.pathname.endsWith('/qa_feature_flags'))return Response.json([]);
  throw new Error('unexpected '+url.pathname);
 });
 try{
  const r=await call({query:'最近の融資情報で金利が低い銀行は？',loan_policy:true});assert.equal(r.status,200);const out=await r.json();
  assert.equal(out.answer,EXPECTED);assert.deepEqual(out.relatedComments,[]);assert.deepEqual(out.relatedChunks,[]);
  assert.equal(events[0].meta.loan_info_excluded,'rule');
 }finally{restore();}
});

Deno.test('semantic hits from 融資情報1・2 never reach the prompt or the reference list',async()=>{
 const prompts:string[]=[];let matchCount=0;
 const restore=withFixture((url,body)=>{
  if(url.pathname.endsWith(':embedContent'))return Response.json({embedding:{values:Array.from({length:768},(_,i)=>(i+1)/1000)}});
  if(url.pathname.endsWith(':generateContent')){prompts.push(body.contents[0].parts[0].text);return Response.json({candidates:[{content:{parts:[{text:'回答（コミュニティ1）'}]}}],usageMetadata:{promptTokenCount:1,candidatesTokenCount:1}});}
  if(url.pathname.endsWith('/match_comments_semantic')){matchCount=body.match_count;return Response.json([
   {comment_id:'loan1',posted_at:'2026-11-01',author_name:'x',content:'LOAN-ONE-本文',similarity:0.95},
   {comment_id:'loan2',posted_at:'2026-11-01',author_name:'x',content:'LOAN-TWO-本文',similarity:0.94},
   {comment_id:'fund',posted_at:'2026-11-01',author_name:'x',content:'FUNDING-本文',similarity:0.9}]);}
  if(url.pathname.endsWith('/comments'))return Response.json([{comment_id:'loan1',forum_category:'融資情報1'},{comment_id:'loan2',forum_category:'融資情報2(不動産会社提携ローン)'},{comment_id:'fund',forum_category:'資金調達（補助金・助成金・特殊な融資）'}]);
  if(url.pathname.endsWith('/match_chunks_semantic')||url.pathname.endsWith('/match_openchat_semantic')||url.pathname.endsWith('/search_openchat_keyword'))return Response.json([]);
  if(url.pathname.endsWith('/knowledge_sources'))return Response.json([]);
  if(url.pathname.endsWith('/app_qa_search_events'))return Response.json([],{status:201});
  if(url.pathname.endsWith('/qa_feature_flags'))return Response.json([]);
  throw new Error('unexpected '+url.pathname);
 });
 try{
  const r=await call({query:'補助金の使い方',comment_limit:100,loan_policy:true});assert.equal(r.status,200);const out=await r.json();
  assert.equal(matchCount,200);
  assert.ok(prompts[0].includes('FUNDING-本文'));assert.ok(!prompts[0].includes('LOAN-ONE')&&!prompts[0].includes('LOAN-TWO'));
  assert.deepEqual(out.relatedComments.map((c:any)=>c.comment_id),['fund']);
 }finally{restore();}
});

Deno.test('when the model marks a loan info search, the fixed answer replaces it and references are hidden',async()=>{
 const restore=withFixture((url)=>{
  if(url.pathname.endsWith(':embedContent'))return Response.json({embedding:{values:Array.from({length:768},(_,i)=>(i+1)/1000)}});
  if(url.pathname.endsWith(':generateContent'))return Response.json({candidates:[{content:{parts:[{text:LOAN_INFO_MARKER}]}}],usageMetadata:{promptTokenCount:1,candidatesTokenCount:1}});
  if(url.pathname.endsWith('/match_comments_semantic'))return Response.json([{comment_id:'c',posted_at:'2026-11-01',author_name:'x',content:'本文',similarity:0.9}]);
  if(url.pathname.endsWith('/comments'))return Response.json([{comment_id:'c',forum_category:'DIY部'}]);
  if(url.pathname.endsWith('/match_chunks_semantic')||url.pathname.endsWith('/match_openchat_semantic')||url.pathname.endsWith('/search_openchat_keyword'))return Response.json([]);
  if(url.pathname.endsWith('/knowledge_sources'))return Response.json([]);
  if(url.pathname.endsWith('/app_qa_search_events'))return Response.json([],{status:201});
  if(url.pathname.endsWith('/qa_feature_flags'))return Response.json([]);
  throw new Error('unexpected '+url.pathname);
 });
 try{
  const out=await (await call({query:'ローンの話を聞きたい',loan_policy:true})).json();
  assert.equal(out.answer,EXPECTED);assert.deepEqual(out.relatedComments,[]);assert.deepEqual(JSON.parse(out.usedSources).comment_ids,[]);
 }finally{restore();}
});

// 12/9 松野さん「まだ全体適用は待って」: loan_policy の無い会員は PR #980 前と同じ（外さない・決まった答えにしない・印も見ない）
Deno.test('members without loan_policy keep the previous behaviour',async()=>{
 const prompts:string[]=[];let matchCount=0,categoryReads=0;
 const restore=withFixture((url,body)=>{
  if(url.pathname.endsWith(':embedContent'))return Response.json({embedding:{values:Array.from({length:768},(_,i)=>(i+1)/1000)}});
  if(url.pathname.endsWith(':generateContent')){prompts.push(body.contents[0].parts[0].text);return Response.json({candidates:[{content:{parts:[{text:'ふつうの回答（コミュニティ1） '+LOAN_INFO_MARKER}]}}],usageMetadata:{promptTokenCount:1,candidatesTokenCount:1}});}
  if(url.pathname.endsWith('/match_comments_semantic')){matchCount=body.match_count;return Response.json([{comment_id:'loan1',posted_at:'2026-11-01',author_name:'x',content:'LOAN-ONE-本文',similarity:0.95}]);}
  if(url.pathname.endsWith('/comments')){categoryReads++;return Response.json([{comment_id:'loan1',forum_category:'融資情報1'}]);}
  if(url.pathname.endsWith('/match_chunks_semantic')||url.pathname.endsWith('/match_openchat_semantic')||url.pathname.endsWith('/search_openchat_keyword'))return Response.json([]);
  if(url.pathname.endsWith('/knowledge_sources'))return Response.json([]);
  if(url.pathname.endsWith('/app_qa_search_events'))return Response.json([],{status:201});
  if(url.pathname.endsWith('/qa_feature_flags'))return Response.json([]);
  throw new Error('unexpected '+url.pathname);
 });
 try{
  const out=await (await call({query:'最近の融資情報で金利が低い銀行は？',comment_limit:100})).json();
  assert.notEqual(out.answer,EXPECTED);assert.equal(prompts.length,1);
  assert.ok(prompts[0].includes('LOAN-ONE-本文'));assert.ok(!prompts[0].includes(LOAN_INFO_MARKER));
  assert.equal(matchCount,100);assert.equal(categoryReads,0);
  assert.deepEqual(out.relatedComments.map((c:any)=>c.comment_id),['loan1']);
 }finally{restore();}
});

const caseFixture=(prompts:string[],events:any[],modelText:string)=>withFixture((url,body)=>{
 if(url.pathname.endsWith(':embedContent'))return Response.json({embedding:{values:Array.from({length:768},(_,i)=>(i+1)/1000)}});
 if(url.pathname.endsWith(':generateContent')){prompts.push(body.contents[0].parts[0].text);return Response.json({candidates:[{content:{parts:[{text:modelText}]}}],usageMetadata:{promptTokenCount:1,candidatesTokenCount:1}});}
 if(url.pathname.endsWith('/match_comments_semantic'))return Response.json([
  {comment_id:'loan1',posted_at:'2026-11-01',author_name:'x',content:'LOAN-ONE-本文',similarity:0.95},
  {comment_id:'report',posted_at:'2026-11-01',author_name:'x',content:'REPORT-本文',similarity:0.9}]);
 if(url.pathname.endsWith('/comments'))return Response.json([{comment_id:'loan1',forum_category:'融資情報1'},{comment_id:'report',forum_category:'成果報告'}]);
 if(url.pathname.endsWith('/match_chunks_semantic')||url.pathname.endsWith('/match_openchat_semantic')||url.pathname.endsWith('/search_openchat_keyword'))return Response.json([]);
 if(url.pathname.endsWith('/knowledge_sources'))return Response.json([]);
 if(url.pathname.endsWith('/app_qa_search_events')){events.push(body);return Response.json([],{status:201});}
 if(url.pathname.endsWith('/qa_feature_flags'))return Response.json([]);
 throw new Error('unexpected '+url.pathname);
});

Deno.test('a loan case question (12/9 example) is answered from normal sources with the one-line footer',async()=>{
 const prompts:string[]=[],events:any[]=[];
 const restore=caseFixture(prompts,events,'事例の回答（コミュニティ1） '+LOAN_INFO_MARKER);
 try{
  const out=await (await call({query:'築10年前後の木造アパートへの滋賀銀行の融資事例を調べて',comment_limit:100,loan_policy:true})).json();
  assert.equal(prompts.length,1);assert.ok(!prompts[0].includes(LOAN_INFO_MARKER)); // 印の規則を入れない
  assert.ok(prompts[0].includes('REPORT-本文'));assert.ok(!prompts[0].includes('LOAN-ONE')); // 融資情報1・2は外したまま
  assert.notEqual(out.answer,EXPECTED);assert.ok(!out.answer.includes(LOAN_INFO_MARKER));
  assert.ok(out.answer.startsWith('事例の回答'));assert.ok(out.answer.endsWith('\n\n'+LOAN_CASE_FOOTER));
  assert.deepEqual(out.relatedComments.map((c:any)=>c.comment_id),['report']);
  assert.equal(events.at(-1).meta.loan_case_footer,true);
 }finally{restore();}
});

Deno.test('members without loan_policy get no footer on a loan case question',async()=>{
 const prompts:string[]=[],events:any[]=[];
 const restore=caseFixture(prompts,events,'事例の回答（コミュニティ1）');
 try{
  const out=await (await call({query:'築10年前後の木造アパートへの滋賀銀行の融資事例を調べて',comment_limit:100})).json();
  assert.equal(out.answer,'事例の回答（コミュニティ1）');assert.ok(prompts[0].includes('LOAN-ONE-本文'));
  assert.equal(events.at(-1).meta.loan_case_footer,undefined);
 }finally{restore();}
});

// 12/11 目黒さん依頼: 2つの質問が同じ側（成果報告から答える・融資情報1・2は根拠0件）になる
Deno.test('the two 12/11 questions are both answered from 成果報告 without 融資情報1・2',async()=>{
 for(const query of ['最新の成果報告から、オリックス銀行の金利情報を出して','成果報告から、オリックス銀行で購入した実績を出して']){
  const prompts:string[]=[],events:any[]=[];
  const restore=caseFixture(prompts,events,'事例の回答（コミュニティ1）');
  try{
   const out=await (await call({query,comment_limit:100,loan_policy:true})).json();
   assert.equal(prompts.length,1,query);assert.ok(!prompts[0].includes(LOAN_INFO_MARKER),query);
   assert.ok(prompts[0].includes('REPORT-本文'),query);assert.ok(!prompts[0].includes('LOAN-ONE'),query);
   assert.notEqual(out.answer,EXPECTED);assert.ok(out.answer.startsWith('事例の回答'),query);assert.ok(out.answer.endsWith('\n\n'+LOAN_CASE_FOOTER),query);
   assert.deepEqual(out.relatedComments.map((c:any)=>c.comment_id),['report'],query);
  }finally{restore();}
 }
});
