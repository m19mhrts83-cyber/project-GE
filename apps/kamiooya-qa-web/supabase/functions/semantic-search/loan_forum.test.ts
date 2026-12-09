// 12/9 第5回運営協議: コミュニティの「融資情報1・2」を検索・回答の根拠から外す。融資情報を探す質問には決まった文面だけを返す。
import assert from 'node:assert/strict';
import {handleSemanticSearch,buildAnswerPrompt} from './handler.ts';
import {isExcludedForumCategory,isLoanInfoRequest,applyLoanInfoMarker,LOAN_INFO_EXCLUDED_ANSWER,LOAN_INFO_LEAK_NOTICE,LOAN_INFO_MARKER,withoutExcludedForum} from '../../../lib/loanForum.ts';

const EXPECTED = 'コミュニティの「融資情報」は、神大家さん倶楽部の会員の皆さまだけで共有している大切な情報のため、AIナビの検索対象から外しています。最新の融資情報は、会員サイトのコミュニティで直接ご確認ください。\n'
  + '会の情報を会の外へ持ち出すことは禁止しています。持ち出された場合は、法的な対応も検討いたします。\n'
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
 for(const q of ['最近の融資情報で金利が低い銀行は？','融資情報を教えて','今どこの銀行が融資してくれる？','金利が低い金融機関はどこ？','最新の融資事例を一覧にして','最近、地銀で融資が通った例はある？'])assert.ok(isLoanInfoRequest(q),q);
 for(const q of ['講座動画で融資について話している所は？','融資の審査について解説している動画を探して','2026年11月のグルコンの融資情報を一覧にして','公庫の融資を受けるための準備は？','火災保険の見直し方','金利上昇のリスクへの備え方'])assert.ok(!isLoanInfoRequest(q),q);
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
