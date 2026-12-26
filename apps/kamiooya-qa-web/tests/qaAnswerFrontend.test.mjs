import test from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import vm from 'node:vm';
function load(){
 const values=new Map();const storage={getItem:k=>values.get(k)||null,setItem:(k,v)=>values.set(k,v),removeItem:k=>values.delete(k)};
 const app=vm.runInNewContext(readFileSync(new URL('../../../215_kamiooya/C1_cursor/1c_神・大家さん倶楽部_AI推進/神・大家さん倶楽部情報Q&Aチャットボット/app.js',import.meta.url),'utf8')+'\nApp;',{
  document:{addEventListener(){},getElementById:()=>null},window:{setTimeout,clearTimeout},console,URL,fetch,Intl,Date,crypto,AbortSignal,AbortController,sessionStorage:storage
 });
 app.authGatewayBase='https://gateway.example';app.state.currentUser={id:'one'};app.retryDelay=async()=>{};app.answerPollDelay=async()=>{};return {app,storage};
}
const job='11111111-1111-4111-8111-111111111111';
test('frontend resumes polling after disconnection without sending another generation request',async()=>{
 const {app}=load();let submitted=0,statusCalls=0;
 app.apiClient=async(method)=>{
  if(method==='POST'){submitted++;return {job_id:job,status:'running'};}
  if(statusCalls++<3){const e=new Error('temporary');e.httpStatus=503;throw e;}
  return {job_id:job,status:'done',result:{answer:'completed'}};
 };
 await assert.rejects(app.runAnswerJob('mine','question','semantic',new AbortController().signal));
 assert.equal(submitted,1);assert.equal(app.state.pendingAnswerRequest.jobId,job);
 const result=await app.runAnswerJob('mine','question','semantic',new AbortController().signal);
 assert.equal(result.answer,'completed');assert.equal(submitted,1);app.clearPendingAnswer();assert.equal(app.readPendingAnswer(),null);
});
test('pending request identifiers survive admission response loss and are reused',async()=>{
 const {app}=load();const ids=[];let attempts=0;
 app.apiClient=async(method,path,body)=>{
  if(method==='POST'){ids.push(body.request_id);if(attempts++<3){const e=new Error('lost response');e.httpStatus=503;throw e;}return {job_id:job,status:'running'};}
  return {job_id:job,status:'done',result:{answer:'one answer'}};
 };
 await assert.rejects(app.runAnswerJob('mine','question','normal',new AbortController().signal));
 app.state.pendingAnswerRequest=null;assert.ok(app.readPendingAnswer());
 assert.equal((await app.runAnswerJob('mine','question','normal',new AbortController().signal)).answer,'one answer');
 assert.equal(new Set(ids).size,1);
});
test('a late result cannot cross a logout or user switch',async()=>{
 const {app}=load();let resolveStatus;
 app.apiClient=async method=>method==='POST'?{job_id:job,status:'running'}:new Promise(r=>{resolveStatus=r;});
 const pending=app.runAnswerJob('mine','private question','normal',new AbortController().signal);
 for(let i=0;i<20&&!resolveStatus;i++)await Promise.resolve();
 app.state.currentUser={id:'two'};resolveStatus({job_id:job,status:'done',result:{answer:'private'}});
 await assert.rejects(pending,e=>e.name==='AbortError');
 app.state.pendingAnswerRequest=null;assert.equal(app.readPendingAnswer(),null);
});
test('terminal failures clear the pending request and do not automatically regenerate',async()=>{
 const {app}=load();let posts=0;
 app.apiClient=async method=>{if(method==='POST'){posts++;return {job_id:job,status:'running'};}return {job_id:job,status:'failed',error:'answer_timeout'};};
 await assert.rejects(app.runAnswerJob('mine','question','normal',new AbortController().signal),/制限時間/);
 assert.equal(posts,1);assert.equal(app.state.pendingAnswerRequest,null);
});
// 2026-12-09 グルコン融資情報一覧: 回答の表を消さずに出し、横スクロールの枠に入れる。
test('answer tables survive sanitizing and get a horizontal scroll wrapper',()=>{
 let allowed=[];
 const app=vm.runInNewContext(readFileSync(new URL('../../../215_kamiooya/C1_cursor/1c_神・大家さん倶楽部_AI推進/神・大家さん倶楽部情報Q&Aチャットボット/app.js',import.meta.url),'utf8')+'\nApp;',{
  document:{addEventListener(){},getElementById:()=>null},window:{setTimeout,clearTimeout},console,URL,fetch,Intl,Date,crypto,AbortSignal,AbortController,
  marked:{parse:()=>'<table><thead><tr><th>区分</th></tr></thead><tbody><tr><td>公庫</td></tr></tbody></table>'},
  DOMPurify:{sanitize:(html,opts)=>{allowed=opts.ALLOWED_TAGS;return html;}},
 });
 const html=app.formatAssistantHtml('| 区分 |\n|---|\n| 公庫 |');
 for(const tag of ['table','thead','tbody','tr','th','td'])assert.ok(allowed.includes(tag),tag);
 assert.ok(html.startsWith('<div class="md-table-wrap"><table>')&&html.endsWith('</table></div>'));
});
// 長いチャットを軽くする（スイッチ long_chat_light、2026-12-25 A-1/A-2）
function fakeEl(tag){
 const el={tagName:tag,children:[],attrs:{},dataset:{},className:'',listeners:{},scrollTop:0,clientHeight:600,offsetTop:0,offsetHeight:40,parent:null,_html:'',
  get scrollHeight(){return this.children.length*100;},
  get innerHTML(){return this._html;},
  set innerHTML(v){this._html=v;if(v==='')this.children=[];if(v.includes('<button')){const b=fakeEl('button');b.textContent=v.replace(/<[^>]+>/g,'');this.children=[b];b.parent=this;}},
  appendChild(c){c.parent=this;this.children.push(c);return c;},
  setAttribute(k,v){this.attrs[k]=String(v);},getAttribute(k){return k in this.attrs?this.attrs[k]:null;},
  addEventListener(t,f){this.listeners[t]=f;},
  get previousElementSibling(){const s=this.parent&&this.parent.children;const i=s?s.indexOf(this):-1;return i>0?s[i-1]:null;},
  querySelector(sel){return this.querySelectorAll(sel)[0]||null;},
  querySelectorAll(sel){const out=[];const walk=n=>{for(const c of n.children){if(sel==='[data-role]'?('data-role' in c.attrs):sel==='button'?c.tagName==='button':sel==='.'+c.className)out.push(c);walk(c);}};walk(this);return out;},
  contains(){return true;}
 };
 return el;
}
function loadChat(features){
 const area=fakeEl('div');let parsed=0;
 const app=vm.runInNewContext(readFileSync(new URL('../../../215_kamiooya/C1_cursor/1c_神・大家さん倶楽部_AI推進/神・大家さん倶楽部情報Q&Aチャットボット/app.js',import.meta.url),'utf8')+'\nApp;',{
  document:{addEventListener(){},getElementById:()=>null,createElement:fakeEl},window:{setTimeout,clearTimeout},console,URL,fetch,Intl,Date,crypto,AbortSignal,AbortController,
  marked:{parse:(raw)=>{parsed++;return '<p>'+raw+'</p>';}},DOMPurify:{sanitize:(html)=>html},
 });
 app.elements={chatMessages:area};app.state.features=features;
 return {app,area,parsedCount:()=>parsed};
}
function turns(n){const list=[];for(let i=0;i<n;i++){list.push({role:'user',content:'q'+i});list.push({role:'assistant',content:'a'+i});}return list;}
const bubbles=area=>area.children.filter(c=>'data-role' in c.attrs);
const extra=(area,cls)=>area.children.filter(c=>c.className===cls);

test('long_chat_light off: every message is drawn and no banner or older button appears',()=>{
 const {app,area}=loadChat({});
 app.state.chatMessages=turns(25);app.renderChatMessages();
 assert.equal(bubbles(area).length,50);
 assert.equal(extra(area,'chat-older').length,0);
 assert.equal(extra(area,'chat-new-suggest').length,0);
});

test('long_chat_light on: only the latest 20 turns are drawn, older ones come back on request',()=>{
 const {app,area}=loadChat({long_chat_light:{members:true}});
 app.state.chatMessages=turns(25);app.renderChatMessages();
 assert.equal(bubbles(area).length,40);
 const older=extra(area,'chat-older');
 assert.equal(older.length,1);
 assert.equal('data-role' in older[0].attrs,false);
 assert.equal(area.children[0],older[0]);
 assert.match(older[0].children[0].textContent,/以前のやり取りを表示（5往復）/);
 // スクロール位置の比べ方は全体の件数のまま
 assert.equal(area.dataset.msgCount,'50');
 older[0].children[0].listeners.click();
 assert.equal(bubbles(area).length,50);
 assert.equal(extra(area,'chat-older').length,0);
 assert.equal(area.dataset.msgCount,'50');
});

test('long_chat_light on: over 10 turns shows the new-chat suggestion without data-role',()=>{
 const {app,area}=loadChat({long_chat_light:{members:true}});
 app.state.chatMessages=turns(10);app.renderChatMessages();
 assert.equal(extra(area,'chat-new-suggest').length,0);
 app.state.chatMessages=turns(11);app.renderChatMessages();
 const tip=extra(area,'chat-new-suggest');
 assert.equal(tip.length,1);
 assert.equal('data-role' in tip[0].attrs,false);
 assert.equal(area.children[area.children.length-1],tip[0]);
 assert.match(tip[0].innerHTML,/新しいチャットをおすすめします/);
 let started=0;app.createNewChatPlaceholder=()=>{started++;};
 tip[0].children[0].listeners.click();
 assert.equal(started,1);
});

test('long_chat_light on: a new chat starts folded again',()=>{
 const {app,area}=loadChat({long_chat_light:{members:true}});
 app.switchScreen=()=>{};app.showToast=()=>{};
 app.state.chatMessages=turns(25);app.state.showAllChatMessages=true;app.renderChatMessages();
 assert.equal(bubbles(area).length,50);
 app.createNewChatPlaceholder();
 assert.equal(app.state.showAllChatMessages,false);
});

test('long_chat_light on: the same answer text is converted from Markdown only once',()=>{
 const {app,parsedCount}=loadChat({long_chat_light:{members:true}});
 app.state.chatMessages=turns(3);
 app.renderChatMessages();const first=parsedCount();
 app.renderChatMessages();app.renderChatMessages();
 assert.equal(first,3);
 assert.equal(parsedCount(),3);
 const {app:off,parsedCount:offCount}=loadChat({});
 off.state.chatMessages=turns(3);off.renderChatMessages();off.renderChatMessages();
 assert.equal(offCount(),6);
});

test('chatLightStart counts turns by questions and the cache stays bounded',()=>{
 const {app}=loadChat({});
 assert.equal(app.chatLightStart(turns(20)),0);
 assert.equal(app.chatLightStart(turns(21)),2);
 assert.equal(app.chatLightStart([{role:'assistant',content:'x'},...turns(20)]),1);
 app.assistantHtmlCacheMax=3;
 for(const t of ['a','b','c','d'])app.formatAssistantHtmlCached(t);
 assert.equal(app.assistantHtmlCache.size,3);
 assert.equal(app.assistantHtmlCache.has('a'),false);
});
