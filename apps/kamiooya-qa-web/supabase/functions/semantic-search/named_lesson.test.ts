import assert from 'node:assert/strict';
import {handleSemanticSearch} from './handler.ts';

Deno.test('named summaries use complete registered transcript without unrelated semantic hits, including missing and ambiguous targets',async()=>{
 const keys=['GEMINI_API_KEY','SUPABASE_URL','SUPABASE_SERVICE_ROLE_KEY','QA_OPS_SERVER_SECRET','SEMANTIC_SEARCH_DISABLED'];
 const saved=keys.map(k=>Deno.env.get(k)),fetch=globalThis.fetch;
 ['fixture-provider','https://fixture.supabase.co','fixture-service','fixture-ops-secret-0123456789abcdef','0'].forEach((v,i)=>Deno.env.set(keys[i],v));
 const title='【実践】担保ローンの活用と資金戦略';
 let scenario='resolved',prompt='',generated=0; const events:any[]=[];
 globalThis.fetch=async(input,init)=>{
  const url=new URL(input instanceof Request?input.url:String(input));
  const body=typeof init?.body==='string'?JSON.parse(init.body):{};
  if(url.pathname.endsWith('/knowledge_sources'))return Response.json(scenario==='missing'?[]:[
   {id:121,title,source_key:'westudy:fixture:vimeo:123',meta_json:{lesson_slug:'fixture'}},
   ...(scenario==='ambiguous'?[{id:122,title,meta_json:{lesson_slug:'different'}}]:[])
  ]);
  if(url.pathname.endsWith('/knowledge_chunks')){
   if(url.searchParams.has('or'))return Response.json([]);
   assert.equal(url.searchParams.get('source_id'),'in.(121)');
   return Response.json(Array.from({length:6},(_,i)=>({chunk_key:'k'+i,source_id:121,start_sec:i*90,content:'字'.repeat(650)+(i===5?'最後の結論':'')})));
  }
  if(url.pathname.endsWith(':generateContent')){generated++;prompt=body.contents[0].parts[0].text;return Response.json({candidates:[{content:{parts:[{text:'登録字幕による要約（セミナー6）'}]}}]});}
  if(url.pathname.endsWith('/app_qa_search_events')){events.push(body);return Response.json([],{status:201});}
  if(url.pathname.endsWith('/qa_feature_flags'))return Response.json([]);
  // A named lesson must not call embeddings or any general semantic/keyword RPC.
  throw new Error('unexpected request '+url.pathname);
 };
 const ask=async(query:string,options:Record<string,unknown>={})=>{
  const r=await handleSemanticSearch(new Request('https://fixture.supabase.co/functions/v1/semantic-search',{method:'POST',headers:{'x-qa-ops-secret':'fixture-ops-secret-0123456789abcdef'},body:JSON.stringify({query,...options,named_lesson_summary:true,clarify:true,answer_tier:'lite',history:options.lesson_choices?[]:[{question:'前の別の話題',answer:'別動画の話'}]})}));
  assert.equal(r.status,200);return r.json();
 };
 try{
  const out=await ask(`講座内の「${title}」動画の内容を要約して`);
  assert.ok(prompt.includes('最後の結論'));assert.ok(!prompt.includes('前の別の話題'));
  assert.ok(out.answer.includes('登録済み字幕'));assert.equal(out.relatedChunks.length,6);
  assert.deepEqual(JSON.parse(out.usedSources),{comment_ids:[],chunk_keys:['k0','k1','k2','k3','k4','k5'],openchat_ids:[]});
  assert.equal(out.meta.embeddingProviderCalls,0);assert.equal(events[0].meta.named_lesson_summary.status,'resolved');
  await ask('https://westudy.co.jp/lesson/fixture を要約して');assert.equal(generated,2);
  scenario='missing'; assert.ok((await ask(`「${title}」動画を要約して`)).answer.includes('特定できません'));
  scenario='ambiguous';assert.ok((await ask(`「${title}」動画を要約して`)).answer.includes('複数'));
  const choices={lesson_choices:true};
  assert.deepEqual((await ask('こんな講座があったと思うんだけど、探して',choices)).lessonChoices.map((r:any)=>r.id),[121,122]);
  assert.deepEqual((await ask('「'+title+'」を要約して',choices)).lessonChoices.map((r:any)=>r.id),[121,122]);
  assert.equal(generated,2);
  await ask('タイトルの表記が変わっても要約', {...choices,lesson_source_id:121});
  assert.equal(generated,3);
  assert.ok((await ask('「'+title+'」を要約', {...choices,lesson_source_id:999})).answer.includes('特定できません'));
  assert.equal(generated,3);
 }finally{globalThis.fetch=fetch;keys.forEach((k,i)=>saved[i]===undefined?Deno.env.delete(k):Deno.env.set(k,saved[i]!));}
});
