import {createAnswerJobs,createRestAnswerStore,compactAnswerResult} from './qaAnswerJobs.ts';
import {featureAllowed} from './featureFlags.ts';
import {memberNoAlreadyApproved} from './rosterMatch.ts';
import {applicationKey,matchApplications,type ApplicationEntry} from './applicationAccess.ts';
import {answerTier,cacheable,queryKey,fresh} from './answerCost.ts';
import {LOAN_POLICY_STAGE,loanPolicyFor} from './loanForum.ts';
import {mayBeNamedLessonRequest} from './namedLesson.ts';
import {answerHash,cleanMeta,RAIMO_ANSWER_MODEL,type AnswerMeta} from './answerMeta.ts';
// Runtime-neutral production adapters. Secrets are injected only by the Edge entrypoint.
import type { GatewayDependencies } from './raimoAuthGateway.ts';
export type RuntimeConfig = { origin: string; raimoBase: string; gatewaySecret: string; projectUrl: string; serviceKey: string; proxySecret: string; githubDispatchToken?: string };
// 運営分析の「ランキングを作り直す」で起動する Actions（2026-11-23）。鍵は Actions の起動だけができる、このリポジトリ限定のもの。
const REBUILD_WORKFLOW='https://api.github.com/repos/m19mhrts83-cyber/project-GE/actions/workflows/course-theme-weekly.yml/dispatches';
// gateway の証明（X-Gateway-Proof）で呼んでよいサーバー側の窓口。
export const SERVER_FUNCTIONS=['qa-analytics','srt-ingest','qa-search-log'] as const;
export const digest = async (s: string) => Array.from(new Uint8Array(await crypto.subtle.digest('SHA-256', new TextEncoder().encode(s))), b => b.toString(16).padStart(2, '0')).join('');
export class UpstreamError extends Error {
  code: string; status: number;
  constructor(code: string, status: number) { super(code); this.code=code; this.status=status; }
}
// メールに書く有効期限は日本時間の「2026年11月15日 12:59」形式（24時間表記、分は切り捨て＝表示より前に切れない）。2026-11-15 松野さん
export function jstDeadlineLabel(iso: string): string {
  const t = Date.parse(iso);
  if (!Number.isFinite(t)) return '';
  const d = new Date(t + 9 * 3600 * 1000);
  const p = (n: number) => String(n).padStart(2, '0');
  return d.getUTCFullYear() + '年' + (d.getUTCMonth() + 1) + '月' + d.getUTCDate() + '日 ' + p(d.getUTCHours()) + ':' + p(d.getUTCMinutes());
}
// Raimo API YAML（WeStudy_API_secret_admin_upgrade.yaml）の errorMessage → errorCode。
// Raimo が errorCode を返さなくなっても、画面が「名簿外なら通常登録へ」などの分岐を続けられるようにする。
const BACKEND_MESSAGE_CODES: Array<[string,string]> = [
  ['名簿に一致する会員が見つかりません','not_on_roster'],
  ['名簿に会員番号が見つかりません','member_not_found'],
  ['このメールアドレスは既に登録されています','email_taken'],
  ['再登録できる退会・却下アカウントが見つかりません','user_not_found'],
  ['移譲先ユーザーが見つかりません','user_not_found'],
  ['対象ユーザーが見つかりません','user_not_found'],
  ['登録されたメールアドレスを入力してください','user_not_found'],
  ['リンクが無効です','invalid_token'],
  ['承認待ちです','not_approved'],
  ['承認済みユーザーのみ','not_approved'],
  ['会員権限を確認してください','not_approved'],
  ['管理者のみ','forbidden'],
];
export function backendCodeFromMessage(message: string): string {
  const m=String(message||'');
  if(!m)return '';
  for(const [text,code] of BACKEND_MESSAGE_CODES) if(m.includes(text)) return code;
  return '';
}

export function createProductionAdapter(c: RuntimeConfig, verify: (raw: string, stored: string) => Promise<boolean>, hash: (raw: string) => Promise<string>, transport: typeof fetch = fetch, jobsRuntime?:{schedule(task:Promise<void>):void;semantic(req:Request):Promise<Response>}) {
  if (!/^https:\/\//.test(c.raimoBase) || !c.raimoBase.startsWith(c.origin+'/miniAppApi/') ||
      !/^https:\/\/[a-z]+\.supabase\.co$/.test(c.projectUrl) || [c.gatewaySecret,c.proxySecret].some(v=>v.length<32) || !c.serviceKey) throw new Error('invalid_configuration');
  const semanticUrl=c.projectUrl+'/functions/v1/semantic-search';
  const auth = { apikey:c.serviceKey, Authorization:'Bearer '+c.serviceKey, 'Content-Type':'application/json' };
  const rest = async (path: string, options: RequestInit={}) => {
    const r=await transport(c.projectUrl+'/rest/v1/'+path,{...options,headers:{...auth,...options.headers},signal:AbortSignal.timeout(20000)});
    if(!r.ok) throw new Error('persistence_unavailable');
    const text=await r.text();
    return text?JSON.parse(text):null;
  };
  const backend = async (method: string, path: string, input: Record<string,unknown>={}, signal?:AbortSignal) => {
    // Read aliases keep the server proof in a POST body, never in URLs or access logs.
    // The server proof is never supplied by the browser.
    let url=c.raimoBase+(method==='GET'?'/internal/read':'')+path;
    const data={...input,__gateway_secret:c.gatewaySecret};
    const options:RequestInit={method:method==='GET'?'POST':method,headers:{'Content-Type':'application/json'},signal:signal||AbortSignal.timeout(60000),redirect:'error'};
    options.body=JSON.stringify(data);
    const r=await transport(url,options);
    let result;try{result=await r.json();}catch{throw new Error('backend_unavailable');}
    if(!r.ok) {
      const codes=['email_taken','not_on_roster','already_registered','invalid_token','not_approved','user_not_found','forbidden','member_not_found'];
      // 2026-11-20: Raimo の返事から errorCode が消え、{status,message} だけになった（新規登録が全件 operation_failed に）。
      // errorCode が無いときは、API YAML の errorMessage から元のコードに戻す。
      const raw=String(result?.errorCode||result?.error_code||'')||backendCodeFromMessage(String(result?.errorMessage||result?.message||''));
      const code=codes.includes(raw)?raw:'operation_failed';
      throw new UpstreamError(code,r.status>=500?503:400);
    }
    return result;
  };
  const lookup = async (input: Record<string,unknown>) => { const field=Object.keys(input)[0];if(!['email','user_id','reset_token'].includes(field))throw new Error('invalid_lookup');return (await backend('POST','/internal/auth-user/'+field,input)).user || null; };
  const memberOf = async (u:any) => u ? { id:String(u.id),email:String(u.email),role:String(u.role),status:String(u.status),authVersion:await digest(c.gatewaySecret+'\u0000'+String(u.password_hash||'')),name:u.name,member_no:u.member_no,prefecture:u.prefecture } : null;
  const sessions:GatewayDependencies['sessions']={
    async get(token){ const rows=await rest('raimo_auth_sessions?token_hash=eq.'+await digest(token)+'&select=user_id,auth_version,expires_at&limit=1'); const r=rows[0];return r?{uid:r.user_id,authVersion:r.auth_version,expires:Date.parse(r.expires_at)}:null; },
    async put(token,s){await rest('raimo_auth_sessions',{method:'POST',headers:{Prefer:'return=minimal'},body:JSON.stringify({token_hash:await digest(token),user_id:s.uid,auth_version:s.authVersion,expires_at:new Date(s.expires).toISOString()})});},
    async delete(token){await rest('raimo_auth_sessions?token_hash=eq.'+await digest(token),{method:'DELETE',headers:{Prefer:'return=minimal'}});}
  };
  const allow = async (key:string,max=10) => await rest('rpc/raimo_auth_take_limit',{method:'POST',body:JSON.stringify({key_hash:await digest(key),max_attempts:max,window_seconds:900})})===true;
  const parentSession=async(ref:string)=>{
    if(!/^[0-9a-f]{64}$/.test(ref))return null;
    return (await rest('raimo_auth_sessions?token_hash=eq.'+ref+'&select=user_id,auth_version,expires_at&limit=1'))[0]||null;
  };
  const sessionActive=(uid:string,s:any,u:any)=>!!(s&&s.user_id===uid&&Date.parse(s.expires_at)>Date.now()&&s.auth_version===u?.authVersion);
  const status = async (uid:string,ref:string) => {
    if(!/^[0-9a-f]{64}$/.test(ref))return {user_id:uid,session_active:false};
    const [s,u]=await Promise.all([parentSession(ref),lookup({user_id:uid}).then(memberOf)]);
    return {user_id:uid,status:u?.status,role:u?.role,email:u?.email,session_active:sessionActive(uid,s,u)};
  };

  const rosterHas=async(hashes:string[])=>{
    const found=new Set<string>();const list=hashes.filter(h=>/^[0-9a-f]{64}$/.test(h));
    for(let i=0;i<list.length;i+=100){const rows=await rest('qa_roster_hashes?select=hash&hash=in.('+list.slice(i,i+100).join(',')+')');for(const r of rows||[])found.add(String(r.hash));}
    return found;
  };
  // 申込シート（案A、12/9）の照合結果を引く。ログインのたびに引くので、同じキーは5分だけ覚える。
  const applicationCache=new Map<string,{at:number;entry:ApplicationEntry|null}>();
  const APPLICATION_COLUMNS='key_hash,state,status_label,applied_on,ever_paid,inactive_since';
  const applicationEntries=async(keys:string[])=>{
    const out=new Map<string,ApplicationEntry>();const ask:string[]=[];
    for(const k of new Set(keys.filter(h=>/^[0-9a-f]{64}$/.test(h)))){
      const hit=applicationCache.get(k);
      if(hit&&Date.now()-hit.at<300000){if(hit.entry)out.set(k,hit.entry);}else ask.push(k);
    }
    for(let i=0;i<ask.length;i+=100){
      const part=ask.slice(i,i+100);
      const rows=await rest('qa_application_entries?select='+APPLICATION_COLUMNS+'&key_hash=in.('+part.join(',')+')');
      const got=new Map<string,ApplicationEntry>((Array.isArray(rows)?rows:[]).map((r:any)=>[String(r.key_hash),r as ApplicationEntry]));
      for(const k of part){const e=got.get(k)||null;applicationCache.set(k,{at:Date.now(),entry:e});if(e)out.set(k,e);}
    }
    if(applicationCache.size>5000)applicationCache.clear();
    return out;
  };
  // 申込シートと「会員番号＋メール」が合い、支払い済みならその場で承認（案A、12/9 第5回運営協議）。
  // スイッチ auto_approval が「全員」なら全員に、owner/reviewers なら名指しのメールの人の登録だけに効く（試験用）。
  // 合わない・支払い済みでない・同じ番号の承認待ち/承認済みがいる・照合できないときは、今までどおり承認待ち（運営が手で承認）。
  const autoApprove=async(email:string,memberNo:string)=>{
    const flags=await rest('qa_feature_flags?select=feature,stage,owner_ids,reviewer_ids&feature=eq.auto_approval&limit=1');
    if(!featureAllowed(Array.isArray(flags)?flags[0]:undefined,{id:'',email}))return false;
    const u=await lookup({email});
    if(!u||u.status!=='pending')return false;
    const pending=await backend('GET','/admin/users/pending',{});
    // 本人は今回の登録内容で照合し、ほかの承認待ちは同じ番号がいないかを見るのに使う
    const users=(Array.isArray(pending?.users)?pending.users:[]).filter((x:any)=>String(x.id)!==String(u.id)).map((x:any)=>({id:String(x.id),member_no:x.member_no,email:x.email}));
    users.push({id:String(u.id),member_no:memberNo,email});
    const result=(await matchApplications(users,applicationEntries))[String(u.id)];
    if(result!=='paid')return false;
    // 同じ会員番号の承認済みアカウントがあれば人の確認へ（一覧が読めない時は例外で止まり、承認待ちのまま）
    const approved=await backend('GET','/admin/users',{});
    if(!Array.isArray(approved?.users))return false;
    if(memberNoAlreadyApproved(approved.users,memberNo,String(u.id)))return false;
    await backend('PUT','/admin/users/'+encodeURIComponent(String(u.id))+'/approve',{});
    await backend('POST','/notify/approval',{email}).catch(()=>{}); // メールが失敗しても承認は済んでいる（ログインはできる）
    // 登録人数の推移の「自動承認」用に時刻だけ残す（12/27）。残せなくても承認の結果は変えない
    await rest('qa_registration_auto_approvals',{method:'POST',headers:{Prefer:'return=minimal'},body:'{}'}).catch(()=>{});
    return true;
  };

  const deps:GatewayDependencies={origin:c.origin,sessions,allowLogin:email=>allow('login:'+email),
    authenticate:async(email,password)=>{const u=await lookup({email});if(!u||!await verify(password,String(u.password_hash||'')))return null;return memberOf(u);},
    member:async id=>memberOf(await lookup({user_id:id})),
    chatOwner:async id=>{const r=await backend('GET','/chat-sessions/'+id);return r.session?String(r.session.user_id):null;},
    forward:async(method,path,input)=>{
      if(method==='POST'&&path==='/comments-page'){
        const after=Number(input.after_id??0);
        if(!Number.isSafeInteger(after)||after<0)throw new UpstreamError('invalid_request',400);
        // 検索タブの一覧には融資情報1・2も出す（12/10 運営「一旦はAで」。外すのはチャットの答えだけ、lib/loanForum.ts）。
        const result=await backend('POST','/internal/read/comments-page',{after_id:after});
        if(!Array.isArray(result.comments)||result.comments.length>500)throw new Error('invalid_comment_page');
        const kept:any[]=result.comments;
        const keys=['id','source_type','comment_id','posted_at','author_name','content','parent_comment_id','created_at','updated_at','source_system','source_kind','forum_category','topic_title','course_tab','section_name','lesson_title','lesson_url','content_hash'];
        return {comments:kept.map((row:any)=>Object.fromEntries(keys.filter(k=>row[k]!==undefined).map(k=>[k,row[k]])))};
      }
      if(['/admin/master-transfer/validate','/admin/master-transfer/accept'].includes(path)){
        const x=await backend('POST','/admin/master-transfer/validate',{token:input.token});
        if(!(Date.parse(x.expires_at)>Date.now()) || String(x.to_user_id)!==String(input.actor_user_id))throw new UpstreamError('invalid_token',400);
        if(path.endsWith('/accept'))input={...input,from_user_id:x.from_user_id};
      }
      if(path==='/admin/master-transfer/start')input={...input,expires_at:new Date(Date.now()+86400000).toISOString()};
      if(path.startsWith('/admin/comments')){
        const isPrivate=(r:any)=>r && (String(r.comment_id||'').startsWith('admin_') || ['__admin_meta__','__master_xfer__'].includes(String(r.source_type)));
        if(isPrivate(input))throw new UpstreamError('forbidden',403);
        if(input.comment_id || /\/delete$/.test(path)){
          const field=input.comment_id?'comment_id':'id',value=input.comment_id||path.split('/')[3];
          const r=await backend('POST','/internal/auth-comment/'+field,{[field]:value});
          if(isPrivate(r.comment))throw new UpstreamError('forbidden',403);
        }
      }
      return backend(method,path,input);
    },
    attachmentSession:async(uid,parent)=>{
      const r=await transport(c.projectUrl+'/functions/v1/community-attachments',{method:'POST',headers:{'Content-Type':'application/json',Authorization:'Bearer '+c.proxySecret},body:JSON.stringify({operation:'session',user_id:uid,parent_session:parent}),signal:AbortSignal.timeout(20000)});
      if(!r.ok)throw new Error('attachments_unavailable');return r.json();
    },
    referenceEvents:async(userId,chatId)=>{
      // The inspected legacy deployment used context order for these recent semantic events.
      // Bound recovery to the archived pre-stable-label deployment. New filtered IDs
      // are not positional labels; those answers recover their persisted job DTO instead.
      const q=new URLSearchParams({select:'created_at,query_text,used_sources',user_id:'eq.'+userId,session_id:'eq.'+chatId,search_mode:'eq.semantic',result_status:'eq.ok',and:'(created_at.gte.2026-11-04T00:00:00+09:00,created_at.lt.2026-11-06T06:53:00+09:00)',order:'created_at.desc',limit:'100'});
      const jq=new URLSearchParams({select:'finished_at,query,result',user_id:'eq.'+userId,chat_id:'eq.'+chatId,status:'eq.done',order:'finished_at.desc',limit:'20'});
      const [events,sources,jobs]=await Promise.all([rest('app_qa_search_events?'+q),rest('knowledge_sources?select=id,source_key,title,video_url&limit=1000'),rest('qa_answer_jobs?'+jq)]);
      const keys=new Set<string>();
      for(const event of events){try{const ids=typeof event.used_sources==='string'?JSON.parse(event.used_sources):event.used_sources;for(const key of ids?.chunk_keys||[])if(typeof key==='string'&&/^[a-zA-Z0-9:_|.\/-]{1,250}$/.test(key))keys.add(key);}catch{}}
      const chunks:any[]=[];const selected=[...keys].slice(0,500);
      for(let offset=0;offset<selected.length;offset+=80){
        const group=[];
        for(let start=offset;start<Math.min(offset+80,selected.length);start+=20){
          const query=new URLSearchParams({select:'chunk_key,source_id,source_key,start_sec,end_sec,content',chunk_key:'in.('+selected.slice(start,start+20).join(',')+')',limit:'20'});
          group.push(rest('knowledge_chunks?'+query));
        }
        const pages=await Promise.all(group);
        chunks.push(...pages.flat().map((r:any)=>({...r,content:String(r.content||'').slice(0,800)})));
      }
      return {events,chunks,sources,jobs};
    },
    referenceMetadata:async()=>rest('rpc/qa_reference_metadata',{method:'POST',body:'{}'}),
    commentsByIds:async(ids:string[])=>{
      const keys='id,source_type,comment_id,posted_at,author_name,content,parent_comment_id,created_at,updated_at,source_system,source_kind,forum_category,topic_title,course_tab,section_name,lesson_title,lesson_url,content_hash';
      const list=ids.map(x=>'"'+x+'"').join(',');
      const rows=await rest('comments?select='+keys+'&comment_id=in.('+encodeURIComponent(list)+')&limit=20');
      // 運営用の行は出さない（一覧 /comments-page と同じ条件）
      // 融資情報1・2も出す（検索タブと同じ、12/10 A）
      const found=Array.isArray(rows)?rows:[];
      return found.filter((r:any)=>!String(r.comment_id||'').startsWith('admin_')&&!['__admin_meta__','__master_xfer__'].includes(String(r.source_type||'')));
    },
    featureFlags:async()=>rest('qa_feature_flags?select=feature,stage,owner_ids,reviewer_ids&limit=100'),
    application:{
      entries:applicationEntries,
      stats:async()=>{
        // 件数を数えるだけなのでハッシュは読まない。1000行ずつ、空になるまで
        const rows:ApplicationEntry[]=[];
        for(let offset=0,round=0;round<50;round++){
          const page=await rest('qa_application_entries?select=state,status_label,applied_on,ever_paid,inactive_since&order=key_hash&offset='+offset+'&limit=1000');
          if(!Array.isArray(page)||!page.length)break;
          rows.push(...page);offset+=page.length;
        }
        const m=(await rest('qa_application_meta?select=row_count,synced_at&id=eq.1&limit=1'))?.[0];
        // 取り込みのたびの自動承認（12/21）。マイグレーション前（列・表が無い）でも件数の画面は出す
        let auto:{summary:Record<string,unknown>|null;approved_at:string[]}|null=null;
        try{
          const a=(await rest('qa_application_meta?select=auto_approve&id=eq.1&limit=1'))?.[0];
          const since=new Date(Date.now()-70*86400000).toISOString();
          const done=await rest('qa_application_auto_approvals?select=approved_at&status=in.(approved,mail_failed)&approved_at=gte.'+encodeURIComponent(since)+'&limit=5000');
          auto={summary:a?.auto_approve??null,approved_at:(Array.isArray(done)?done:[]).map((r:any)=>String(r.approved_at||''))};
        }catch{auto=null;}
        return {rows,meta:m?{row_count:m.row_count,synced_at:m.synced_at}:null,auto};
      }
    },
    // 登録人数の推移（12/27）。日ごとの件数と、自動承認の時刻（登録の瞬間・取り込みのたびの両方）。件数の材料だけで、誰かは読まない
    registrationDaily:async(sinceDay:string)=>{
      const since=encodeURIComponent(sinceDay+'T00:00:00+09:00');
      const [daily,atSignup,atSync]=await Promise.all([
        rest('qa_registration_daily?select=day,total,active,pending,stopped,recorded_at&day=gte.'+sinceDay+'&order=day&limit=400'),
        rest('qa_registration_auto_approvals?select=approved_at&approved_at=gte.'+since+'&limit=5000'),
        rest('qa_application_auto_approvals?select=approved_at&status=in.(approved,mail_failed)&approved_at=gte.'+since+'&limit=5000')]);
      const times=[atSignup,atSync].flatMap(x=>Array.isArray(x)?x:[]).map((r:any)=>String(r.approved_at||''));
      return {daily:Array.isArray(daily)?daily:[],auto_approved_at:times};
    },
    roster:{
      has:rosterHas,
      meta:async()=>{const m=(await rest('qa_roster_meta?select=row_count,synced_at&id=eq.1&limit=1'))?.[0];return {row_count:m?.row_count,synced_at:m?.synced_at};}
    },
    listFeedback:async()=>rest('qa_answer_feedback?select=user_id,chat_id,message_id,rating,reasons,comment,question,answer,updated_at,answer_mode,answer_tier,answer_model,answer_reused&order=updated_at.desc&limit=200'),
    saveSourceClick:async row=>{await rest('qa_answer_source_clicks?on_conflict=user_id,chat_id,message_id,kind,source_key',{method:'POST',headers:{Prefer:'resolution=merge-duplicates,return=minimal'},body:JSON.stringify(row)});},
    listRecentJobs:async()=>rest('qa_answer_jobs?'+new URLSearchParams({select:'user_id,chat_id,mode,query,status,error_code,created_at,answer:result->>answer',created_at:'gte.'+new Date(Date.now()-30*86400000).toISOString(),order:'created_at.desc',limit:'2000'})),
    listSourceClicks:async()=>rest('qa_answer_source_clicks?select=user_id,chat_id,message_id,kind,source_key,title,label&order=clicked_at.desc&limit=1000'),
    // (2) 答えの作り方（モデル・使い回し）。評価のときに本文のハッシュで引く。11/11
    answerMeta:async(userId,chatId,answer)=>{
      const h=await answerHash(answer);
      const row=(await rest('qa_answer_meta?user_id=eq.'+encodeURIComponent(userId)+'&chat_id=eq.'+encodeURIComponent(chatId)+'&answer_hash=eq.'+h+'&select=mode,tier,model,reused&limit=1'))[0];
      return cleanMeta(row);
    },
    // (4) 質問ランキング＋講座テーマ案。最新の回と、その回の判断。11/11
    themeRounds:async(limit)=>rest('qa_theme_rounds?select=id,created_at,period_days,model,ranking,themes,stats&order=created_at.desc&limit='+Math.max(1,Math.min(10,limit))),
    themeDecisions:async(ids)=>{const ok=ids.filter(i=>/^r[0-9]{8}[a-z0-9_-]{0,20}$/.test(i));return ok.length?rest('qa_theme_decisions?select=round_id,theme_id,choice,revised_title,reason,decided_at&round_id=in.('+ok.join(',')+')'):[];},
    // (4) の拡張: オープンチャットの質問ランキング。最新の回だけ（1回 百KB前後）。11/16
    openchatRankings:async(limit)=>rest('qa_openchat_rankings?select=id,created_at,period_days,ranking,by_chat,stats&order=created_at.desc&limit='+Math.max(1,Math.min(5,limit))),
    // 画面からの作り直し（2026-11-23）。依頼の記録と、Actions の起動。
    rebuildRequests:async(limit)=>rest('qa_ranking_rebuilds?select=requested_by,requested_at,dispatched&order=requested_at.desc&limit='+Math.max(1,Math.min(20,limit))),
    requestRankingRebuild:async(userId)=>{
      const token=c.githubDispatchToken||'';
      if(!token)return {ok:false,error:'not_configured'};
      let error='';
      try{
        const r=await transport(REBUILD_WORKFLOW,{method:'POST',headers:{Authorization:'Bearer '+token,Accept:'application/vnd.github+json','X-GitHub-Api-Version':'2022-11-28','User-Agent':'kamiooya-ai-navi','Content-Type':'application/json'},body:JSON.stringify({ref:'main'}),signal:AbortSignal.timeout(20000)});
        if(r.status!==204)error='github_'+r.status;
      }catch{error='github_unreachable';}
      await rest('qa_ranking_rebuilds',{method:'POST',headers:{Prefer:'return=minimal'},body:JSON.stringify({requested_by:userId,dispatched:!error,error})});
      return error?{ok:false,error}:{ok:true};
    },
    saveThemeDecision:async row=>{await rest('qa_theme_decisions?on_conflict=round_id,theme_id',{method:'POST',headers:{Prefer:'resolution=merge-duplicates,return=minimal'},body:JSON.stringify(row)});},
    // 12/11: 会員には会員向けの行だけを DB から読む（返事の側でも publicChangeLog が絞る）。
    listChangeLog:async(opts)=>rest('qa_change_log?visible=is.true'+(opts?.admin?'':'&audience=eq.members')+'&select=released_on,title,body,trigger,audience&order=released_on.desc,id.desc&limit=200'),
    saveFeedback:async row=>{await rest('qa_answer_feedback?on_conflict=user_id,chat_id,message_id',{method:'POST',headers:{Prefer:'resolution=merge-duplicates,return=minimal'},body:JSON.stringify(row)});},
    // オプチャ一覧・検索（AI を使わない list_openchat）。会員は gateway 経由だけ。本人は gateway が確かめた user_id。
    openchatSearch:async(userId,input)=>{
      const body=JSON.stringify({...input,list_openchat:true,user_id:userId,session_id:null});
      const headers={'Content-Type':'application/json','X-Gateway-Proof':c.gatewaySecret};
      const r=jobsRuntime?await jobsRuntime.semantic(new Request(semanticUrl,{method:'POST',headers,body})):await transport(semanticUrl,{method:'POST',headers,body,signal:AbortSignal.timeout(30000)});
      const data=await r.json().catch(()=>null);
      if(!r.ok||!data||typeof data!=='object')throw new UpstreamError('operation_failed',503);
      return data;
    },
    // 分析・字幕取込・検索記録の窓口。会員に配る鍵は使わず、gateway の証明だけで呼ぶ（行き先は決め打ち）。
    serverFunction:async(name,input)=>{
      if(!SERVER_FUNCTIONS.includes(name))throw new UpstreamError('route_not_reviewed',403);
      const r=await transport(c.projectUrl+'/functions/v1/'+name,{method:'POST',headers:{'Content-Type':'application/json','X-Gateway-Proof':c.gatewaySecret},
        body:JSON.stringify(input),signal:AbortSignal.timeout(name==='srt-ingest'?140000:60000)});
      const data=await r.json().catch(()=>({}));
      return {status:r.status,body:data&&typeof data==='object'?data:{}};
    },
    publicAction:async(path,input)=>{
      const email=String(input.email||'').trim().toLowerCase();
      if(!await allow('public:'+path+':'+(email||String(input.token||'')),5))throw new UpstreamError('try_later',429);
      if(['/auth/register','/auth/reregister','/auth/register-roster','/auth/reregister-roster'].includes(path)){
        const password=String(input.password_hash||'');if(password.length<8||new TextEncoder().encode(password).length>72)throw new UpstreamError('invalid_password',400);
        const data={email,password_hash:await hash(password),name:String(input.name||'').slice(0,200),member_no:String(input.member_no||'').slice(0,100),prefecture:String(input.prefecture||'').slice(0,50)};
        // 旧「名簿一致で即承認」（Raimo の members 表＝WeStudy のメール）は使わない（案A、12/9）。古い画面が呼んでも
        // 「名簿外」と返し、画面は通常の登録へ進む＝申込シートの照合だけで承認が決まる。
        if(path.endsWith('-roster'))throw new UpstreamError('not_on_roster',400);
        const r=await backend('POST',path,data);
        // 会員から見た流れは一本（12/7 松野さん）: 受付メール → 照合できればすぐ承認メール、できなければ運営の承認後に承認メール。
        await backend('POST','/notify/registration-received',{email}).catch(()=>{}); // 受付メールが失敗しても登録は済んでいる
        const auto=await autoApprove(email,data.member_no).catch(()=>false);
        await backend('POST','/notify/registration',{email,member_no:data.member_no,note:auto?'アプリ登録（申込シート一致・支払い済みで自動承認済み・対応不要）':'アプリ登録',registered_at:new Date().toISOString()});
        return auto?{...r,auto_approved:'true'}:r;
      }
      if(path==='/auth/reset-password/check')return {email}; // no unauthenticated account enumeration
      if(path==='/auth/forgot-password/issue'){
        const u=await lookup({email});
        if(u?.status==='approved'){
          const token=crypto.randomUUID()+crypto.randomUUID();const expires_at=new Date(Date.now()+1800000).toISOString();
          await backend('POST',path,{email,token:await digest(token),expires_at});
          await backend('POST','/notify/password-reset',{email,expires_at:jstDeadlineLabel(expires_at),reset_url:c.origin+'/#reset-password?token='+encodeURIComponent(token)});
        }
        return {success:true};
      }
      if(['/auth/forgot-password/validate','/auth/reset-password'].includes(path)){
        const token=String(input.token||'');if(token.length<32||token.length>200)throw new UpstreamError('invalid_token',400);
        const u=await lookup({reset_token:await digest(token)});
        if(!u||u.status!=='approved'||!(Date.parse(u.reset_expires_at)>Date.now()))throw new UpstreamError('invalid_token',400);
        if(path.endsWith('/validate'))return {email:u.email,token,expires_at:u.reset_expires_at};
        const password=String(input.password_hash||'');if(password.length<8||new TextEncoder().encode(password).length>72)throw new UpstreamError('invalid_password',400);
        return backend('POST',path,{token:await digest(token),password_hash:await hash(password)});
      }
      // Legacy browser notifications are redundant: issuance above performs the operation server-side.
      if(['/notify/password-reset','/notify/registration'].includes(path))return {ok:true};
      throw new UpstreamError('route_not_reviewed',403);
    }
  };
  const recordMeta=(job:{user_id:string;chat_id:string},answer:string,m:AnswerMeta)=>answerHash(answer)
    .then(h=>rest('qa_answer_meta?on_conflict=user_id,chat_id,answer_hash',{method:'POST',headers:{Prefer:'resolution=merge-duplicates,return=minimal'},
      body:JSON.stringify({user_id:job.user_id,chat_id:job.chat_id,answer_hash:h,...m,created_at:new Date().toISOString()})}))
    .catch(()=>{/* 記録できなくても答えは返す */});
  if(jobsRuntime)deps.jobs=createAnswerJobs({
    store:createRestAnswerStore(rest),schedule:jobsRuntime.schedule,
    authorize:async job=>{
      const [u,parent,owner]=await Promise.all([deps.member(job.user_id),parentSession(job.parent_session_ref),deps.chatOwner(job.chat_id)]);
      return !!(u&&u.status==='approved'&&u.authVersion===job.auth_version&&sessionActive(job.user_id,parent,u)&&owner===job.user_id);
    },
    execute:async(job,signal,lessonSourceId)=>{
      // deep = (1)の「より詳しく調べる」。意味検索を上位のモデルで、使い回しなしで答える。
      if(job.mode!=='semantic'&&job.mode!=='deep'){
        const result=compactAnswerResult(await backend('POST','/chat-sessions/'+job.chat_id+(job.mode==='fast'?'/messages-fast':'/messages'),{content:job.query,actor_user_id:job.user_id},signal));
        if(!result.answer.trim())throw new Error('empty_answer');
        await recordMeta(job,result.answer,{mode:job.mode==='fast'?'fast':'normal',tier:'standard',model:RAIMO_ANSWER_MODEL,reused:false});
        return result;
      }
      await backend('POST','/chat-sessions/'+job.chat_id+'/messages-append',{role:'user',content:job.query},signal);
      // (1) 使用量の削減。スイッチ cost_saving が見える人の質問だけ。読めなければ今までどおり。
      let saving=false,withContext=false,videoFinder=false,namedLesson=false,lessonChoices=false,gluconLoan=false;
      // 本人（役割）は1回だけ引く。スイッチと融資情報の扱い（loan_policy）で共用する。
      let me:{id:string;email:string;role:string}|null|undefined;
      const whoAmI=async()=>{if(me===undefined){const u=await deps.member(job.user_id);me=u?{id:u.id,email:u.email,role:u.role}:null;}return me;};
      try{
        const flags=await deps.featureFlags!();const list=Array.isArray(flags)?flags:[];
        // オフ・全員公開のときは本人を引き直さない（会員情報の読み出しを増やさない）
        const allowed=async(name:string)=>{
          const flag=list.find((f:any)=>f.feature===name);
          if(!flag||!['owner','reviewers','admins','all'].includes(flag.stage))return false;
          if(flag.stage==='all')return true;
          const who=await whoAmI();
          return !!who&&featureAllowed(flag,who);
        };
        saving=await allowed('cost_saving');
        // 同じチャットの直前のやり取りを踏まえて探す・答える（スイッチ chat_context、2026-11-11）。
        withContext=await allowed('chat_context');
        // 「〇〇の講座動画を探して」でタイトルからも探し、回答の最初に講座一覧を出す（スイッチ video_finder、2026-11-27）。
        videoFinder=await allowed('video_finder');
        namedLesson=await allowed('named_lesson_summary');
        lessonChoices=await allowed('lesson_choices');
        // 「2026年11月のグルコンの融資情報を一覧にして」を運営の一覧と同じ列の表で答える（スイッチ glucon_loan_table、2026-12-09）。
        gluconLoan=await allowed('glucon_loan_table');
      }catch{saving=false;withContext=false;videoFinder=false;namedLesson=false;lessonChoices=false;gluconLoan=false;}
      if(lessonSourceId!==undefined&&!lessonChoices)throw new Error('lesson selection unavailable');
      // 融資情報1・2を外す・決まった答え（lib/loanForum.ts、12/9）。運営・松野さん（管理者の役割）だけ。役割が読めなければ今までどおり。
      let loanPolicy=LOAN_POLICY_STAGE==='all';
      if(!loanPolicy){try{loanPolicy=loanPolicyFor((await whoAmI())?.role);}catch{loanPolicy=false;}}
      let history:{question:string;answer:string}[]=[];
      if(withContext){
        try{
          const hq=new URLSearchParams({select:'query,result,created_at',user_id:'eq.'+job.user_id,chat_id:'eq.'+job.chat_id,status:'eq.done',id:'neq.'+job.id,order:'created_at.desc',limit:'2'});
          const rows=await rest('qa_answer_jobs?'+hq);
          history=(Array.isArray(rows)?rows:[]).reverse().map((r:any)=>({question:String(r?.query||'').slice(0,500),answer:String(r?.result?.answer||'').slice(0,1500)})).filter(t=>t.question);
        }catch{history=[];/* 読めなければ今までどおり（その質問だけで探す） */}
      }
      const deep=job.mode==='deep';
      // 前のやり取りを踏まえた答えは、同じ文面の質問でも中身が変わるので使い回さない・保存しない。
      // 融資情報を外した答えは、会員全員の使い回しと混ぜない（全員に広げた後は混ぜてよい）。
      // 講座を指定した要約（named_lesson_summary）は 12/11 に会員全員へ。スイッチが付いている人の質問を全部使い回しから外すと
      // 費用が増えるので、要約の依頼らしい質問だけ外す（それ以外は今までどおり使い回す）。答えそのものは下で保存しない。
      const reuse=saving&&!deep&&!history.length&&!(namedLesson&&mayBeNamedLessonRequest(job.query))&&!lessonChoices&&!gluconLoan&&(!loanPolicy||LOAN_POLICY_STAGE==='all');
      const key=reuse?await queryKey(job.query):'';
      if(reuse){
        try{
          const row=(await rest('qa_answer_cache?query_hash=eq.'+key+'&select=result,created_at,hits,tier&limit=1'))[0];
          if(row&&fresh(row)&&cacheable(String(row.result?.answer||''))){
            const reused=compactAnswerResult(row.result);
            await backend('POST','/chat-sessions/'+job.chat_id+'/messages-append',{role:'assistant',content:reused.answer},signal);
            rest('qa_answer_cache?query_hash=eq.'+key,{method:'PATCH',headers:{Prefer:'return=minimal'},body:JSON.stringify({hits:Number(row.hits||0)+1,last_hit_at:new Date().toISOString()})}).catch(()=>{});
            await recordMeta(job,reused.answer,{mode:'semantic',tier:row.tier==='lite'?'lite':'standard',model:String(row.result?.answerModel||''),reused:true});
            return {...reused,reused:true};
          }
        }catch{/* 使い回しが読めなくても答えは作る */}
      }
      const tier=saving&&!deep?answerTier(job.query):'standard';
      const response=await jobsRuntime.semantic(new Request(semanticUrl,{method:'POST',headers:{'Content-Type':'application/json','X-Gateway-Proof':c.gatewaySecret},body:JSON.stringify({query:job.query,session_id:job.chat_id,user_id:job.user_id,comment_limit:100,chunk_limit:50,openchat_limit:20,match_threshold:0.22,...(tier==='lite'?{answer_tier:'lite'}:{}),...(history.length?{history}:{}),...(withContext?{clarify:true}:{}),...(videoFinder?{video_finder:true}:{}),...(namedLesson?{named_lesson_summary:true}:{}),...(lessonChoices?{lesson_choices:true,lesson_source_id:lessonSourceId}:{}),...(gluconLoan?{glucon_loan_table:true}:{}),...(loanPolicy?{loan_policy:true}:{})}),signal}));
      const result=await response.json();
      if(!response.ok){if(signal.aborted)throw signal.reason;throw new UpstreamError(result?.code==='semantic_disabled'?'semantic_disabled':'operation_failed',503);}
      const answer=String(result.answer||'').trim();if(!answer)throw new Error('empty_answer');
      await backend('POST','/chat-sessions/'+job.chat_id+'/messages-append',{role:'assistant',content:answer},signal);
      const compact=compactAnswerResult(result);
      // 実際に答えたモデル（軽いモデルが使えず今のモデルに戻った場合もそちら）。古い意味検索は返さないので空＝不明。
      const answerModel=typeof result.answerModel==='string'?result.answerModel:'';
      await recordMeta(job,answer,{mode:deep?'deep':'semantic',tier,model:answerModel,reused:false});
      // 聞き返し（【確認】）は質問した人だけへの返事なので使い回さない。
      // 限定オプチャ（23番など）を使った答えは見てよい人だけのものなので、使い回しに保存しない（2026-11-18）。
      // 講座を指定した要約の答え（namedLessonSummary）は、講座の追加・字幕の直しで変わるので使い回しに保存しない（12/11）。
      if(reuse&&cacheable(answer)&&result.clarification!==true&&result.restrictedUsed!==true&&result.namedLessonSummary!==true){
        await rest('qa_answer_cache?on_conflict=query_hash',{method:'POST',headers:{Prefer:'resolution=merge-duplicates,return=minimal'},body:JSON.stringify({query_hash:key,query:job.query.slice(0,4000),result:{...compact,answerModel},tier,hits:0,created_at:new Date().toISOString(),last_hit_at:null})}).catch(()=>{});
      }
      return compact;
    }
  });
  return {deps, status, allow, backend};
}
