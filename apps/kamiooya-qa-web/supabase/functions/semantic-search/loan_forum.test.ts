// 12/9 第5回運営協議: コミュニティの「融資情報1・2」を検索・回答の根拠から外す。
// 12/13 目黒さん依頼: 融資の質問はすべて成果報告など会員の事例から答え、末尾に補足を1行（決まった文面はやめた）。
import assert from 'node:assert/strict';
import {handleSemanticSearch,buildAnswerPrompt} from './handler.ts';
import {LOAN_POLICY_STAGE,isExcludedForumCategory,isLoanInfoRequest,isLoanCaseRequest,isLoanQuestion,withLoanCaseFooter,LOAN_CASE_FOOTER,LOAN_CASE_NOT_FOUND,LOAN_INFO_PROMPT_RULE,withoutExcludedForum} from '../../../lib/loanForum.ts';

// 12/9〜12/11 の決まった文面だけにあった行（新しい補足にも「お答えしていません」は含まれるので、旧文面にしか無い行で見る。12/14）
const OLD_FIXED_LINES = ['検索タブのキーワード検索','持ち出すことは禁止','法的な対応','お探しできます','扱わない取り決め'];
const hasOldFixed = (answer: string) => OLD_FIXED_LINES.some((line) => answer.includes(line));

Deno.test('the footer and the not-found line are single constants with the agreed wording',()=>{
 assert.equal(LOAN_CASE_FOOTER,'コミュニティの「融資情報」は、神大家さん倶楽部の会員の皆さまだけで共有している大切な情報のため、AIナビのチャットではお答えしていません。会員サイトのコミュニティでご確認ください。');
 assert.equal(LOAN_CASE_NOT_FOUND,'該当する成果報告は見つかりませんでした。');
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

// 分類（最新の融資情報／事例）。12/13 からはどちらも事例から答え＋補足（答え方は同じ）。
Deno.test('latest-info and case questions are classified apart (both are answered from cases since 12/13)',()=>{
 const latest=['最近の融資情報で金利が低い銀行は？','最新の融資情報を一覧化して','滋賀銀行の最新の融資条件・金利は？','今どこの銀行が融資してくれる？','融資を受けたいのですが、どこの銀行がいい？'];
 for(const q of latest){assert.ok(isLoanInfoRequest(q),q);assert.ok(!isLoanCaseRequest(q),q);}
 const cases=['築10年前後の木造アパートへの滋賀銀行の融資事例を調べて','滋賀銀行で融資を受けた事例','地銀から融資を借りられた体験談はある？','信金の融資実績を教えて','公庫で融資を受けた人の成果報告'];
 for(const q of cases){assert.ok(!isLoanInfoRequest(q),q);assert.ok(isLoanCaseRequest(q),q);}
 for(const q of ['火災保険の見直し方','講座動画で融資を受けた事例を話している所は？','公庫の融資を受けるための準備は？'])assert.ok(!isLoanCaseRequest(q),q);
});

// 12/11 目黒さん依頼の分類: 成果報告・事例・実績を材料に指定した質問は「最新」「金利」が付いても事例。
Deno.test('questions that name 成果報告・事例・実績 as the source are classified as cases even with 最新・金利',()=>{
 const cases=['最新の成果報告から、オリックス銀行の金利情報を出して','成果報告から、オリックス銀行で購入した実績を出して',
  '成果報告から、地銀の融資条件を出して','最新の融資事例を一覧にして','最近、地銀で融資が通った例はある？','最新の成果報告で金利が低い銀行は？',
  '成果報告から最新の融資情報を出して'];
 for(const q of cases){assert.ok(!isLoanInfoRequest(q),q);assert.ok(isLoanCaseRequest(q),q);}
 const latestInfo=['最新の融資情報を教えて','融資情報1を一覧にして','融資情報の投稿を一覧にして','融資情報2の最新の投稿をまとめて',
  '最新のオリックス銀行の金利は？','滋賀銀行の最新の融資条件・金利は？','融資情報の投稿から事例を出して','最近の融資情報で実績のある銀行は？'];
 for(const q of latestInfo){assert.ok(isLoanInfoRequest(q),q);assert.ok(!isLoanCaseRequest(q),q);}
});

Deno.test('every loan question (latest info or case) is a loan question; lesson-video and unrelated questions are not',()=>{
 for(const q of ['最新の融資情報を教えて','最新のオリックス銀行の金利は？','融資情報1を一覧にして','最新の成果報告から、オリックス銀行の金利情報を出して','最近、地銀で融資が通った例はある？','成果報告から、オリックス銀行で購入した実績を出して'])assert.ok(isLoanQuestion(q),q);
 for(const q of ['講座動画で融資について話している所は？','2026年11月のグルコンの融資情報を一覧にして','火災保険の見直し方','補助金の使い方'])assert.ok(!isLoanQuestion(q),q);
});

Deno.test('the footer is one line and is not doubled; an empty or not-found answer becomes the not-found line',()=>{
 assert.equal(withLoanCaseFooter('回答'),'回答\n\n'+LOAN_CASE_FOOTER);
 assert.equal(withLoanCaseFooter(withLoanCaseFooter('回答')),'回答\n\n'+LOAN_CASE_FOOTER);
 assert.equal(withLoanCaseFooter(''),LOAN_CASE_NOT_FOUND+'\n\n'+LOAN_CASE_FOOTER);
 assert.equal(withLoanCaseFooter('確証なし',true),LOAN_CASE_NOT_FOUND+'\n\n'+LOAN_CASE_FOOTER);
 assert.equal(withLoanCaseFooter(LOAN_CASE_NOT_FOUND),LOAN_CASE_NOT_FOUND+'\n\n'+LOAN_CASE_FOOTER);
});

Deno.test('the loan rule asks for cases and the not-found line, and is only in the prompt for loan questions',()=>{
 assert.ok(LOAN_INFO_PROMPT_RULE.includes('成果報告')&&LOAN_INFO_PROMPT_RULE.includes(LOAN_CASE_NOT_FOUND));
 assert.ok(buildAnswerPrompt('q','ctx','' as any,'',true).includes(LOAN_INFO_PROMPT_RULE));
 assert.ok(!buildAnswerPrompt('q','ctx').includes(LOAN_INFO_PROMPT_RULE));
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

Deno.test('a loan question with no hits says no 成果報告 was found, with the footer',async()=>{
 const events:any[]=[];
 const restore=withFixture((url,body)=>{
  if(url.pathname.endsWith(':embedContent'))return Response.json({embedding:{values:Array.from({length:768},(_,i)=>(i+1)/1000)}});
  if(url.pathname.endsWith(':generateContent'))throw new Error('AI should not be called without context');
  if(url.pathname.endsWith('/match_comments_semantic')||url.pathname.endsWith('/match_chunks_semantic')||url.pathname.endsWith('/match_openchat_semantic')||url.pathname.endsWith('/search_openchat_keyword'))return Response.json([]);
  if(url.pathname.endsWith('/comments')||url.pathname.endsWith('/knowledge_sources'))return Response.json([]);
  if(url.pathname.endsWith('/app_qa_search_events')){events.push(body);return Response.json([],{status:201});}
  if(url.pathname.endsWith('/qa_feature_flags'))return Response.json([]);
  throw new Error('unexpected '+url.pathname);
 });
 try{
  const r=await call({query:'最近の融資情報で金利が低い銀行は？',loan_policy:true});assert.equal(r.status,200);const out=await r.json();
  assert.equal(out.answer,LOAN_CASE_NOT_FOUND+'\n\n'+LOAN_CASE_FOOTER);
  assert.equal(events.at(-1).meta.loan_case_footer,true);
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

Deno.test('when the model finds no matching 成果報告, the answer is the not-found line with the footer',async()=>{
 const prompts:string[]=[],events:any[]=[];
 const restore=caseFixture(prompts,events,LOAN_CASE_NOT_FOUND);
 try{
  const out=await (await call({query:'最新の融資情報を教えて',comment_limit:100,loan_policy:true})).json();
  assert.equal(out.answer,LOAN_CASE_NOT_FOUND+'\n\n'+LOAN_CASE_FOOTER);
  assert.ok(!prompts[0].includes('LOAN-ONE'));
 }finally{restore();}
});

// 12/15 から全員（LOAN_POLICY_STAGE='all'）: loan_policy を付けない呼び出しでも融資情報1・2を外し、補足を付ける
Deno.test('calls without loan_policy still follow the all-members policy',async()=>{
 const prompts:string[]=[];let matchCount=0,categoryReads=0;
 const restore=withFixture((url,body)=>{
  if(url.pathname.endsWith(':embedContent'))return Response.json({embedding:{values:Array.from({length:768},(_,i)=>(i+1)/1000)}});
  if(url.pathname.endsWith(':generateContent')){prompts.push(body.contents[0].parts[0].text);return Response.json({candidates:[{content:{parts:[{text:'ふつうの回答（コミュニティ1）'}]}}],usageMetadata:{promptTokenCount:1,candidatesTokenCount:1}});}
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
  assert.equal(LOAN_POLICY_STAGE,'all');
  assert.ok(!out.answer.startsWith('ふつうの回答'));assert.ok(out.answer.endsWith('\n\n'+LOAN_CASE_FOOTER));
  assert.ok(prompts.every(p=>!p.includes('LOAN-ONE-本文')));assert.ok(categoryReads>0);
  assert.deepEqual(out.relatedComments.map((c:any)=>c.comment_id),[]);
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
 const restore=caseFixture(prompts,events,'事例の回答（コミュニティ1）');
 try{
  const out=await (await call({query:'築10年前後の木造アパートへの滋賀銀行の融資事例を調べて',comment_limit:100,loan_policy:true})).json();
  assert.equal(prompts.length,1);assert.ok(prompts[0].includes(LOAN_INFO_PROMPT_RULE)); // 事例から答える規則
  assert.ok(prompts[0].includes('REPORT-本文'));assert.ok(!prompts[0].includes('LOAN-ONE')); // 融資情報1・2は外したまま
  assert.ok(!hasOldFixed(out.answer));
  assert.ok(out.answer.startsWith('事例の回答'));assert.ok(out.answer.endsWith('\n\n'+LOAN_CASE_FOOTER));
  assert.deepEqual(out.relatedComments.map((c:any)=>c.comment_id),['report']);
  assert.equal(events.at(-1).meta.loan_case_footer,true);
 }finally{restore();}
});

Deno.test('a loan case question without loan_policy gets the footer too (12/15 all members)',async()=>{
 const prompts:string[]=[],events:any[]=[];
 const restore=caseFixture(prompts,events,'事例の回答（コミュニティ1）');
 try{
  const out=await (await call({query:'築10年前後の木造アパートへの滋賀銀行の融資事例を調べて',comment_limit:100})).json();
  assert.ok(out.answer.startsWith('事例の回答'));assert.ok(out.answer.endsWith('\n\n'+LOAN_CASE_FOOTER));assert.ok(!prompts[0].includes('LOAN-ONE-本文'));
  assert.deepEqual(out.relatedComments.map((c:any)=>c.comment_id),['report']);
  assert.equal(events.at(-1).meta.loan_case_footer,true);
 }finally{restore();}
});

// 12/13 目黒さん依頼: 成果報告を指定しない質問も含め、5問とも成果報告から答え＋補足、融資情報1・2は根拠0件
Deno.test('the five 12/13 questions are all answered from 成果報告 with the footer, without 融資情報1・2',async()=>{
 for(const query of ['最新の融資情報を教えて','最新のオリックス銀行の金利は？','融資情報1を一覧にして','最新の成果報告から、オリックス銀行の金利情報を出して','最近、地銀で融資が通った例はある？']){
  const prompts:string[]=[],events:any[]=[];
  const restore=caseFixture(prompts,events,'事例の回答（コミュニティ1）');
  try{
   const out=await (await call({query,comment_limit:100,loan_policy:true})).json();
   assert.equal(prompts.length,1,query);assert.ok(prompts[0].includes(LOAN_INFO_PROMPT_RULE),query);
   assert.ok(prompts[0].includes('REPORT-本文'),query);assert.ok(!prompts[0].includes('LOAN-ONE'),query);
   assert.ok(!hasOldFixed(out.answer),query);assert.ok(out.answer.startsWith('事例の回答'),query);
   assert.equal(out.answer.split(LOAN_CASE_FOOTER).length,2,query);assert.ok(out.answer.endsWith('\n\n'+LOAN_CASE_FOOTER),query);
   assert.deepEqual(out.relatedComments.map((c:any)=>c.comment_id),['report'],query);
   assert.deepEqual(JSON.parse(out.usedSources).comment_ids.filter((id:string)=>id==='loan1'),[],query);
   assert.equal(events.at(-1).meta.loan_case_footer,true,query);
  }finally{restore();}
 }
});

// 管理者でも融資と関係ない質問には補足を付けない
Deno.test('admins get no footer on a question unrelated to loans',async()=>{
 const prompts:string[]=[],events:any[]=[];
 const restore=caseFixture(prompts,events,'ふつうの回答（コミュニティ1）');
 try{
  const out=await (await call({query:'火災保険の見直し方',comment_limit:100,loan_policy:true})).json();
  assert.equal(out.answer,'ふつうの回答（コミュニティ1）');assert.ok(!prompts[0].includes(LOAN_INFO_PROMPT_RULE));assert.ok(!prompts[0].includes('LOAN-ONE'));
 }finally{restore();}
});
