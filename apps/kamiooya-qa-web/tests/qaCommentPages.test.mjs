import test from 'node:test';
import assert from 'node:assert/strict';
import {createProductionAdapter} from '../lib/raimoAuthAdapter.ts';
const config={origin:'https://app.example',raimoBase:'https://app.example/miniAppApi/test',gatewaySecret:'g'.repeat(40),proxySecret:'p'.repeat(40),projectUrl:'https://fixture.supabase.co',serviceKey:'service-only'};
test('comment page adapter fixes the upstream route and projects only approved display fields',async()=>{
 let call;
 const adapter=createProductionAdapter(config,async()=>false,async()=>'',async(url,options)=>{call={url,body:JSON.parse(options.body)};return Response.json({comments:[{id:501,comment_id:'42',content:'display',posted_at:'2025-01-01',author_email:'private',ip_address:'private',password_hash:'private',secret:'private'}]});});
 const result=await adapter.deps.forward('POST','/comments-page',{after_id:500,limit:50000,secret:'forged'});
 assert.equal(call.url,config.raimoBase+'/internal/read/comments-page');assert.deepEqual(call.body,{after_id:500,__gateway_secret:config.gatewaySecret});
 assert.deepEqual(result,{comments:[{id:501,comment_id:'42',posted_at:'2025-01-01',content:'display'}]});
});
test('invalid page cursors never reach the backend',async()=>{
 let calls=0;const adapter=createProductionAdapter(config,async()=>false,async()=>'',async()=>{calls++;throw new Error('unexpected');});
 for(const after_id of [-1,0.5,'1 OR 1=1',Number.MAX_SAFE_INTEGER+1])await assert.rejects(adapter.deps.forward('POST','/comments-page',{after_id}),e=>e.code==='invalid_request');
 assert.equal(calls,0);
});
// 12/10 運営「一旦はAで」: 検索タブの一覧には融資情報1・2も出す（WeStudy のコミュニティ検索と同じ）。外すのはチャットの答えだけ。
test('comment pages keep 融資情報1・2 in the search list (A) and never read the loan id table',async()=>{
 const rows=Array.from({length:500},(_,i)=>({id:i+1,comment_id:String(i+1),content:'c',forum_category:i%3===0?'融資情報1':i%3===1?'融資情報2(不動産会社提携ローン)':''}));
 let restReads=0;const cursors=[];
 const adapter=createProductionAdapter(config,async()=>false,async()=>'',async(url,options)=>{if(String(url).includes('/rest/v1/'))restReads++;if(options?.body)cursors.push(JSON.parse(options.body).after_id);return Response.json({comments:rows});});
 for(const input of [{after_id:0},{after_id:0,loan_policy:true}]){
  const page=await adapter.deps.forward('POST','/comments-page',input);
  assert.equal(page.comments.length,500);assert.equal(page.comments.filter(r=>String(r.forum_category).startsWith('融資情報')).length,334);
 }
 assert.deepEqual(cursors,[0,0]);assert.equal(restReads,0);
 const g=await adapter.deps.forward('GET','/comments',{});
 assert.equal(g.comments.length,500);
});
