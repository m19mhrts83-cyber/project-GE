import type {AnswerActor} from './qaAnswerJobs.ts';
import {featuresFor, requireFeature, type FeatureFlag} from './featureFlags.ts';
import {loanPolicyFor} from './loanForum.ts';
import {parseFeedback, feedbackRow} from './answerFeedback.ts';
import {feedbackMetaColumns, type AnswerMeta} from './answerMeta.ts';
import {changeLogAdminFor,publicChangeLog} from './changeLog.ts';
import {PROMPT_LIBRARY_FEATURE,publicPromptLibrary} from './promptLibrary.ts';
import {PROMPT_LIBRARY_ENTRIES} from './promptLibraryData.ts';
import {findTroubledChats, summarizeSignals, SIGNAL_LABELS} from './conversationSignals.ts';
import {parseSourceClick, sourceClickRow, summarizeSourceClicks} from './sourceClicks.ts';
import {matchPending} from './rosterMatch.ts';
import {applicationKey,accessView,isStopped,jstDate,matchApplications,monthlyStats,STOPPED_MESSAGE,type ApplicationEntry,type AutoApproveInput} from './applicationAccess.ts';
import {registrationTrend,type RegistrationSource} from './registrationStats.ts';
import {parseThemeDecision, shapeRound, decisionRow, rebuildState, REBUILD_DAILY_LIMIT} from './rankingThemes.ts';
import {shapeOpenchatRound} from './openchatRanking.ts';
// Shared gateway: the production adapter supplies persistent sessions and live membership checks.
type Member = { id: string; email: string; role: string; status: string; authVersion: string; name?: string; member_no?: string; prefecture?: string };
type Session = { uid: string; authVersion: string; expires: number };
export type GatewayDependencies = {
  origin: string;
  authenticate(email: string, password: string): Promise<Member | null>;
  member(id: string): Promise<Member | null>;
  sessions: { get(token: string): Promise<Session | null>; put(token: string, value: Session): Promise<void>; delete(token: string): Promise<void> };
  allowLogin(email: string): Promise<boolean>;
  chatOwner(id: string): Promise<string | null>;
  forward(method: string, path: string, input: Record<string, unknown>): Promise<unknown>;
  attachmentSession(uid: string, parentSession: string): Promise<unknown>;
  jobs?: {start(actor:AnswerActor,chatId:string,input:Record<string,unknown>):Promise<unknown>;get(actor:AnswerActor,chatId:string,id:string):Promise<unknown>};
  referenceEvents?(userId:string,chatId:string):Promise<unknown>;
  referenceMetadata?(): Promise<unknown>;
  // 根拠の「本文を見る」用: コメントを comment_id で数件だけ取る（全件26,000件を読まずに済むように。2026-11-19）
  commentsByIds?(ids: string[]): Promise<unknown[]>;
  // オプチャ一覧・検索（AI を使わない）。本人は gateway が確かめた user_id で渡す。
  openchatSearch?(userId: string, input: Record<string, unknown>): Promise<unknown>;
  // 分析・字幕取込・検索記録の窓口を、会員に配らない証明で呼ぶ（行き先は adapter が決め打ち）。
  serverFunction?(name: 'qa-analytics' | 'srt-ingest' | 'qa-search-log', input: Record<string, unknown>): Promise<{status: number; body: unknown}>;
  publicAction?(path: string, input: Record<string, unknown>): Promise<unknown>;
  // 段階公開スイッチ（lib/featureFlags.ts）。未設定なら全機能オフ。
  featureFlags?(): Promise<FeatureFlag[]>;
  // (3) 名簿のハッシュと、最後に同期した時刻・件数。
  roster?: { has(hashes:string[]): Promise<Set<string>>; meta(): Promise<{synced_at?:string;row_count?:number}> };
  // 申込シート（案A、12/9）の照合結果。キーは lib/applicationAccess.ts の applicationKey（会員番号＋メール）。
  application?: {
    entries(keys: string[]): Promise<Map<string, ApplicationEntry>>;
    stats(): Promise<{ rows: ApplicationEntry[]; meta: { synced_at?: string | null; row_count?: number | null } | null; auto?: AutoApproveInput | null }>;
  };
  // 登録人数の推移（lib/registrationStats.ts）。指定した日（JST）からの件数の記録。
  registrationDaily?(sinceDay: string): Promise<RegistrationSource>;
  saveFeedback?(row: Record<string, unknown>): Promise<void>;
  answerMeta?(userId: string, chatId: string, answer: string): Promise<AnswerMeta | null>;
  listChangeLog?(opts?:{admin:boolean}): Promise<unknown[]>;
  // プロンプト集の中身（テストで差し替える用。無ければ lib/promptLibraryData.ts）
  promptLibrary?(): Promise<unknown>;
  listFeedback?(): Promise<unknown[]>;
  saveSourceClick?(row: Record<string, unknown>): Promise<void>;
  listSourceClicks?(): Promise<unknown[]>;
  // うまくいかなかった可能性のある会話（スイッチ conversation_signals）。直近30日の質問の記録。
  listRecentJobs?(): Promise<unknown[]>;
  // (4) 質問ランキング＋講座テーマ案（qa_theme_rounds / qa_theme_decisions）。
  themeRounds?(limit: number): Promise<unknown[]>;
  // (4) の拡張: LINEオープンチャットの質問ランキング（qa_openchat_rankings）。11/16
  openchatRankings?(limit: number): Promise<unknown[]>;
  themeDecisions?(roundIds: string[]): Promise<unknown[]>;
  saveThemeDecision?(row: Record<string, unknown>): Promise<void>;
  // 画面からランキングを作り直す（2026-11-23）。依頼の記録（新しい順）と、Actions の起動。
  rebuildRequests?(limit: number): Promise<unknown[]>;
  requestRankingRebuild?(userId: string): Promise<{ ok: boolean; error?: string }>;
  now?: () => number;
};
const approved = (u: Member | null): u is Member => !!u && u.status === 'approved' && ['user', 'admin', 'master_admin'].includes(u.role) && !!u.authVersion;
// 画面から受け取る項目は名前を決めて拾う（鍵・本人・役割などを素通ししない）。
const str = (v: unknown, max: number) => typeof v === 'string' ? v.slice(0, max) : undefined;
const num = (v: unknown, min: number, max: number) => { const n = Number(v); return v == null || v === '' || !Number.isFinite(n) ? undefined : Math.max(min, Math.min(max, Math.floor(n))); };
const pick = (o: Record<string, unknown>) => Object.fromEntries(Object.entries(o).filter(([, v]) => v !== undefined));
const SRT_INGEST_MAX_CHARS = 1_600_000;
const publicUser = (u: Member) => ({ id: u.id, email: u.email, role: u.role, status: u.status, ...(u.name !== undefined ? {name:u.name}:{}), ...(u.member_no !== undefined ? {member_no:u.member_no}:{}), ...(u.prefecture !== undefined ? {prefecture:u.prefecture}:{}) });
// Only explicitly reviewed operations may pass; all other legacy routes stay closed.
function permission(method: string, path: string): 'member' | 'staff' | 'master' | 'chat' | 'own-list' | null {
  if (method === 'POST' && path === '/comments-page') return 'member';
  if (method === 'GET' && ['/comments', '/knowledge-chunks', '/knowledge-sources', '/suggested-questions'].includes(path)) return 'member';
  if (method === 'GET' && ['/admin/users', '/admin/users/pending'].includes(path)) return 'staff';
  // 新規登録の承認・却下は管理者もできる（2026-11-20 松野さん: 社員アカウントの承認は管理者（運営の担当の方と今村さん）にお願い。
  // 画面も管理者に承認ボタンを出しており、master 限定だと 403 になっていた）。権限の変更・移譲はマスターのまま
  if (method === 'PUT' && /^\/admin\/users\/[a-zA-Z0-9_-]+\/(approve|reject)$/.test(path)) return 'staff';
  if (method === 'POST' && path === '/chat-sessions') return 'member';
  if ((method === 'POST' && path === '/suggested-questions') || (method === 'PUT' && /^\/suggested-questions\/[a-zA-Z0-9_-]+\/increment$/.test(path))) return 'member';
  if ((method === 'GET' && ['/admin/members','/admin/role-requests/pending'].includes(path)) ||
      (method === 'POST' && /^\/admin\/(members(?:\/update)?|comments(?:\/update-(category|content|posted-at)|\/[a-zA-Z0-9_-]+\/delete)?|knowledge-sources(?:\/update)?|knowledge-chunks(?:\/delete-by-source)?|users\/[a-zA-Z0-9_-]+\/role-requests)$/.test(path))) return 'staff';
  if(method==='GET' && path==='/admin/master-transfer/pending')return 'master';
  if ((method === 'POST' && /^\/admin\/users\/[a-zA-Z0-9_-]+\/set-role$/.test(path)) ||
      (method === 'PUT' && /^\/admin\/(users\/[a-zA-Z0-9_-]+\/withdraw|role-requests\/[a-zA-Z0-9_-]+\/(approve|reject))$/.test(path)) ||
      (method === 'POST' && ['/admin/master-transfer/start','/admin/master-transfer/cancel'].includes(path))) return 'master';
  if (method === 'POST' && ['/admin/master-transfer/validate','/admin/master-transfer/accept'].includes(path)) return 'staff';
  if (method === 'POST' && ['/notify/approval','/notify/rejection'].includes(path)) return 'staff';
  if (method === 'POST' && path === '/notify/master-transfer') return 'master';
  if (method === 'GET' && /^\/users\/[a-zA-Z0-9_-]+\/chat-sessions$/.test(path)) return 'own-list';
  if ((method === 'GET' && /^\/chat-sessions\/[a-zA-Z0-9_-]+$/.test(path)) ||
      (method === 'PUT' && /^\/chat-sessions\/[a-zA-Z0-9_-]+\/touch$/.test(path)) ||
      (method === 'POST' && /^\/chat-sessions\/[a-zA-Z0-9_-]+\/messages(?:-append|-fast|-semantic|-semantic-fast)?$/.test(path))) return 'chat';
  return null;
}
// Deny-by-default user projection rather than recursive deletion of a few field names.
function safeUsers(result: unknown): unknown {
  const safe = (u: any) => publicUser(u);
  const r = result as any;
  if (!r || !Array.isArray(r.users)) throw new Error('invalid_users_response');
  return { users: r.users.map(safe) };
}
function stripPrivate(value: unknown): unknown {
  if(Array.isArray(value))return value.map(stripPrivate);
  if(value && typeof value==='object')return Object.fromEntries(Object.entries(value).filter(([k])=>!['password','password_hash','reset_token','reset_expires_at','authVersion','auth_version','secret','__gateway_secret'].includes(k)).map(([k,v])=>[k,stripPrivate(v)]));
  return value;
}
export function createRaimoAuthGateway(d: GatewayDependencies) {
  const now = d.now || Date.now;
  // 申込シートで退会・滞納になり、翌月1日を過ぎた一般会員か（案A、12/9）。管理者・運営は止めない。
  // シートに無い人（既存の利用者）は止めない。読めないときも止めない（DB の一時的な不調で全員を締め出さない）。
  const stopped = async (u: Member): Promise<boolean> => {
    if (!d.application || u.role !== 'user') return false;
    try {
      const key = await applicationKey(u.member_no, u.email);
      return isStopped((await d.application.entries([key])).get(key), now());
    } catch { return false; }
  };
  // 管理画面の一覧に「申込シート」欄を足す（シートの文言・停止の始まる日）。読めなければ欄なしで一覧は出す。
  const withApplication = async (result: any) => {
    if (!d.application || !Array.isArray(result?.users)) return result;
    try {
      const keys = await Promise.all(result.users.map((u: any) => applicationKey(u.member_no, u.email)));
      const found = await d.application.entries([...new Set(keys)]);
      return { ...result, users: result.users.map((u: any, i: number) => ({ ...u, application: accessView(found.get(keys[i]), now()) })) };
    } catch { return result; }
  };
  return async (req: Request): Promise<Response> => {
    const origin = req.headers.get('origin');
    const headers = { 'Content-Type': 'application/json', 'Cache-Control': 'no-store', 'Vary': 'Origin',
      ...(origin === d.origin ? { 'Access-Control-Allow-Origin': d.origin, 'Access-Control-Allow-Headers': 'authorization, content-type', 'Access-Control-Allow-Methods': 'GET, POST, PUT, OPTIONS' } : {}) };
    const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status, headers });
    if (origin && origin !== d.origin) return json({ error: 'forbidden_origin' }, 403);
    if (req.method === 'OPTIONS') return new Response(null, { status: 204, headers });
    try {
      const url = new URL(req.url), path = url.pathname;
      // Keep paths canonical; no query-based credentials, actors or alternate route syntax.
      if (url.search || /%|\/\//.test(path)) return json({ error: 'invalid_request' }, 400);
      const text = await req.text();
      // 字幕取込（運営）だけは SRT 本文を受けるので大きめ。中で管理者かを確かめる。
      if (text.length > (req.method === 'POST' && path === '/admin/srt-ingest' ? SRT_INGEST_MAX_CHARS : 65536)) return json({ error: 'request_too_large' }, 413);
      let input: Record<string, unknown> = {};
      if (text) {
        try { input = JSON.parse(text); } catch { return json({ error: 'invalid_request' }, 400); }
        if (!input || typeof input !== 'object' || Array.isArray(input)) return json({ error: 'invalid_request' }, 400);
      }
      const publicPaths=['/auth/register','/auth/reregister','/auth/register-roster','/auth/reregister-roster','/auth/reset-password/check','/auth/forgot-password/issue','/auth/forgot-password/validate','/auth/reset-password','/notify/registration','/notify/password-reset'];
      if(req.method==='POST' && publicPaths.includes(path) && d.publicAction) return json(await d.publicAction(path,input));
      if (req.method === 'POST' && path === '/auth/login') {
        const email = String(input.email || '').trim().toLowerCase();
        const password = String(input.password_hash || '');
        if (!email || !password || email.length > 320 || password.length > 1024) return json({ error: 'invalid_credentials' }, 401);
        if (!await d.allowLogin(email)) return json({ error: 'try_later' }, 429);
        const user = await d.authenticate(email, password);
        if (!approved(user)) return json({ error: 'invalid_credentials' }, 401);
        if (await stopped(user)) return json({ error: 'membership_stopped', errorCode: 'membership_stopped', errorMessage: STOPPED_MESSAGE }, 403);
        const token = Array.from(crypto.getRandomValues(new Uint8Array(32)), b => b.toString(16).padStart(2, '0')).join('');
        await d.sessions.put(token, { uid: user.id, authVersion: user.authVersion, expires: now() + 28800000 });
        return json({ user: publicUser(user), auth_token: token, expires_in: 28800 });
      }
      const authorization = req.headers.get('authorization') || '';
      const token = /^Bearer ([0-9a-f]{64})$/.exec(authorization)?.[1];
      const session = token ? await d.sessions.get(token) : null;
      if (!session || session.expires <= now()) return json({ error: 'login_required' }, 401);
      if (path === '/auth/logout' && req.method === 'POST') {
        await d.sessions.delete(token!); return json({ ok: true });
      }
      const user = await d.member(session.uid);
      if (!approved(user) || user.id !== session.uid || user.authVersion !== session.authVersion) return json({ error: 'membership_required' }, 403);
      if (await stopped(user)) return json({ error: 'membership_stopped', errorCode: 'membership_stopped', errorMessage: STOPPED_MESSAGE }, 403);
      const historyRefs=/^\/chat-sessions\/([a-zA-Z0-9_-]+)\/reference-events$/.exec(path);
      if(historyRefs&&req.method==='GET'&&d.referenceEvents){
        if(await d.chatOwner(historyRefs[1])!==user.id)return json({error:'forbidden'},403);
        return json(stripPrivate(await d.referenceEvents(user.id,historyRefs[1])));
      }
      const answerJob=/^\/chat-sessions\/([a-zA-Z0-9_-]+)\/answer-jobs(?:\/([0-9a-f-]+))?$/.exec(path);
      if(answerJob && d.jobs){
        if(await d.chatOwner(answerJob[1])!==user.id)return json({error:'forbidden'},403);
        const raw=new Uint8Array(await crypto.subtle.digest('SHA-256',new TextEncoder().encode(token!)));
        const actor={id:user.id,authVersion:user.authVersion,sessionRef:Array.from(raw,b=>b.toString(16).padStart(2,'0')).join('')};
        if(req.method==='POST'&&!answerJob[2]&&input.lesson_source_id!==undefined){
          const flags=await d.featureFlags?.();
          requireFeature(Array.isArray(flags)?flags:[],'lesson_choices',user);
        }
        if(req.method==='POST'&&!answerJob[2])return json(stripPrivate(await d.jobs.start(actor,answerJob[1],input)),202);
        if(req.method==='GET'&&answerJob[2])return json(stripPrivate(await d.jobs.get(actor,answerJob[1],answerJob[2])));
        return json({error:'invalid_answer_request'},400);
      }
      // 本人に見えている改善機能だけを返す。読めなければ全部オフ（今の画面のまま）。
      if(path==='/features' && req.method==='GET'){
        let flags:FeatureFlag[]=[];
        try{flags=d.featureFlags?await d.featureFlags():[];}catch{flags=[];}
        const out=featuresFor(Array.isArray(flags)?flags:[],{id:user.id,email:user.email,role:user.role});
        // 注意書き・チャットの根拠から融資情報1・2を外す（lib/loanForum.ts の LOAN_POLICY_STAGE）。DB のスイッチ表ではなく役割で決める（12/9）。
        if(loanPolicyFor(user.role))out.features.loan_policy={members:true};
        return json(out);
      }
      // 改善履歴。スイッチ change_log が見える人だけ（11/11）。
      // 12/11: 管理者向けの行は管理者（役割はサーバーが会員情報から決める）だけ。会員には DB でも返事でも絞る。
      if(path==='/change-log' && req.method==='GET'){
        let flags:FeatureFlag[]=[];
        try{flags=d.featureFlags?await d.featureFlags():[];}catch{flags=[];}
        requireFeature(Array.isArray(flags)?flags:[],'change_log',{id:user.id,email:user.email,role:user.role});
        if(!d.listChangeLog)return json({error:'feature_not_available'},404);
        const admin=changeLogAdminFor(user.role);
        return json({entries:publicChangeLog(await d.listChangeLog({admin}) as any[],{admin})});
      }
      // プロンプト集（12/21）。スイッチ prompt_library が見える人だけ（最初は松野さんだけ）。中身は lib/promptLibraryData.ts。AI は呼ばない。
      if(path==='/prompt-library' && req.method==='GET'){
        let flags:FeatureFlag[]=[];
        try{flags=d.featureFlags?await d.featureFlags():[];}catch{flags=[];}
        requireFeature(Array.isArray(flags)?flags:[],PROMPT_LIBRARY_FEATURE,{id:user.id,email:user.email,role:user.role});
        return json({entries:publicPromptLibrary(d.promptLibrary?await d.promptLibrary():PROMPT_LIBRARY_ENTRIES)});
      }
      // (2) 回答の評価。スイッチで見えない人には「無い」と同じ 404。本文はサーバーが本人のチャットから引く。
      if(path==='/answer-feedback' && req.method==='POST'){
        let flags:FeatureFlag[]=[];
        try{flags=d.featureFlags?await d.featureFlags():[];}catch{flags=[];}
        requireFeature(Array.isArray(flags)?flags:[],'answer_feedback',{id:user.id,email:user.email,role:user.role});
        if(!d.saveFeedback)return json({error:'feature_not_available'},404);
        const f=parseFeedback(input);
        if(await d.chatOwner(f.chat_id)!==user.id)return json({error:'forbidden'},403);
        const chat=await d.forward('GET','/chat-sessions/'+f.chat_id,{actor_user_id:user.id}) as {messages?:unknown};
        const msgs=Array.isArray(chat?.messages)?chat.messages as {id?:unknown;content?:unknown}[]:[];
        const row=feedbackRow(user.id,f,msgs);
        // どのAIで作った答えか（11/11）。引けなければ空のまま保存する。
        let meta:AnswerMeta|null=null;
        try{meta=d.answerMeta?await d.answerMeta(user.id,f.chat_id,String(msgs.find(m=>String(m?.id??'')===f.message_id)?.content??'')):null;}catch{meta=null;}
        await d.saveFeedback({...row,...feedbackMetaColumns(meta)});
        return json({ok:true});
      }
      // (2) 判断ログの補足: 答えの根拠を開いたら記録する。スイッチ answer_feedback と同じ人だけ。
      if(path==='/answer-source-click' && req.method==='POST'){
        let flags:FeatureFlag[]=[];
        try{flags=d.featureFlags?await d.featureFlags():[];}catch{flags=[];}
        requireFeature(Array.isArray(flags)?flags:[],'answer_feedback',{id:user.id,email:user.email,role:user.role});
        if(!d.saveSourceClick)return json({error:'feature_not_available'},404);
        const s=parseSourceClick(input);
        if(await d.chatOwner(s.chat_id)!==user.id)return json({error:'forbidden'},403);
        const chat=await d.forward('GET','/chat-sessions/'+s.chat_id,{actor_user_id:user.id}) as {messages?:unknown};
        await d.saveSourceClick(sourceClickRow(user.id,s,Array.isArray(chat?.messages)?chat.messages:[]));
        return json({ok:true});
      }
      // (2) 評価の一覧（運営分析）。管理者で、かつスイッチで見える人だけ。会員の名前・IDは返さない。
      // (3) 承認待ちの人を名簿と照合。管理者で、かつスイッチ auto_approval で見える人だけ。名簿の中身は返さない。
      if(path==='/admin/users/pending/roster-match' && req.method==='POST'){
        let flags:FeatureFlag[]=[];
        try{flags=d.featureFlags?await d.featureFlags():[];}catch{flags=[];}
        requireFeature(Array.isArray(flags)?flags:[],'auto_approval',{id:user.id,email:user.email,role:user.role});
        if(!['admin','master_admin'].includes(user.role))return json({error:'forbidden'},403);
        if(!d.roster)return json({error:'feature_not_available'},404);
        const roster=d.roster;
        const [pending,meta]=await Promise.all([d.forward('GET','/admin/users/pending',{actor_user_id:user.id,actor_email:user.email}) as Promise<any>,roster.meta()]);
        const users=Array.isArray(pending?.users)?pending.users.map((u:any)=>({id:String(u.id),member_no:u.member_no,name:u.name})):[];
        return json({matches:await matchPending(users,h=>roster.has(h)),roster_count:meta.row_count??null,synced_at:meta.synced_at??null});
      }
      // 承認待ちの人を申込シートと照合（案A、12/9）。管理者だけ。シートの中身は返さない。
      if(path==='/admin/users/pending/application-match' && req.method==='POST'){
        if(!['admin','master_admin'].includes(user.role))return json({error:'forbidden'},403);
        if(!d.application)return json({error:'feature_not_available'},404);
        const app=d.application;
        const [pending,st]=await Promise.all([d.forward('GET','/admin/users/pending',{actor_user_id:user.id,actor_email:user.email}) as Promise<any>,app.stats()]);
        const users=Array.isArray(pending?.users)?pending.users.map((u:any)=>({id:String(u.id),member_no:u.member_no,email:u.email})):[];
        return json({matches:await matchApplications(users,k=>app.entries(k)),row_count:st.meta?.row_count??null,synced_at:st.meta?.synced_at??null});
      }
      // 月初の確認: 先月の申込件数・有効件数・停止件数（案A、12/9）。管理者だけ。件数だけ返す。
      if(path==='/admin/application-stats' && req.method==='GET'){
        if(!['admin','master_admin'].includes(user.role))return json({error:'forbidden'},403);
        if(!d.application)return json({error:'feature_not_available'},404);
        const st=await d.application.stats();
        return json(monthlyStats(st.rows,st.meta,now(),st.auto));
      }
      // 登録人数の推移（12/27）。管理者だけ。件数だけ返す（名前・メール・番号・ID は返さない）。
      if(path==='/admin/registration-stats' && req.method==='GET'){
        if(!['admin','master_admin'].includes(user.role))return json({error:'forbidden'},403);
        if(!d.registrationDaily)return json({error:'feature_not_available'},404);
        const actor={actor_user_id:user.id,actor_email:user.email},days=30;
        const [ok,waiting,source]=await Promise.all([d.forward('GET','/admin/users',actor) as Promise<any>,d.forward('GET','/admin/users/pending',actor) as Promise<any>,
          d.registrationDaily(jstDate(now()-(days-1)*86400000)).catch(()=>null)]);
        if(!Array.isArray(ok?.users)||!Array.isArray(waiting?.users))throw new Error('invalid_user_list');
        const members=(await withApplication(ok)).users.map((u:any)=>({role:u.role,created_at:u.created_at,stopped:u.role==='user'&&!!u.application?.stopped}));
        return json(registrationTrend(members,waiting.users.map((u:any)=>({created_at:u.created_at})),source,now(),days));
      }
      // (4) 質問ランキング＋講座テーマ案（運営分析）。管理者で、かつスイッチ ranking_themes で見える人だけ。
      if((path==='/admin/ranking-themes/list'||path==='/admin/ranking-themes/decide'||path==='/admin/ranking-themes/rebuild') && req.method==='POST'){
        let flags:FeatureFlag[]=[];
        try{flags=d.featureFlags?await d.featureFlags():[];}catch{flags=[];}
        requireFeature(Array.isArray(flags)?flags:[],'ranking_themes',{id:user.id,email:user.email,role:user.role});
        if(!['admin','master_admin'].includes(user.role))return json({error:'forbidden'},403);
        if(!d.themeRounds||!d.themeDecisions||!d.saveThemeDecision)return json({error:'feature_not_available'},404);
        if(path==='/admin/ranking-themes/decide'){
          const t=parseThemeDecision(input);
          const round=(await d.themeRounds(10) as any[]).find(r=>r&&r.id===t.round_id);
          if(!round||!(Array.isArray(round.themes)?round.themes:[]).some((x:any)=>String(x?.id)===t.theme_id))return json({error:'invalid_request'},400);
          await d.saveThemeDecision(decisionRow(user.id,t));
          return json({ok:true});
        }
        // 画面から作り直す（2026-11-23 松野さん）。作成中・1日の上限は受け付けない。押した人の名前を返す（IDは返さない）。
        const rebuildInfo=async(latestAt:unknown)=>{
          if(!d.rebuildRequests||!d.requestRankingRebuild)return null;
          let reqs:any[]=[];try{reqs=await d.rebuildRequests(20) as any[];}catch{reqs=[];}
          const st=rebuildState(reqs,latestAt,d.now?d.now():Date.now());
          let by:string|null=null;
          if(st.last_requested_by){try{const m=await d.member(st.last_requested_by);by=m&&typeof m.name==='string'&&m.name?m.name:null;}catch{by=null;}}
          return {state:st.state,last_requested_at:st.last_requested_at,last_requested_by_name:by,maybe_failed:st.maybe_failed,daily_limit:REBUILD_DAILY_LIMIT};
        };
        if(path==='/admin/ranking-themes/rebuild'){
          if(!d.rebuildRequests||!d.requestRankingRebuild)return json({error:'feature_not_available'},404);
          const latest=(await d.themeRounds(1) as any[])[0];
          const before=await rebuildInfo(latest?.created_at);
          if(before&&before.state!=='idle')return json({error:before.state==='running'?'in_progress':'daily_limit',rebuild:before},409);
          const r=await d.requestRankingRebuild(String(user.id));
          if(!r.ok)return json({error:r.error==='not_configured'?'not_configured':'dispatch_failed'},503);
          return json({ok:true,rebuild:await rebuildInfo(latest?.created_at)});
        }
        const rounds=(await d.themeRounds(10) as any[]).filter(r=>r&&typeof r.id==='string');
        const decisions=rounds.length?await d.themeDecisions(rounds.map(r=>r.id)) as any[]:[];
        return json({latest:rounds[0]?shapeRound(rounds[0],decisions):null,rebuild:await rebuildInfo(rounds[0]?.created_at),
          history:rounds.slice(1).map(r=>{const s=shapeRound(r,decisions);return {id:s.id,created_at:s.created_at,themes:s.themes.map((x:any)=>({id:x.id,title:x.title,decision:x.decision}))};})});
      }
      // (4) の拡張: LINEオープンチャットの質問ランキング（運営分析）。管理者で、かつスイッチ openchat_ranking で見える人だけ。11/16
      if(path==='/admin/openchat-ranking/list' && req.method==='POST'){
        let flags:FeatureFlag[]=[];
        try{flags=d.featureFlags?await d.featureFlags():[];}catch{flags=[];}
        requireFeature(Array.isArray(flags)?flags:[],'openchat_ranking',{id:user.id,email:user.email,role:user.role});
        if(!['admin','master_admin'].includes(user.role))return json({error:'forbidden'},403);
        if(!d.openchatRankings)return json({error:'feature_not_available'},404);
        const rounds=(await d.openchatRankings(1) as any[]).filter(r=>r&&typeof r.id==='string');
        return json({latest:rounds[0]?shapeOpenchatRound(rounds[0]):null});
      }
      if(path==='/admin/answer-feedback/list' && req.method==='POST'){
        let flags:FeatureFlag[]=[];
        try{flags=d.featureFlags?await d.featureFlags():[];}catch{flags=[];}
        requireFeature(Array.isArray(flags)?flags:[],'answer_feedback',{id:user.id,email:user.email,role:user.role});
        if(!['admin','master_admin'].includes(user.role))return json({error:'forbidden'},403);
        if(!d.listFeedback)return json({error:'feature_not_available'},404);
        let clicks:unknown[]=[];
        try{clicks=d.listSourceClicks?await d.listSourceClicks():[];}catch{clicks=[];}
        const sc=summarizeSourceClicks(Array.isArray(clicks)?clicks as any[]:[]);
        const raw=await d.listFeedback() as any[];
        // 誰の評価かを出す（2026-11-22 松野さん「匿名でなくてよい、名前が分かるように」）。ID は返さず、名前と会員番号だけ。
        const people=new Map<string,{name?:unknown;member_no?:unknown}>();
        await Promise.all([...new Set(raw.map(r=>String(r?.user_id||'')).filter(Boolean))].map(async id=>{try{const m=await d.member(id);if(m)people.set(id,{name:m.name,member_no:m.member_no});}catch{/* 名前が引けなくても一覧は出す */}}));
        const rows=raw.map((r:any)=>({member:people.get(String(r?.user_id||''))||null,rating:r.rating,reasons:Array.isArray(r.reasons)?r.reasons:[],comment:r.comment,question:r.question,answer:String(r.answer||'').slice(0,400),updated_at:r.updated_at,
          answer_mode:r.answer_mode??null,answer_tier:r.answer_tier??null,answer_model:r.answer_model??null,answer_reused:r.answer_reused??null,
          sources:(sc.byMessage.get(String(r.chat_id??'')+'/'+String(r.message_id??''))||[]).map(x=>({kind:x.kind,title:x.title,label:x.label}))}));
        return json({feedback:rows,sources_top:sc.top,source_clicks:Array.isArray(clicks)?clicks.length:0});
      }
      // うまくいかなかった可能性のある会話。評価が無くても操作の記録から拾う（AIは使わない）。2026-11-11
      if(path==='/admin/conversation-signals/list' && req.method==='POST'){
        let flags:FeatureFlag[]=[];
        try{flags=d.featureFlags?await d.featureFlags():[];}catch{flags=[];}
        requireFeature(Array.isArray(flags)?flags:[],'conversation_signals',{id:user.id,email:user.email,role:user.role});
        if(!['admin','master_admin'].includes(user.role))return json({error:'forbidden'},403);
        if(!d.listRecentJobs)return json({error:'feature_not_available'},404);
        const safe=async(f?:()=>Promise<unknown[]>)=>{try{const r=f?await f():[];return Array.isArray(r)?r as any[]:[];}catch{return [];}};
        const [jobs,clicks,feedback]=await Promise.all([d.listRecentJobs(),safe(d.listSourceClicks),safe(d.listFeedback)]);
        const all=findTroubledChats(Array.isArray(jobs)?jobs as any[]:[],clicks,feedback,100000);
        const top=all.slice(0,50);
        const people=new Map<string,{name?:unknown;member_no?:unknown}>();
        await Promise.all([...new Set(top.map(c=>c.user_id))].map(async id=>{try{const m=await d.member(id);if(m)people.set(id,{name:m.name,member_no:m.member_no});}catch{/* 名前が引けなくても一覧は出す */}}));
        return json({labels:SIGNAL_LABELS,counts:summarizeSignals(all),total_chats:new Set((Array.isArray(jobs)?jobs as any[]:[]).map(j=>j?.chat_id)).size,flagged:all.length,
          chats:top.map(c=>({...c,member:people.get(c.user_id)||null}))});
      }
      if(path==='/reference-metadata' && req.method==='GET' && d.referenceMetadata)return json(await d.referenceMetadata());
      if(path==='/comments-by-id' && req.method==='POST' && d.commentsByIds){
        const ids=Array.isArray(input.ids)?input.ids.map((x:unknown)=>String(x??'').trim()):[];
        if(!ids.length||ids.length>20||ids.some((x:string)=>!/^[A-Za-z0-9_.:-]{1,100}$/.test(x)))return json({error:'invalid_request'},400);
        return json({comments:await d.commentsByIds([...new Set(ids)] as string[])});
      }
      // 意味検索の鍵は画面に渡さない（/semantic-search-config は廃止）。オプチャ一覧は gateway が本人を付けて中継する。
      if(path==='/openchat-search' && req.method==='POST' && d.openchatSearch){
        const threadNo=num(input.thread_no,1,100000);
        return json(stripPrivate(await d.openchatSearch(user.id,pick({query:str(input.query,2000)??'',chat_title:str(input.chat_title,200),openchat_id:str(input.openchat_id,100),
          thread_no:threadNo,with_threads:input.with_threads===true||undefined,only_attachments:input.only_attachments===true||undefined,openchat_limit:num(input.openchat_limit,1,200)}))));
      }
      const relay=async(name:'qa-analytics'|'srt-ingest'|'qa-search-log',body:Record<string,unknown>)=>{
        const r=await d.serverFunction!(name,body);
        const status=[200,400,404,413].includes(r.status)?r.status:503;
        return json(stripPrivate(status===503?{errorMessage:'service_unavailable'}:r.body),status);
      };
      // 検索の記録。本人・チャットは gateway が確かめた値だけを付ける。
      if(path==='/qa-search-log' && req.method==='POST' && d.serverFunction){
        const chat=str(input.session_id,100);
        const sessionId=chat&&/^[a-zA-Z0-9_-]+$/.test(chat)&&await d.chatOwner(chat)===user.id?chat:null;
        const hits=input.hits&&typeof input.hits==='object'&&!Array.isArray(input.hits)?input.hits:undefined;
        const meta=input.meta&&typeof input.meta==='object'&&!Array.isArray(input.meta)?input.meta:undefined;
        return relay('qa-search-log',pick({search_mode:str(input.search_mode,20),query_text:str(input.query_text??input.query,2000),session_id:sessionId,user_id:user.id,
          comment_hit_count:num(input.comment_hit_count,0,1e6),chunk_hit_count:num(input.chunk_hit_count,0,1e6),used_sources:input.used_sources??undefined,meta,
          result_status:str(input.result_status,20),error_message:str(input.error_message,500),hits,term_count:num(input.term_count,0,1000),has_or:input.has_or===true||undefined}));
      }
      // 運営分析・字幕取込は管理者だけ。会員の画面には鍵を持たせない。
      if((path==='/admin/qa-analytics'||path==='/admin/srt-ingest') && req.method==='POST' && d.serverFunction){
        if(!['admin','master_admin'].includes(user.role))return json({error:'forbidden'},403);
        if(path==='/admin/qa-analytics')return relay('qa-analytics',pick({days:num(input.days,1,365),since:str(input.since,10),until:str(input.until,10)}));
        return relay('srt-ingest',pick({title:str(input.title,500),video_id:str(input.video_id,200),video_url:str(input.video_url,2000),instructor:str(input.instructor,200),
          srt_text:str(input.srt_text,SRT_INGEST_MAX_CHARS),skip_embed:input.skip_embed===true||undefined}));
      }
      if (path === '/auth/attachment-session' && req.method === 'POST') {
        // Identity comes solely from the verified session; input password/user/role ignored.
        const digest = new Uint8Array(await crypto.subtle.digest('SHA-256', new TextEncoder().encode(token!)));
        const parentSession = Array.from(digest, b => b.toString(16).padStart(2, '0')).join('');
        return json(await d.attachmentSession(user.id, parentSession));
      }
      const level = permission(req.method, path);
      if (!level) return json({ error: 'route_not_reviewed' }, 403);
      if ((level === 'staff' && !['admin', 'master_admin'].includes(user.role)) ||
          (level === 'master' && user.role !== 'master_admin')) return json({ error: 'forbidden' }, 403);
      if (level === 'own-list' && path.split('/')[2] !== user.id) return json({ error: 'forbidden' }, 403);
      if (level === 'chat' && await d.chatOwner(path.split('/')[2]) !== user.id) return json({ error: 'forbidden' }, 403);
      // Never forward browser-supplied credentials, internal secrets or actor identity.
      if (path.endsWith('/set-role') && !['user','admin'].includes(String(input.role))) return json({error:'invalid_role'},400);
      if (/^\/admin\/role-requests\/[^/]+\/approve$/.test(path) && !['user','admin'].includes(String(input.new_role))) return json({error:'invalid_role'},400);
      // A chat message's speaker is not the user's membership/administrative role.
      const appendMessage=req.method==='POST' && /^\/chat-sessions\/[a-zA-Z0-9_-]+\/messages-append$/.test(path);
      if(appendMessage && !['user','assistant'].includes(input.role as string))return json({error:'invalid_message_role'},400);
      const forwarded = { ...input };
      for (const key of ['actor_user_id', 'user_id', 'role', 'status', 'secret', '__gateway_secret', 'password_hash', 'auth_token']) delete forwarded[key];
      if(path.endsWith('/set-role') || appendMessage)forwarded.role=input.role;
      forwarded.actor_user_id = user.id;
      if(path.startsWith('/admin/'))forwarded.actor_email = user.email;
      if(path==='/admin/master-transfer/start')forwarded.from_email=user.email;
      if (path === '/chat-sessions') forwarded.user_id = user.id;
      // 検索タブの一覧には融資情報1・2も出す（12/10 運営「一旦はAで」）。画面からの申告は通さない。
      delete forwarded.loan_policy;
      const result = await d.forward(req.method, path, forwarded);
      return json(req.method === 'GET' && ['/admin/users','/admin/users/pending'].includes(path) ? await withApplication(safeUsers(result)) : stripPrivate(result));
    } catch (err) {
      const e=err as {code?:string;status?:number};
      if(e && ['feature_not_available','invalid_feedback','invalid_request','reason_required','email_taken','not_on_roster','already_registered','invalid_token','not_approved','user_not_found','forbidden','member_not_found','invalid_password','try_later','route_not_reviewed','operation_failed','invalid_answer_request','answer_request_conflict','answer_in_progress','answer_not_found','answer_unavailable'].includes(e.code||'')) return json({error:e.code,errorCode:e.code},[400,403,404,409,429,503].includes(e.status||0)?e.status:400);
      // Neither upstream response bodies nor credential/session values are exposed.
      return json({ error: 'service_unavailable' }, 503);
    }
  };
}
