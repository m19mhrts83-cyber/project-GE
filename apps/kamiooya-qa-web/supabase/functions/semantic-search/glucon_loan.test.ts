import assert from 'node:assert/strict';
import {handleSemanticSearch} from './handler.ts';
import {gluconLoanRequest,gluconVideos,pickGluconMonth,loanSection,formatHms,pickLoanPosts,stripMemberNames,gluconLoanAnswer,postPeriod,periodLabel} from '../../../lib/gluconLoan.ts';

Deno.test('only "list the glucon loan info" questions are read as a table request, with the month',()=>{
 assert.deepEqual(gluconLoanRequest('2026年11月のグルコンの融資情報を一覧にして'),{year:2026,month:11,relative:null});
 assert.deepEqual(gluconLoanRequest('11月のグルコンで出た融資の情報を表にまとめて'),{year:null,month:11,relative:null});
 assert.deepEqual(gluconLoanRequest('先月のグルコンの融資情報まとめ'),{year:null,month:null,relative:'previous'});
 assert.deepEqual(gluconLoanRequest('グルコンの融資情報一覧'),{year:null,month:null,relative:'latest'});
 assert.equal(gluconLoanRequest('オリックスの融資の金利は？'),null);
 assert.equal(gluconLoanRequest('グルコンの動画を探して'),null);
});

const sources=[
 {id:373,title:'2026年10月25日グルコン【今月の融資情報とりまとめ等】（動画1241072004）',meta_json:{lesson_slug:'lesson-20261025_groupconsulting',lesson_url:'https://westudy.co.jp/lesson/lesson-20261025_groupconsulting'}},
 {id:372,title:'2026年10月25日グルコン【今月の融資情報とりまとめ等】（動画1241072003）',meta_json:{lesson_slug:'lesson-20261025_groupconsulting'}},
 {id:381,title:'2026年11月29日グルコン【今月の融資情報とりまとめ等】（動画1251158325）',meta_json:JSON.stringify({lesson_slug:'lesson-20261129_groupconsulting',lesson_url:'https://westudy.co.jp/lesson/lesson-20261129_groupconsulting'})},
 {id:183,title:'グルコンを初めて受ける方へ',meta_json:{lesson_slug:'firstgroupcon'}},
];

Deno.test('the month picks every video of that glucon day and the previous glucon date',()=>{
 const v=gluconVideos(sources);
 assert.deepEqual(v.map(x=>x.id),[372,373,381]);
 const nov=pickGluconMonth(v,{year:2026,month:11,relative:null},'2026-12-09');
 assert.deepEqual(nov.videos.map(x=>x.id),[381]);assert.equal(nov.previousDate,'2026-10-25');
 assert.deepEqual(pickGluconMonth(v,{year:null,month:10,relative:null},'2026-12-09').videos.map(x=>x.id),[372,373]);
 assert.deepEqual(pickGluconMonth(v,{year:null,month:null,relative:'latest'},'2026-12-09').videos.map(x=>x.id),[381]);
 assert.deepEqual(pickGluconMonth(v,{year:null,month:null,relative:'previous'},'2026-12-09').videos.map(x=>x.id),[381]);
 assert.deepEqual(pickGluconMonth(v,{year:2026,month:12,relative:null},'2026-12-09').videos,[]);
 assert.equal(periodLabel(postPeriod('2026-11-29','2026-10-25')),'2026-10-26〜2026-11-28');
});

const chunk=(i:number,content:string)=>({chunk_key:'k'+i,source_id:381,start_sec:i*87,end_sec:i*87+87,content});

Deno.test('the loan part starts where 融資情報 is followed by many bank names, not at the agenda',()=>{
 const rows=[
  chunk(0,'今日は神ホテルの説明と、今月の融資情報とりまとめをやります'),
  ...Array.from({length:10},(_,i)=>chunk(i+1,'表彰の話')),
  chunk(11,'融資情報の方をピックアップしてやっていきたいと思います。公庫渋谷支店で出ていました。オリックスですね'),
  chunk(12,'オリックス、静銀、auじぶん銀行'),chunk(13,'LSレンドエフと出光クレジット、セゾン'),chunk(14,'滋賀銀行、関西みらい'),
  ...Array.from({length:12},(_,i)=>chunk(i+15,'質問コーナーです')),
 ];
 const s=loanSection(rows);
 assert.equal(s.chunks[0].chunk_key,'k11');
 assert.ok(s.chunks.length>=4&&s.chunks.length<=12);
 assert.equal(formatHms(17909),'4:58:29');assert.equal(formatHms(725),'12:05');
 assert.deepEqual(loanSection([chunk(0,'融資情報はありません')]).chunks,[]);
});

Deno.test('posts about the banks in the talk, with numbers, are chosen first; names are removed from the table',()=>{
 const posts=[
  {comment_id:'a',posted_at:'2026-11-01',content:'雑談です'},
  {comment_id:'b',posted_at:'2026-11-07',content:'オリックス銀行東京支店で9,880万円、2.7%、35年。兵庫区の新築木造9戸'},
  {comment_id:'c',posted_at:'2026-11-03',content:'スルガの話'},
  {comment_id:'d',posted_at:'2026-11-02',content:'静岡銀行 金利4.55%に上昇'},
 ];
 assert.deepEqual(pickLoanPosts(posts,['オリックス','静岡銀行']).map(p=>p.comment_id),['d','b']);
 const table='| 区分 | 金融機関 | 補足 |\n|---|---|---|\n| オリックス | オリックス銀行 | 1234山田さんの事例。静銀さんとも比較。大家さん向け |';
 const out=stripMemberNames(table);
 assert.ok(!out.includes('山田')&&!out.includes('1234'));
 assert.ok(out.includes('静銀')&&out.includes('大家さん'));
 assert.equal(stripMemberNames('本文の山田さん'),'本文の山田さん');
 const answer=gluconLoanAnswer('2026年11月',table,gluconVideos(sources).filter(v=>v.id===381),'2026-10-26〜2026-11-28',3);
 assert.ok(answer.startsWith('## 2026年11月 グルコン融資情報一覧'));
 assert.ok(answer.includes('金融機関や他社との交渉材料として使用することは絶対に禁止です。'));
 assert.ok(answer.includes('https://westudy.co.jp/lesson/lesson-20261129_groupconsulting'));
});

Deno.test('a glucon loan question with the switch builds the table from the loan part only (no forum posts since 12/9), without embeddings',async()=>{
 const keys=['GEMINI_API_KEY','SUPABASE_URL','SUPABASE_SERVICE_ROLE_KEY','QA_OPS_SERVER_SECRET','SEMANTIC_SEARCH_DISABLED'];
 const saved=keys.map(k=>Deno.env.get(k)),originalFetch=globalThis.fetch;
 ['fixture-provider','https://fixture.supabase.co','fixture-service','fixture-ops-secret-0123456789abcdef','0'].forEach((v,i)=>Deno.env.set(keys[i],v));
 const prompts:string[]=[],configs:any[]=[],events:any[]=[];let commentQuery:URLSearchParams|null=null;
 globalThis.fetch=async(input,init)=>{
  const url=new URL(input instanceof Request?input.url:String(input));
  const body=typeof (init as any)?.body==='string'?JSON.parse((init as any).body):{};
  if(url.pathname.endsWith(':generateContent')){prompts.push(body.contents[0].parts[0].text);configs.push(body.generationConfig);return Response.json({candidates:[{content:{parts:[{text:'| 区分 | 金融機関 | 融資額 | 金利 | 融資期間 | 融資分類 | 補足 | グルコン動画の時刻 |\n|---|---|---|---|---|---|---|---|\n| オリックス | オリックス銀行 東京支店 | 9,880万円 | 2.7% | 35年 | 物件本体 | 9876田中さん 兵庫県兵庫区の新築木造9戸 | 4:58:29 |'}]}}],usageMetadata:{promptTokenCount:30000,candidatesTokenCount:2000}});}
  if(url.pathname.endsWith('/knowledge_sources')){assert.equal(url.searchParams.get('meta_json->>course'),'eq.神大家4.グルコン');return Response.json(sources);}
  if(url.pathname.endsWith('/knowledge_chunks')){
   assert.equal(url.searchParams.get('source_id'),'eq.381');
   return Response.json([chunk(0,'冒頭の挨拶'),{...chunk(1,'融資情報の方をピックアップ。高校渋谷支店。オリックス'),start_sec:17909},{...chunk(2,'オリックス 静岡銀行 auじぶん'),start_sec:17991},{...chunk(3,'LSレンドエフ 出光 セゾン 滋賀銀行'),start_sec:18076}]);
  }
  if(url.pathname.endsWith('/comments')){commentQuery=url.searchParams;return Response.json([
   {comment_id:'p1',posted_at:'2026-11-07T06:04:00Z',content:'オリックス銀行東京支店 9,880万円 2.7% 35年',is_deleted:false},
   {comment_id:'p2',posted_at:'2026-11-08T06:04:00Z',content:'オリックスの削除済み投稿 1億円',is_deleted:true},
  ]);}
  if(url.pathname.endsWith('/app_qa_search_events')){events.push(body);return Response.json([],{status:201});}
  if(url.pathname.endsWith('/qa_feature_flags'))return Response.json([]);
  throw new Error('unexpected '+url.pathname);
 };
 try{
  const r=await handleSemanticSearch(new Request('https://fixture.supabase.co/functions/v1/semantic-search',{method:'POST',headers:{'x-qa-ops-secret':'fixture-ops-secret-0123456789abcdef'},body:JSON.stringify({query:'2026年11月のグルコンの融資情報を一覧にして',glucon_loan_table:true})}));
  assert.equal(r.status,200);const out=await r.json();
  assert.equal(prompts.length,1);assert.deepEqual(configs[0].thinkingConfig,{thinkingLevel:'low'});assert.equal(configs[0].maxOutputTokens,32768);
  assert.ok(prompts[0].includes('[字幕 4:58:29] 融資情報の方をピックアップ。公庫渋谷支店。'));
  assert.ok(!prompts[0].includes('冒頭の挨拶'));
  // 12/9 第5回運営協議: フォーラム「融資情報1・2」は根拠に使わない。投稿は読まず、プロンプトにも出さない
  assert.equal(commentQuery,null);assert.ok(!prompts[0].includes('[投稿'));assert.ok(!prompts[0].includes('(B)'));
  assert.ok(!out.answer.includes('最新融資情報1'));
  assert.ok(out.answer.startsWith('## 2026年11月 グルコン融資情報一覧'));
  assert.ok(out.answer.includes('| 4:58:29 |')&&!out.answer.includes('田中')&&!out.answer.includes('9876'));
  assert.equal(events[0].meta.glucon_loan.status,'ok');assert.equal(events[0].meta.glucon_loan.posts_used,0);
  assert.deepEqual(JSON.parse(out.usedSources).comment_ids,[]);
  // スイッチが無ければ表にしない（ふつうの意味検索へ進む）
  const plain=await handleSemanticSearch(new Request('https://fixture.supabase.co/functions/v1/semantic-search',{method:'POST',headers:{'x-qa-ops-secret':'fixture-ops-secret-0123456789abcdef'},body:JSON.stringify({query:'2026年11月のグルコンの融資情報を一覧にして',skip_answer:true})})).catch(e=>e);
  assert.equal(prompts.length,1);void plain;
 }finally{
  globalThis.fetch=originalFetch;keys.forEach((k,i)=>saved[i]===undefined?Deno.env.delete(k):Deno.env.set(k,saved[i]!));
 }
});

Deno.test('a table cut off at the output limit drops the half row and says so',()=>{
 const t='| 区分 | 金融機関 |\n|---|---|\n| 公庫 | 日本政策金融公庫 |\n| セゾン | 出光クレジット | 5,';
 const a=gluconLoanAnswer('2026年11月',t,[],'2026-10-26〜2026-11-28',3,true);
 assert.ok(a.includes('| 公庫 | 日本政策金融公庫 |')&&!a.includes('出光'));
 assert.ok(a.includes('途中で切れました'));
 assert.ok(!gluconLoanAnswer('2026年11月',t,[],'p',3,false).includes('途中で切れました'));
});

Deno.test('names with 氏・様 are removed too, a bank name joined to a name is not a shield',()=>{
 const out=stripMemberNames('| 公庫 | 日本政策金融公庫 | 山本氏の事例。公庫山田様の紹介。静銀さん経由 |');
 assert.ok(!out.includes('山本')&&!out.includes('山田'));
 assert.ok(out.includes('静銀さん'));
});
