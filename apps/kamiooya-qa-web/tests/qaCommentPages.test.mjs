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
// 12/9 第5回運営協議: 融資情報1・2は検索タブの一覧に出さない。除いた分は次のページで埋め、画面の「500件未満なら最後」を崩さない。
test('comment pages skip 融資情報1・2 and refill to 500 so the listing does not stop early',async()=>{
 const rows=Array.from({length:1200},(_,i)=>({id:i+1,comment_id:String(i+1),content:'c',forum_category:i%3===0?'融資情報1':i%3===1?'融資情報2(不動産会社提携ローン)':'資金調達（補助金・助成金・特殊な融資）'}));
 const cursors=[];
 const adapter=createProductionAdapter(config,async()=>false,async()=>'',async(url,options)=>{const after=JSON.parse(options.body).after_id;cursors.push(after);return Response.json({comments:rows.filter(r=>r.id>after).slice(0,500)});});
 const first=await adapter.deps.forward('POST','/comments-page',{after_id:0,loan_policy:true});
 assert.equal(first.comments.length,400);assert.ok(first.comments.every(r=>r.forum_category.startsWith('資金調達')));
 assert.deepEqual(cursors,[0,500,1000]);
 const ids=first.comments.map(r=>r.id);assert.deepEqual(ids,[...ids].sort((a,b)=>a-b));
 // ちょうど500件たまったら、その位置で止める（次はその続きから）
 const many=Array.from({length:1500},(_,i)=>({id:i+1,comment_id:String(i+1),content:'c',forum_category:i<100?'融資情報1':'DIY部'}));
 const a2=createProductionAdapter(config,async()=>false,async()=>'',async(url,options)=>{const after=JSON.parse(options.body).after_id;return Response.json({comments:many.filter(r=>r.id>after).slice(0,500)});});
 const p=await a2.deps.forward('POST','/comments-page',{after_id:0,loan_policy:true});
 // 会員（loan_policy なし）は今までどおり全部
 const plain=await a2.deps.forward('POST','/comments-page',{after_id:0});
 assert.equal(plain.comments[0].id,1);assert.equal(plain.comments.length,500);
 assert.equal(p.comments.length,500);assert.equal(p.comments[0].id,101);assert.equal(p.comments.at(-1).id,600);
});
