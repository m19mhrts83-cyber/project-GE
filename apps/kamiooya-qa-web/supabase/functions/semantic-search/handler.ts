import {labelAnswerSources,attachReferenceLabels,mentionedSourceLabels} from '../../../lib/searchReferences.ts';
import {createQueryEmbeddingCache,embeddingKey} from '../../../lib/queryEmbeddingCache.ts';
import {RESTRICTED_OPENCHATS,filterOpenchatRows,hiddenOpenchats,isRestrictedOpenchat,needsViewer,sameSecret,viewerFromToken,type RestrictedOpenchat} from '../../../lib/openchatAccess.ts';
import type {FeatureFlag} from '../../../lib/featureFlags.ts';
import {resolveNamedLesson,lessonExcerpts} from '../../../lib/namedLesson.ts';
import {sameServerSecret,serverAuthorized} from '../../../lib/serverAuth.ts';
import {LOAN_INFO_EXCLUDED_ANSWER,LOAN_INFO_MARKER,LOAN_INFO_PROMPT_RULE,applyLoanInfoMarker,isExcludedForumCategory,isLoanCaseRequest,isLoanInfoRequest,withLoanCaseFooter} from '../../../lib/loanForum.ts';
import {GLUCON_COURSE,bankNames,buildGluconLoanPrompt,gluconLoanAnswer,gluconLoanRequest,gluconVideos,loanSection,monthLabel,periodLabel,pickGluconMonth,pickLoanPosts,postPeriod,type LoanPost,type TranscriptChunk} from '../../../lib/gluconLoan.ts';
// Supabase Edge Function: semantic search + answer summary.
// Auth: サーバー側の鍵だけ（X-Gateway-Proof / X-Qa-Ops-Secret。lib/serverAuth.ts）。Deploy with --no-verify-jwt.
//
// Thoroughness over speed: recall at least as many hits as normal search (100/50),
// blend recent posts into answer context, allow longer summaries (within ~150s wall clock).

import { createClient, type SupabaseClient } from "https://esm.sh/@supabase/supabase-js@2.49.1";

const GEMINI_EMBED_MODEL = "gemini-embedding-001";
const GEMINI_ANSWER_MODEL = "gemini-3-flash-preview";
// (1) 使用量の削減: raimo-auth が answer_tier=lite を付けた質問だけ軽いモデル＋短い参考情報で答える。
// 軽いモデルが使えないとき（名前の変更・停止）は今のモデルに戻す。
const GEMINI_LITE_MODEL = (Deno.env.get("GEMINI_LITE_MODEL") || "gemini-2.5-flash-lite").trim();
const LITE_LIMITS = { comments: 30, chunks: 15, openchats: 10 };
const GEMINI_EMBED_DIM = 768;
const queryEmbeddingCache=createQueryEmbeddingCache(GEMINI_EMBED_DIM);
const GEMINI_EMBED_URL =
  `https://generativelanguage.googleapis.com/v1beta/models/${GEMINI_EMBED_MODEL}:embedContent`;
const GEMINI_GENERATE_URL =
  `https://generativelanguage.googleapis.com/v1beta/models/${GEMINI_ANSWER_MODEL}:generateContent`;
const SNIPPET_LIMIT = 800;
const ANSWER_SNIPPET_LIMIT = 600;
const DEFAULT_MATCH_THRESHOLD = 0.22;
const DEFAULT_COMMENT_LIMIT = 100;
const DEFAULT_CHUNK_LIMIT = 50;
const DEFAULT_OPENCHAT_LIMIT = 20;
const MAX_COMMENT_LIMIT = 150;
const MAX_CHUNK_LIMIT = 80;
const MAX_OPENCHAT_LIMIT = 50;
const ANSWER_COMMENT_LIMIT = 50;
const ANSWER_CHUNK_LIMIT = 25;
const ANSWER_OPENCHAT_LIMIT = 15;
const REFUSAL =
  "参照内で確証が取れないため、お答えすることができません。";

type SemanticSearchRequest = {
  query?: string;
  comment_limit?: number;
  chunk_limit?: number;
  openchat_limit?: number;
  match_threshold?: number;
  skip_answer?: boolean;
  answer_tier?: string;
  list_openchat?: boolean;
  only_attachments?: boolean;
  /** 「DBで見る」用: line_openchat_logs.id を正確に取得（query の KW 検索ではヒットしない） */
  openchat_id?: string;
  chat_title?: string;
  /** スレッド番号を付ける（スイッチ openchat_threads の人だけ画面が付ける、2026-11-17） */
  with_threads?: boolean;
  /** スイッチ video_finder が見える人の質問だけ raimo-auth が付ける（2026-11-27） */
  video_finder?: boolean;
  /** raimo-auth evaluates the owner-only flag; never copied from browser input. */
  named_lesson_summary?: boolean;
  /** スイッチ glucon_loan_table が見える人の質問だけ raimo-auth が付ける（2026-12-09） */
  glucon_loan_table?: boolean;
  /** 融資情報1・2を外す・決まった答え（raimo-auth が運営・松野さんだけに付ける。lib/loanForum.ts、12/9） */
  loan_policy?: boolean;
  lesson_choices?: boolean;
  lesson_source_id?: number;
  /** 一覧でスレッドごとに読む: chat_title（完全一致）＋この番号のスレッドの書き込みを古い順に返す */
  thread_no?: number;
  secret?: string;
  session_id?: string;
  user_id?: string;
  /** 添付用のログイン証明。限定オプチャを見てよい人かの本人確認に使う（ブラウザから。2026-11-18） */
  viewer_token?: string;
  /** 同じチャットの直前のやり取り（古い順）。スイッチ chat_context の人だけ、サーバーが付ける（2026-11-11）。 */
  history?: unknown;
  /** 調べる前にAIが質問を言い直す／意図が読めなければ聞き返す（スイッチ chat_context の人だけ、2026-11-11）。 */
  clarify?: boolean;
};

export type ChatTurn = { question: string; answer: string };

// 直前のやり取りは最大3往復・質問500字・回答1500字まで（プロンプトの膨張を防ぐ）。
export function normalizeHistory(value: unknown): ChatTurn[] {
  if (!Array.isArray(value)) return [];
  return value.map((t) => ({
    question: asString((t as Record<string, unknown>)?.question).trim().slice(0, 500),
    answer: asString((t as Record<string, unknown>)?.answer).trim().slice(0, 1500),
  })).filter((t) => t.question).slice(-3);
}

// 検索（意味検索のベクトル）に使う文。「また詳しく」のような短い続きの質問でも、前の質問のテーマで探す。
export function contextualSearchQuery(query: string, history: ChatTurn[]): string {
  if (!history.length) return query;
  return [...history.map((t) => t.question), query].join("\n").slice(-1200);
}

// 聞き返しの答えの目印。次の質問では続けて聞き返さない（聞き返しは続けて1回まで）。
export const CLARIFY_MARK = "【確認】";

export type QueryPlan = { action: "search" | "ask"; searchQuery: string; ask: string; options: string[] };

export function buildPlanPrompt(query: string, history: ChatTurn[], allowAsk: boolean): string {
  return [
    "あなたは神・大家さん倶楽部（不動産投資の会員コミュニティ）のQ&A検索の前処理係です。",
    "会員の今回の質問を、検索に使う1文の質問に言い直してください。答えそのものは書かないこと。",
    "",
    "【ルール】",
    "1. 「それ」「法人での事例」「もっと詳しく」のように対象が省略されていたら、これまでのやり取りから補って、単独で意味が通る質問にする（例: 前がバックファイナンスの話なら「法人でのバックファイナンスの事例」）。",
    "2. 今回の質問が前と別の話題なら、前の話題を混ぜない。",
    allowAsk
      ? "3. やり取りを読んでも何について知りたいのかが本当に決められないとき（候補が2つ以上あり、どれかで答えが大きく変わるとき）だけ action を ask にし、短い確認の質問と、選べる候補を2〜4個つける。少しでも推測できるなら ask にせず search にする。"
      : "3. 今回は聞き返さない。必ず action を search にする。",
    "4. 次のJSONだけを返す: {\"action\":\"search\"または\"ask\",\"search_query\":\"言い直した質問\",\"ask\":\"確認の質問（askのときだけ）\",\"options\":[\"候補1\",\"候補2\"]}",
    "",
    "【これまでのやり取り（古い順）】",
    ...(history.length ? history.flatMap((t, i) => [`(${i + 1}) 質問: ${t.question}`, `(${i + 1}) 回答の冒頭: ${t.answer.slice(0, 300) || "（記録なし）"}`]) : ["（なし。これが最初の質問）"]),
    "",
    "【今回の質問】",
    query,
  ].join("\n");
}

export function parsePlan(text: string, query: string, allowAsk: boolean): QueryPlan | null {
  let raw: Record<string, unknown>;
  try { raw = JSON.parse(String(text || "").replace(/^```(?:json)?\s*|\s*```$/g, "")); } catch { return null; }
  if (!raw || typeof raw !== "object") return null;
  const searchQuery = asString(raw.search_query).trim().slice(0, 300) || query;
  const ask = asString(raw.ask).trim().slice(0, 300);
  const options = (Array.isArray(raw.options) ? raw.options : []).map((o) => asString(o).trim().slice(0, 100)).filter(Boolean).slice(0, 4);
  if (allowAsk && raw.action === "ask" && ask) return { action: "ask", searchQuery, ask, options };
  return { action: "search", searchQuery, ask: "", options: [] };
}

export function clarificationAnswer(plan: QueryPlan): string {
  return [
    `${CLARIFY_MARK}${plan.ask}`,
    ...(plan.options.length ? ["", ...plan.options.map((o, i) => `${i + 1}. ${o}`), "", "番号か言葉でお知らせください。続けて調べます。"] : ["", "お知らせいただければ、続けて調べます。"]),
  ].join("\n");
}

type CommentRow = {
  source_type: string | null;
  comment_id: string | null;
  posted_at: string | null;
  author_name: string | null;
  content: string;
  similarity: number;
};

type ChunkRow = {
  chunk_key: string;
  source_id: number | null;
  start_sec: number | null;
  end_sec: number | null;
  speaker: string | null;
  content: string;
  similarity: number;
  source_key?: string | null;
};

type OpenchatRow = {
  id: string;
  route_id: string | null;
  chat_title: string | null;
  chat_name: string | null;
  stream_type: string | null;
  thread_title: string | null;
  posted_at: string | null;
  post_date: string | null;
  sender_name: string | null;
  content: string;
  similarity: number;
  thread_no?: number | null;
  thread_heading?: string | null;
  /** スレッドを始めたメイン投稿（元の投稿）なら true */
  is_thread_root?: boolean;
};

type OpenchatThreadInfo = {
  chat_title: string;
  thread_key: string;
  thread_no: number;
  first_snippet: string | null;
  first_sender: string | null;
  post_count: number;
  root_text: string | null;
  root_posted_at: string | null;
  root_sender: string | null;
  root_log_id: string | null;
  root_status: string | null;
  heading: string | null;
};

const OPENCHAT_THREAD_SELECT =
  "chat_title,thread_key,thread_no,first_snippet,first_sender,post_count,root_text,root_posted_at,root_sender,root_log_id,root_status";

const THREAD_MID_KEY_RE = /^「?t[0-9a-f]{6,}…?」?$/i;

/** スレッドの見出し: スレッド名 → 元の投稿の書き出し → スレッド内の最初の書き込み */
export function threadHeading(
  info: { thread_key?: string | null; root_text?: string | null; first_snippet?: string | null }
): string | null {
  const key = asString(info.thread_key).trim();
  if (key && !THREAD_MID_KEY_RE.test(key)) {
    const name = key.replace(/^「/, "").replace(/」$/, "").trim();
    if (name) return name;
  }
  const root = asString(info.root_text)
    .replace(/^(\s*@\S+)+/, "")
    .replace(/\s+/g, " ")
    .trim();
  if (root) return root.slice(0, 120);
  return asString(info.first_snippet).trim() || null;
}

function mapThreadInfo(row: Record<string, unknown>): OpenchatThreadInfo {
  return {
    chat_title: asString(row.chat_title),
    thread_key: asString(row.thread_key),
    thread_no: Number(row.thread_no || 0),
    first_snippet: asString(row.first_snippet) || null,
    first_sender: asString(row.first_sender) || null,
    post_count: Number(row.post_count || 0),
    root_text: asString(row.root_text) || null,
    root_posted_at: asString(row.root_posted_at) || null,
    root_sender: asString(row.root_sender) || null,
    root_log_id: asString(row.root_log_id) || null,
    root_status: asString(row.root_status) || null,
    heading: threadHeading(row as { thread_key?: string; root_text?: string; first_snippet?: string }),
  };
}

/** スレッドの書き込みに「オプチャごとの通し番号」と見出し（最初の書き込みの書き出し）を付ける。
 *  表示の補助なので、読めなかったときは番号なしのまま返す（一覧・回答そのものは止めない）。 */
export async function attachThreadNumbers(
  // deno-lint-ignore no-explicit-any
  sb: any,
  rows: OpenchatRow[]
): Promise<OpenchatRow[]> {
  const targets = rows.filter((r) => r.stream_type === "thread" && r.chat_title && r.thread_title);
  const mains = rows.filter((r) => r.stream_type === "main" && r.id);
  if (!targets.length && !mains.length) return rows;
  const byKey = new Map<string, OpenchatThreadInfo>();
  const byRoot = new Map<string, OpenchatThreadInfo>();
  try {
    if (targets.length) {
      const titles = Array.from(new Set(targets.map((r) => r.chat_title as string)));
      const keys = Array.from(new Set(targets.map((r) => r.thread_title as string)));
      const { data, error } = await sb
        .from("qa_openchat_threads")
        .select(OPENCHAT_THREAD_SELECT)
        .in("chat_title", titles)
        .in("thread_key", keys);
      if (error) console.warn("qa_openchat_threads read failed", error.message);
      for (const row of (data || []) as Record<string, unknown>[]) {
        const info = mapThreadInfo(row);
        byKey.set(`${info.chat_title}\u0000${info.thread_key}`, info);
      }
    }
    if (mains.length) {
      // メイン投稿のうち、スレッドの元の投稿になっているもの
      const { data, error } = await sb
        .from("qa_openchat_threads")
        .select(OPENCHAT_THREAD_SELECT)
        .in("root_log_id", Array.from(new Set(mains.map((r) => r.id))));
      if (error) console.warn("qa_openchat_threads root read failed", error.message);
      for (const row of (data || []) as Record<string, unknown>[]) {
        const info = mapThreadInfo(row);
        if (info.root_log_id) byRoot.set(info.root_log_id, info);
      }
    }
  } catch (error) {
    console.warn("qa_openchat_threads read failed", error instanceof Error ? error.message : String(error));
    return rows;
  }
  return rows.map((r) => {
    if (r.stream_type === "thread") {
      const info = byKey.get(`${r.chat_title}\u0000${r.thread_title}`);
      return info ? { ...r, thread_no: info.thread_no, thread_heading: info.heading } : r;
    }
    if (r.stream_type === "main") {
      const info = byRoot.get(r.id);
      return info ? { ...r, thread_no: info.thread_no, thread_heading: info.heading, is_thread_root: true } : r;
    }
    return r;
  });
}

/** 回答の根拠・一覧で使う「スレッド12」表記（番号がなければスレッド名そのまま） */
export function openchatThreadLabel(
  row: Pick<OpenchatRow, "thread_no" | "thread_title"> & { thread_heading?: string | null; is_thread_root?: boolean }
): string {
  if (row.thread_no) {
    const head = asString(row.thread_heading).replace(/\s+/g, " ").trim();
    const label = `スレッド${row.thread_no}${head ? `「${head.slice(0, 30)}${head.length > 30 ? "…" : ""}」` : ""}`;
    return row.is_thread_root ? `${label}の元の投稿` : label;
  }
  return asString(row.thread_title);
}

function corsHeaders(): HeadersInit {
  return {
    "Access-Control-Allow-Origin": "*",
    "Access-Control-Allow-Headers":
      "authorization, x-client-info, apikey, content-type, x-gateway-proof, x-qa-ops-secret, x-semantic-shared-secret",
    "Access-Control-Allow-Methods": "POST, OPTIONS",
  };
}

function json(data: unknown, status = 200): Response {
  return new Response(JSON.stringify(data), {
    status,
    headers: { ...corsHeaders(), "Content-Type": "application/json" },
  });
}

function asString(value: unknown): string {
  return typeof value === "string" ? value : value == null ? "" : String(value);
}

/** sync が付与する id（例: oc_df0b7a57e622c765a1c39c6e）かどうかを判定 */
function looksLikeOpenchatId(value: string): boolean {
  return /^oc_[0-9a-f]{16,64}$/i.test(value.trim());
}

const OPENCHAT_LIST_SELECT =
  "id,route_id,chat_title,chat_name,stream_type,thread_title,posted_at,post_date,sender_name,content";

function asNullableNumber(value: unknown): number | null {
  if (value == null || value === "") return null;
  const num = Number(value);
  return Number.isFinite(num) ? num : null;
}

function buildSnippet(value: unknown, limit = SNIPPET_LIMIT): string {
  return asString(value).replace(/\s+/g, " ").trim().slice(0, limit);
}

// ---- 見られる人を限るオプチャ（lib/openchatAccess.ts、2026-11-18） ----
const RAIMO_BACKEND = "https://ma-54t2keqdelz3.raimo-app.buzz/miniAppApi/be_nXbcTm3EumRbotHtAwGGXb45raHz0";
const viewerEmailCache = new Map<string, { email: string; at: number }>();

/** 会員IDからメールを引く（スイッチの名指しはメール）。引けなければ空＝名指しに当たらない。 */
async function viewerEmail(uid: string): Promise<string> {
  const hit = viewerEmailCache.get(uid);
  if (hit && Date.now() - hit.at < 10 * 60 * 1000) return hit.email;
  const secret = (Deno.env.get("RAIMO_AUTH_GATEWAY_SECRET") || "").trim();
  if (secret.length < 32) return "";
  try {
    const r = await fetch(RAIMO_BACKEND + "/internal/auth-user/user_id", {
      method: "POST", headers: { "Content-Type": "application/json" }, redirect: "error",
      body: JSON.stringify({ user_id: uid, __gateway_secret: secret }), signal: AbortSignal.timeout(10000),
    });
    const u = (await r.json().catch(() => null))?.user;
    const email = r.ok && u && String(u.id) === uid && u.status === "approved" ? String(u.email || "").trim() : "";
    viewerEmailCache.set(uid, { email, at: Date.now() });
    return email;
  } catch {
    return "";
  }
}

/** この人に見せない限定オプチャ。本人は、サーバー内の呼び出し（AI回答）か、ブラウザの添付用ログイン証明で確かめる。
 *  body.user_id だけ（自己申告）では見せない。どこかで失敗したら見せない側に倒す。 */
async function openchatHiddenFor(
  // deno-lint-ignore no-explicit-any
  sb: any,
  req: Request,
  body: SemanticSearchRequest | null
): Promise<RestrictedOpenchat[]> {
  let flags: FeatureFlag[] | null = null;
  try {
    const { data, error } = await sb.from("qa_feature_flags").select("feature,stage,owner_ids,reviewer_ids")
      .in("feature", RESTRICTED_OPENCHATS.map((r) => r.feature));
    if (!error) flags = (data || []) as FeatureFlag[];
  } catch { flags = null; }
  if (!needsViewer(flags)) return hiddenOpenchats(flags, null);
  let uid: string | null = null;
  const gateway = (Deno.env.get("RAIMO_AUTH_GATEWAY_SECRET") || "").trim();
  const proof = (req.headers.get("x-gateway-proof") || "").trim();
  if (gateway.length >= 32 && proof && await sameSecret(proof, gateway)) uid = asString(body?.user_id) || null;
  else uid = await viewerFromToken(asString(body?.viewer_token), (Deno.env.get("COMMUNITY_ATTACHMENTS_SESSION_SECRET") || "").trim(), Date.now());
  if (!uid) return hiddenOpenchats(flags, null);
  return hiddenOpenchats(flags, { id: uid, email: await viewerEmail(uid) });
}

/** 通すのはサーバー側の呼び出しだけ（raimo-auth の回答ジョブ・オプチャ検索の中継＝X-Gateway-Proof、運営用スクリプト＝X-Qa-Ops-Secret）。
 *  移行中だけ: 旧画面のオプチャ一覧（AI を使わない list_openchat）に限り、旧い検索用の鍵を受ける。
 *  SEMANTIC_SEARCH_SHARED_SECRET を Secrets から消せば、この道も閉じる。AI 回答・記録には旧い鍵を使わせない。 */
async function isAuthorized(req: Request, body: SemanticSearchRequest | null): Promise<boolean> {
  const env = (name: string) => Deno.env.get(name);
  if (await serverAuthorized(req, env)) return true;
  if (body?.list_openchat !== true) return false;
  const legacy = (Deno.env.get("SEMANTIC_SEARCH_SHARED_SECRET") || "").trim();
  return sameServerSecret((req.headers.get("x-semantic-shared-secret") || "").trim(), legacy);
}

function commentKey(row: CommentRow): string {
  return asString(row.comment_id) || `${row.posted_at}|${row.author_name}|${row.content.slice(0, 40)}`;
}

function postedAtMs(value: string | null): number {
  if (!value) return 0;
  const ms = Date.parse(value);
  return Number.isFinite(ms) ? ms : 0;
}

/** Prefer posted_at; if missing (common), use numeric comment_id as recency proxy. */
function recencyScore(row: CommentRow): number {
  const fromDate = postedAtMs(row.posted_at);
  if (fromDate > 0) return fromDate;
  const idNum = Number(asString(row.comment_id));
  // Scale id into a comparable range (ids are ~1..30k)
  if (Number.isFinite(idNum) && idNum > 0) return idNum;
  return 0;
}

/** Similarity-first list, then fill with newest posts not already included. */
function mergeSimilarityAndRecency<T extends { similarity: number }>(
  rows: T[],
  totalLimit: number,
  keyFn: (row: T) => string,
  postedAtFn: (row: T) => number
): T[] {
  if (rows.length <= totalLimit) return rows.slice();
  const simShare = Math.max(1, Math.floor((totalLimit * 2) / 3));
  const recentShare = Math.max(1, totalLimit - simShare);
  const bySim = rows.slice().sort((a, b) => b.similarity - a.similarity);
  const byRecent = rows.slice().sort((a, b) => postedAtFn(b) - postedAtFn(a));
  const out: T[] = [];
  const seen = new Set<string>();
  for (const row of bySim) {
    if (out.length >= simShare) break;
    const key = keyFn(row);
    if (seen.has(key)) continue;
    seen.add(key);
    out.push(row);
  }
  for (const row of byRecent) {
    if (out.length >= simShare + recentShare) break;
    const key = keyFn(row);
    if (seen.has(key)) continue;
    seen.add(key);
    out.push(row);
  }
  // keep filling from similarity order if still short
  for (const row of bySim) {
    if (out.length >= totalLimit) break;
    const key = keyFn(row);
    if (seen.has(key)) continue;
    seen.add(key);
    out.push(row);
  }
  return out;
}

/** UI order: newest-first among top-similarity band, then remaining by similarity. */
function orderCommentsForUi(rows: CommentRow[]): CommentRow[] {
  if (rows.length <= 1) return rows.slice();
  const bySim = rows.slice().sort((a, b) => b.similarity - a.similarity);
  const head = bySim.slice(0, Math.min(40, bySim.length));
  const headRecent = head.slice().sort((a, b) => recencyScore(b) - recencyScore(a));
  const headKeys = new Set(headRecent.map(commentKey));
  const rest = bySim.filter((row) => !headKeys.has(commentKey(row)));
  return [...headRecent, ...rest];
}

async function embedQuery(query: string, signal?: AbortSignal): Promise<number[]> {
  const apiKey = (Deno.env.get("GEMINI_API_KEY") || "").trim();
  if (!apiKey) throw new Error("Missing env: GEMINI_API_KEY");

  const response = await fetch(`${GEMINI_EMBED_URL}?key=${encodeURIComponent(apiKey)}`, {
    method: "POST",
    signal,
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      model: `models/${GEMINI_EMBED_MODEL}`,
      content: { parts: [{ text: query }] },
      taskType: "RETRIEVAL_QUERY",
      outputDimensionality: GEMINI_EMBED_DIM,
    }),
  });
  if (!response.ok) {
    const text = await response.text();
    throw new Error(`gemini_embedding_http_${response.status}`);
  }
  const payload = await response.json();
  const values = payload?.embedding?.values;
  if (!Array.isArray(values) || values.length === 0) {
    throw new Error("Gemini embedding response is empty");
  }
  return values as number[];
}

/** 秒 → mm:ss（回答本文で「12:34頃」と書けるようにする） */
function formatMmSs(value: number | null): string {
  const total = Math.max(0, Math.floor(Number(value) || 0));
  const m = Math.floor(total / 60);
  const s = total % 60;
  return `${String(m).padStart(2, "0")}:${String(s).padStart(2, "0")}`;
}

/** 取込経路の識別ラベル（例: 【Vimeo自動字幕・暫定】）は回答に出さない */
function displaySourceTitle(title: string): string {
  // 「（動画1106455203）」は取込時の Vimeo 番号。回答に写らないよう AI に渡す題名から外す（11/11 松野さん）
  return title.replace(/^\s*【[^】]*(?:暫定|自動字幕)[^】]*】\s*/, "").replace(/\s*[（(]動画\s*[0-9０-９]+[）)]/g, "").trim();
}

// 「〇〇の講座動画を探して」への対応（2026-11-27 目黒さん指摘）。
// 動画は文字起こしの意味検索だけで探していたため、タイトルに「公庫」とある講座が出てこなかった。
// 講座・動画を探す質問のときは、タイトルからも探して回答の最初に一覧を出し、その動画の中身も参考情報に入れる。
const VIDEO_WORD_RE = /(動画|講座|セミナー|グルコン|レッスン)/;
const FIND_WORD_RE = /(探|教えて|一覧|どれ|どこ|ありますか|ある[？?]|見たい|見れる|見られる|知りたい|おすすめ|オススメ|紹介)/;
const TOPIC_CUT_RE = /^(.*?)(について|に関する|に関して|を解説|が分かる|がわかる|を学べる|を学ぶ|の(?:講座|動画|セミナー|グルコン|レッスン))/;
const FINDER_NOISE_RE = /(講座|動画|セミナー|グルコン|レッスン|を?探して(?:ください|下さい|います|ます|る)?|探す|教えて(?:ください|下さい)?|ありますか|あります|一覧|見たい|おすすめ|オススメ|紹介して|解説している|解説|知りたい)/g;
// 11/29 松野さん「探してます」と聞いた時のずれ。テーマ以外の飾りの言葉（おすすめ・何か・〜に強い・〜したいので 等）を外す。
const FINDER_ADORN_RE = /(何か|なにか|おすすめ|オススメ|お勧め|(?:に|が)?強い|(?:が)?いい|(?:が)?良い|について|に関して|(?:を)?勉強したい(?:ので)?|(?:を)?学びたい(?:ので)?|(?:を)?知りたい(?:ので)?|したい(?:ので)?|んですけど|ですけど|けど|ので|ってある|って|ます|います|てる)/g;
export const VIDEO_FINDER_LIST_LIMIT = 8;
const VIDEO_FINDER_CONTEXT_SOURCES = 3;
const VIDEO_FINDER_CHUNKS_PER_SOURCE = 2;

/** 講座動画を探す質問なら、タイトルで探す語を返す。そうでなければ null。 */
export function videoFinderKeywords(query: string): string[] | null {
  const s = String(query || "").normalize("NFKC").replace(/[\s。．!！]+/g, " ").trim();
  if (!VIDEO_WORD_RE.test(s) || !FIND_WORD_RE.test(s)) return null;
  const cut = s.match(TOPIC_CUT_RE);
  const topic = cut && cut[1].trim() ? cut[1] : s.replace(FINDER_NOISE_RE, " ");
  const words = topic
    .replace(FINDER_NOISE_RE, " ")
    .replace(FINDER_ADORN_RE, " ")
    .replace(/[?？「」『』"'()（）\\*%,]/g, " ")
    .split(/[\s、・&＆/]+|や|と(?=[^\s]{2,})|(?<=[^\sぁ-ん]{2})(?:で|に)(?=[^\s])/)
    .map((w) => w.replace(/^(の|を|は|が|で|に)+|(の|を|は|が|で|に|など|とか)+$/g, "").trim())
    .filter((w) => w.length >= 2 && !/^[ぁ-ん]+$/.test(w) && !/^(神大家|神・大家|神大家さん倶楽部|会員サイト|サイト内)$/.test(w));
  const unique = Array.from(new Set(words)).slice(0, 4);
  return unique.length ? unique : null;
}

// Conversational searches often describe a remembered detail instead of a full title.
export function lessonSearchTerms(query: string): string[] {
  const cleaned = query.normalize('NFKC').replace(/https?:\/\/\S+/g, ' ')
    .replace(/(?:こんな|そんな|この|あの)?(?:講座|動画|セミナー|グルコン|レッスン)|あったと思う|あったはず|扱っていた|について|の話|探して|思う|以前|前に|要約|内容|教えて|説明|解説|まとめて/g, ' ');
  return Array.from(new Set(cleaned.match(/[一-龯々]{2,}|[ァ-ヶー]{2,}|[a-zA-Z0-9]{2,}/g) || [])).slice(0,4);
}

function lessonIdentity(row: Record<string,unknown>): string {
  const m = sourceMeta(row);
  const slug = asString(m.lesson_slug) || asString(m.lesson_url).match(/^https:\/\/westudy\.co\.jp\/lesson\/([^/?#]+)/)?.[1];
  return slug ? 'lesson:'+slug : 'source:'+row.id;
}

type VideoMatch = { id: number; title: string; course: string; lessonUrl: string; hits: number; groupConsult: boolean };

function sourceMeta(row: Record<string, unknown>): Record<string, unknown> {
  let meta = row.meta_json as unknown;
  if (typeof meta === "string") { try { meta = JSON.parse(meta); } catch { meta = {}; } }
  return meta && typeof meta === "object" ? meta as Record<string, unknown> : {};
}

/** タイトル一致の数が多い順。同じなら単独の講座をグルコンより先、コース順（1.基礎→2.応用…）。 */
export function rankVideoMatches(rows: Array<Record<string, unknown>>, keywords: string[]): VideoMatch[] {
  return rows.map((row) => {
    const title = displaySourceTitle(asString(row.title));
    const meta = sourceMeta(row);
    const course = asString(meta.course);
    const lessonUrl = /^https:\/\/westudy\.co\.jp\/lesson\//.test(asString(meta.lesson_url)) ? asString(meta.lesson_url) : "";
    return { id: Number(row.id), title, course, lessonUrl,
      hits: keywords.filter((k) => title.includes(k)).length,
      groupConsult: /グルコン/.test(course) || /グルコン/.test(title) };
  }).filter((m) => m.hits > 0).sort((a, b) =>
    b.hits - a.hits || Number(a.groupConsult) - Number(b.groupConsult) ||
    a.course.localeCompare(b.course, "ja") || a.id - b.id);
}

/** 回答の最初に付ける講座動画の一覧（Markdown）。 */
function videoLine(m: VideoMatch, i: number): string {
  const name = m.title.length > 70 ? m.title.slice(0, 70) + "…" : m.title;
  const linked = m.lessonUrl ? `[${name.replace(/[\[\]]/g, "")}](${m.lessonUrl})` : name;
  return `${i + 1}. ${linked}${m.course ? `（${m.course}）` : ""}`;
}

export function videoFinderHeader(matches: VideoMatch[], keywords: string[], talkMatches: VideoMatch[] = []): string {
  const shown = matches.slice(0, VIDEO_FINDER_LIST_LIMIT);
  const talk = talkMatches.slice(0, videoFinderTalkLimit(matches.length));
  if (!shown.length && !talk.length) return "";
  const label = keywords.map((k) => `「${k}」`).join("・");
  const parts: string[] = [];
  if (shown.length) {
    const more = matches.length > shown.length ? `\nほかに${matches.length - shown.length}本あります。言葉を足して聞くと絞り込めます。` : "";
    parts.push(`**${label}がタイトルに入っている講座動画**\n${shown.map(videoLine).join("\n")}${more}`);
  }
  if (talk.length) {
    parts.push(`**話の中で${label}が出てくる講座動画**\n${talk.map(videoLine).join("\n")}\n字幕の聞き間違い（例:「公庫」が「高校」）も含めて探しています。`);
  }
  return `${parts.join("\n\n")}\n\n---\n\n`;
}

// 11/30 松野さん: 字幕に聞き間違いが残っていても「出てこない」を防ぐ。タイトルで足りない時だけ、
// 字幕の本文を正しい字と、よくある聞き間違いの字の両方で探し、タイトル一致の下に出す。
export const FINDER_MISHEARINGS: Record<string, string[]> = {
  公庫: ["高校"], 支店: ["視点"], 融資: ["有志"], 共担: ["強大"], フリーローン: ["不利論"], 償還: ["召喚"],
};
const VIDEO_FINDER_TALK_LIMIT = 5;
export function videoFinderTalkLimit(titleCount: number): number {
  return Math.max(0, Math.min(VIDEO_FINDER_TALK_LIMIT, VIDEO_FINDER_LIST_LIMIT - titleCount));
}
export function finderSpellings(keywords: string[]): string[] {
  return Array.from(new Set(keywords.flatMap((k) => [k, ...(FINDER_MISHEARINGS[k] || [])])));
}

/** 字幕の区切りで語が出てくる回数を動画ごとに数える。聞き間違いの字は正しい字の半分の重み。高校は融資の話の中だけ。 */
export function rankTalkMatches(
  chunks: Array<{ source_id: unknown; content: unknown }>, sources: Array<Record<string, unknown>>,
  keywords: string[], exclude: Set<number>,
): VideoMatch[] {
  const score = new Map<number, { kw: Set<string>; n: number }>();
  for (const c of chunks) {
    const sid = Number(c.source_id);
    if (!sid || exclude.has(sid)) continue;
    const text = String(c.content || "");
    for (const k of keywords) {
      let n = text.split(k).length - 1;
      for (const v of FINDER_MISHEARINGS[k] || []) {
        if (v === "高校" && (!LOAN_CONTEXT_RE.test(text) || SCHOOL_CONTEXT_RE.test(text))) continue;
        n += (text.split(v).length - 1) * 0.5;
      }
      if (!n) continue;
      const e = score.get(sid) || { kw: new Set<string>(), n: 0 };
      e.kw.add(k); e.n += n; score.set(sid, e);
    }
  }
  const byId = new Map(sources.map((r) => [Number(r.id), r]));
  return Array.from(score.entries()).filter(([id]) => byId.has(id)).map(([id, e]) => {
    const row = byId.get(id)!;
    const m = rankVideoMatches([row], [""])[0];
    return { m: { ...m, hits: e.kw.size }, n: e.n };
  }).sort((a, b) => b.m.hits - a.m.hits || b.n - a.n || Number(a.m.groupConsult) - Number(b.m.groupConsult) || a.m.id - b.m.id)
    .map((x) => x.m);
}

async function findVideosByTitle(sb: SupabaseClient, keywords: string[]): Promise<{ matches: VideoMatch[]; rows: Array<Record<string, unknown>>; talk: VideoMatch[] }> {
  const or = keywords.map((k) => `title.ilike."*${k.replace(/["\\]/g, "")}*"`).join(",");
  const { data, error } = await sb.from("knowledge_sources")
    .select("id,source_key,title,video_url,origin_path,content_channel,meta_json").eq("content_channel", "seminar_video").or(or).limit(60);
  if (error) throw new Error(`knowledge_sources title search failed: ${error.message}`);
  const rows = (data || []) as Array<Record<string, unknown>>;
  const matches = rankVideoMatches(rows, keywords);
  let talk: VideoMatch[] = [];
  if (videoFinderTalkLimit(matches.length) > 0) {
    try { talk = await findVideosByTalk(sb, keywords, new Set(matches.map((m) => m.id))); } catch { talk = []; }
  }
  return { matches, rows, talk };
}

async function findVideosByTalk(sb: SupabaseClient, keywords: string[], exclude: Set<number>): Promise<VideoMatch[]> {
  const or = finderSpellings(keywords).map((k) => `content.ilike."*${k.replace(/["\\]/g, "")}*"`).join(",");
  const { data, error } = await sb.from("knowledge_chunks").select("source_id,content").or(or).limit(400);
  if (error || !data?.length) return [];
  const ids = Array.from(new Set((data as Array<Record<string, unknown>>).map((r) => Number(r.source_id)).filter((id) => id && !exclude.has(id)))).slice(0, 150);
  if (!ids.length) return [];
  const src = await sb.from("knowledge_sources").select("id,title,meta_json").eq("content_channel", "seminar_video").in("id", ids);
  if (src.error) return [];
  return rankTalkMatches(data as Array<{ source_id: unknown; content: unknown }>, (src.data || []) as Array<Record<string, unknown>>, keywords, exclude);
}

async function chooseLessons(
  sb: SupabaseClient, catalogue: Array<Record<string, unknown>>,
  target: ReturnType<typeof resolveNamedLesson>, query: string, lookup: boolean, previousQuestion: string,
): Promise<VideoMatch[]> {
  const rememberedTerms = lessonSearchTerms(query);
  const terms = Array.from(new Set([...(rememberedTerms.length ? videoFinderKeywords(query) || [] : []), ...rememberedTerms])).slice(0, 6);
  if (!terms.length && lookup) terms.push(...lessonSearchTerms(previousQuestion));
  const options = target.rows.length ? rankVideoMatches(target.rows, ['']) : rankVideoMatches(catalogue, terms);
  if (!target.rows.length && terms.length && options.length < 5) {
    options.push(...await findVideosByTalk(sb, terms, new Set(options.map(m => m.id))));
  }
  if (!options.length && !terms.length && lookup && !target.requested) {
    options.push(...rankVideoMatches(catalogue, ['']));
  }
  const identities = new Map(catalogue.map(row => [Number(row.id), lessonIdentity(row)]));
  const seen = new Set<string>();
  return options.filter(m => {
    const key = identities.get(m.id);
    if (!key || seen.has(key)) return false;
    seen.add(key);
    return true;
  }).slice(0, 5);
}

/** タイトルで見つけた動画のうち、意味検索で拾えていない上位の動画の冒頭部分を参考情報に足す。 */
async function videoFinderChunks(
  sb: SupabaseClient, matches: VideoMatch[], already: Set<number>
): Promise<ChunkRow[]> {
  const ids = matches.map((m) => m.id).filter((id) => !already.has(id)).slice(0, VIDEO_FINDER_CONTEXT_SOURCES);
  if (!ids.length) return [];
  const { data, error } = await sb.from("knowledge_chunks")
    .select("chunk_key,source_id,start_sec,end_sec,speaker,content").in("source_id", ids)
    .order("source_id").order("start_sec").limit(ids.length * 40);
  if (error) return [];
  const perSource = new Map<number, number>();
  const out: ChunkRow[] = [];
  for (const row of (data || []) as Array<Record<string, unknown>>) {
    const sid = Number(row.source_id);
    const n = perSource.get(sid) || 0;
    if (n >= VIDEO_FINDER_CHUNKS_PER_SOURCE) continue;
    perSource.set(sid, n + 1);
    out.push({ chunk_key: asString(row.chunk_key), source_id: sid, start_sec: asNullableNumber(row.start_sec),
      end_sec: asNullableNumber(row.end_sec), speaker: asString(row.speaker) || null,
      content: buildSnippet(row.content), similarity: 1 });
  }
  // タイトル一致の順に並べる
  return out.sort((a, b) => ids.indexOf(Number(a.source_id)) - ids.indexOf(Number(b.source_id)) || (a.start_sec ?? 0) - (b.start_sec ?? 0));
}

// 自動字幕は「公庫」を「高校」と聞き取ることが多い（11/27 調べ: 公庫の講座で区切りの半数前後）。
// 融資の話の中だけ、AIに渡す本文で直す。学校の話（高校生・受験・通学など）は直さない。DBの本文は変えない。
const LOAN_CONTEXT_RE = /(融資|借入|借り入れ|借りる|借り|金利|審査|政策金融|創業|返済|支店|貸付|銀行|信金|信用金庫|ローン)/;
const SCHOOL_CONTEXT_RE = /(高校生|受験|通学|学生|大学|中学|小学|学区|偏差値|進学)/;
export function fixLoanMishearing(text: string): string {
  const s = String(text || "");
  if (!s.includes("高校") || !LOAN_CONTEXT_RE.test(s) || SCHOOL_CONTEXT_RE.test(s)) return s;
  return s.replace(/高校/g, "公庫");
}

function buildAnswerContext(
  comments: CommentRow[],
  chunks: ChunkRow[],
  sourcesById: Map<number, Record<string, unknown>>,
  openchats: OpenchatRow[] = [],
  fixMishearing = false,
  chunkSnippetLimit = ANSWER_SNIPPET_LIMIT
): string {
  const parts: string[] = [];
  comments.forEach((row, index) => {
    const body = buildSnippet(row.content, ANSWER_SNIPPET_LIMIT);
    if (!body) return;
    parts.push(
      `[コミュニティ${index + 1}] id=${asString(row.comment_id)} author=${asString(row.author_name)} posted=${asString(row.posted_at)} similarity=${Number(row.similarity || 0).toFixed(3)}\n${body}`
    );
  });
  chunks.forEach((row, index) => {
    const snippet = buildSnippet(row.content, chunkSnippetLimit);
    const body = fixMishearing ? fixLoanMishearing(snippet) : snippet;
    if (!body) return;
    const sourceId = row.source_id != null ? Number(row.source_id) : null;
    const title = displaySourceTitle(
      sourceId != null
        ? asString(sourcesById.get(sourceId)?.title) || asString(row.source_key)
        : asString(row.source_key)
    );
    const range =
      row.end_sec != null && row.end_sec > (row.start_sec ?? 0)
        ? `${formatMmSs(row.start_sec)}〜${formatMmSs(row.end_sec)}`
        : formatMmSs(row.start_sec);
    parts.push(
      `[セミナー${index + 1}] chunk=${asString(row.chunk_key)} title=${title || "（無題）"} time=${range} similarity=${Number(row.similarity || 0).toFixed(3)}\n${body}`
    );
  });
  openchats.forEach((row, index) => {
    const body = buildSnippet(row.content, ANSWER_SNIPPET_LIMIT);
    if (!body) return;
    const when = asString(row.posted_at) || asString(row.post_date);
    parts.push(
      `[LINEオプチャ${index + 1}] id=${asString(row.id)} chat=${asString(row.chat_title) || asString(row.chat_name)} stream=${asString(row.stream_type)} thread=${openchatThreadLabel(row)} sender=${asString(row.sender_name)} posted=${when} similarity=${Number(row.similarity || 0).toFixed(3)}\n${body}`
    );
  });
  return parts.join("\n\n");
}

export function buildAnswerPrompt(query: string, answerContext: string, history: ChatTurn[] = [], rewritten = "", loanPolicy = false): string {
  const followUp = history.length ? [
    "",
    "【このチャットのこれまでのやり取り（古い順）】",
    ...history.flatMap((t, i) => [`(${i + 1}) 質問: ${t.question}`, `(${i + 1}) 回答の要旨: ${t.answer || "（記録なし）"}`]),
    "",
    "【続きの質問の扱い】",
    "A. 今回の質問は上のやり取りの続きです。「もっと詳しく」「また調べて」「それについて」のように対象が省略されていれば、直前の質問のテーマについて答えること。関係の薄い話題まで広げて網羅しない。",
    "B. 前の回答と同じ内容の繰り返しは短くし、前の回答で足りなかった点・より具体的な事例・数値・手順・新しい根拠を中心に深掘りすること。",
    "C. 今回の質問がはっきり別の話題なら、その話題として答えてよい。",
  ] : [];
  return [
    "あなたは神・大家さん倶楽部の情報Q&Aアシスタントです。",
    "次の「参考情報テキスト」だけを根拠に、日本語でできるだけ網羅的に答えてください。推測で新しい事実を足さないこと。",
    "",
    "【重要ルール】",
    "1. 参考情報テキストが空でない場合、「参照内で確証が取れないため、お答えすることができません。」という一文だけの回答は禁止。",
    "2. 融資条件・購入事例・エリア事情・注意喚起・収支・修繕・契約など、質問テーマに関係する記述があれば、テーマごとに箇条書きで厚めに要約すること（完全一致の見出しは不要）。",
    "3. 参考内に新しい具体事例・金額・期間・実務Tipsがあれば優先して含めること（古い一般論だけで終わらせない）。",
    "4. 足りない点だけ『参照内では触れられていない』と補足してよい。",
    "5. 参考情報テキストが本当に空のときだけ、確証が取れない旨を書いてよい。",
    "6. 回答本文の末尾に出典一覧やコミュニティ／セミナーの列挙は書かない（画面UIが表示する）。",
    "7. セミナー動画（[セミナーN]）の内容を使った文には、その文末に（動画タイトル 12:34頃）の形で、該当する time の開始時刻を添える。どの動画の何分何秒あたりで何を話しているかが分かるようにすること。",
    "9. 根拠の番号は参考情報の[コミュニティN]、[セミナーN]、[LINEオプチャN]をそのまま使い、番号を振り直さない。「LINEオプチャ1、LINEオプチャ4」のように接頭辞を省略しない。動画を使った文は（セミナーN：動画タイトル 分:秒頃）の形で示す。",
    "10. 【LINE添付・内容未解析】はファイル名と投稿文だけの情報です。ファイル内部を読んだと扱わず、内容や数値を推測しないこと。関連資料として紹介する場合も元の[LINEオプチャN]を示すこと。",
    "8. セミナー動画の本文は自動文字起こしのため誤変換や句読点の欠落がある（例: 神王さんクラブ→神・大家さん倶楽部）。文脈から明らかな語は正しい表記に直して要約し、聞き取れない数値や固有名詞は断定しない。",
    ...(loanPolicy ? [LOAN_INFO_PROMPT_RULE] : []),
    "",
    ...followUp,
    "",
    "参考情報テキスト:",
    answerContext,
    "",
    "質問:",
    query,
    ...(rewritten && rewritten !== query ? ["", "（省略を補った質問: " + rewritten + "）"] : []),
  ].join("\n");
}

/** 実測用: Gemini 応答の usageMetadata を記録する入れ物（app_qa_search_events に保存） */
type GeminiUsage = {
  model: string;
  prompt_tokens: number;
  output_tokens: number;
  thought_tokens: number;
  calls: number;
};

function newGeminiUsage(): GeminiUsage {
  return { model: GEMINI_ANSWER_MODEL, prompt_tokens: 0, output_tokens: 0, thought_tokens: 0, calls: 0 };
}

function addUsageMetadata(usage: GeminiUsage | undefined, meta: unknown): void {
  if (!usage || !meta || typeof meta !== "object") return;
  const m = meta as Record<string, unknown>;
  const n = (v: unknown) => (Number.isFinite(Number(v)) ? Math.max(0, Math.floor(Number(v))) : 0);
  usage.prompt_tokens += n(m.promptTokenCount);
  usage.output_tokens += n(m.candidatesTokenCount);
  usage.thought_tokens += n(m.thoughtsTokenCount);
  usage.calls += 1;
}

async function summarizeAnswer(
  query: string,
  answerContext: string,
  usage?: GeminiUsage,
  signal?: AbortSignal,
  lite = false,
  history: ChatTurn[] = [],
  rewritten = "",
  loanPolicy = false
): Promise<string> {
  const trimmed = answerContext.trim();
  if (!trimmed) return REFUSAL;

  const apiKey = (Deno.env.get("GEMINI_API_KEY") || "").trim();
  if (!apiKey) throw new Error("Missing env: GEMINI_API_KEY");

  const call = (url: string) => fetch(`${url}?key=${encodeURIComponent(apiKey)}`, {
    method: "POST",
    signal,
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      contents: [{ role: "user", parts: [{ text: buildAnswerPrompt(query, trimmed, history, rewritten, loanPolicy) }] }],
      generationConfig: {
        temperature: 0.2,
        maxOutputTokens: 8192,
      },
    }),
  });
  let response: Response | null = null;
  if (lite && /^[a-z0-9.\-]{3,60}$/.test(GEMINI_LITE_MODEL)) {
    response = await call(`https://generativelanguage.googleapis.com/v1beta/models/${GEMINI_LITE_MODEL}:generateContent`);
    if (response.ok) { if (usage) usage.model = GEMINI_LITE_MODEL; }
    else { await response.text().catch(() => ""); response = null; }
  }
  if (!response) response = await call(GEMINI_GENERATE_URL);
  if (!response.ok) {
    const text = await response.text();
    throw new Error(`gemini_generation_http_${response.status}`);
  }
  const payload = await response.json();
  addUsageMetadata(usage, payload?.usageMetadata);
  const text = asString(payload?.candidates?.[0]?.content?.parts?.[0]?.text).trim();
  if (!text) throw new Error("Gemini generate response is empty");

  if (text.includes("確証が取れない") && text.length < 80) {
    return [
      "参考情報から読み取れる留意点は次のとおりです。",
      "",
      trimmed
        .split("\n\n")
        .slice(0, 8)
        .map((block, i) => {
          const lines = block.split("\n");
          const body = lines.slice(1).join(" ").slice(0, 200);
          return `${i + 1}. ${body}`;
        })
        .join("\n"),
      "",
      "※詳細は下の関連コミュニティ投稿・関連セミナー・関連LINEオプチャも確認してください。",
    ].join("\n");
  }
  return text;
}

// 調べる前の言い直し・聞き返し。軽いモデルで1回だけ。失敗したら null（今までどおりの検索に戻す）。
async function planQuery(query: string, history: ChatTurn[], usage: GeminiUsage, signal?: AbortSignal): Promise<QueryPlan | null> {
  const apiKey = (Deno.env.get("GEMINI_API_KEY") || "").trim();
  if (!apiKey) return null;
  const allowAsk = !(history.length && history[history.length - 1].answer.startsWith(CLARIFY_MARK));
  const model = /^[a-z0-9.\-]{3,60}$/.test(GEMINI_LITE_MODEL) ? GEMINI_LITE_MODEL : GEMINI_ANSWER_MODEL;
  try {
    const response = await fetch(`https://generativelanguage.googleapis.com/v1beta/models/${model}:generateContent?key=${encodeURIComponent(apiKey)}`, {
      method: "POST", signal, headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        contents: [{ role: "user", parts: [{ text: buildPlanPrompt(query, history, allowAsk) }] }],
        generationConfig: { temperature: 0, maxOutputTokens: 512, responseMimeType: "application/json" },
      }),
    });
    if (!response.ok) { await response.text().catch(() => ""); return null; }
    const payload = await response.json();
    addUsageMetadata(usage, payload?.usageMetadata);
    return parsePlan(asString(payload?.candidates?.[0]?.content?.parts?.[0]?.text), query, allowAsk);
  } catch (error) {
    if (signal?.aborted) throw error;
    return null;
  }
}

/** スレッドの元の投稿を1行で返す。DB のメイン投稿と結べていればその行、なければ LINE から取った本文。 */
async function fetchThreadRootRow(
  // deno-lint-ignore no-explicit-any
  sb: any,
  thread: OpenchatThreadInfo
): Promise<OpenchatRow | null> {
  const extra = { thread_no: thread.thread_no, thread_heading: thread.heading, is_thread_root: true };
  if (thread.root_log_id) {
    const { data, error } = await sb
      .from("line_openchat_logs")
      .select(OPENCHAT_LIST_SELECT)
      .eq("id", thread.root_log_id)
      .limit(1);
    if (error) console.warn("openchat thread root read failed", error.message);
    const row = ((data || []) as Record<string, unknown>[])[0];
    if (row) return { ...mapOpenchatRow({ ...row, similarity: 0 }), ...extra };
  }
  if (thread.root_text) {
    return {
      id: "",
      route_id: null,
      chat_title: thread.chat_title,
      chat_name: null,
      stream_type: "main",
      thread_title: null,
      posted_at: thread.root_posted_at,
      post_date: thread.root_posted_at ? thread.root_posted_at.slice(0, 10) : null,
      sender_name: thread.root_sender,
      content: buildSnippet(thread.root_text),
      similarity: 0,
      ...extra,
    };
  }
  return null;
}

function mapOpenchatRow(row: Record<string, unknown>): OpenchatRow {
  return {
    id: asString(row.id),
    route_id: asString(row.route_id) || null,
    chat_title: asString(row.chat_title) || null,
    chat_name: asString(row.chat_name) || null,
    stream_type: asString(row.stream_type) || null,
    thread_title: asString(row.thread_title) || null,
    posted_at: asString(row.posted_at) || null,
    post_date: asString(row.post_date) || null,
    sender_name: asString(row.sender_name) || null,
    content: buildSnippet(row.content),
    similarity: Number(row.similarity || 0),
  };
}

async function fetchOpenchatHits(
  // deno-lint-ignore no-explicit-any
  sb: any,
  keywordResult: PromiseLike<{data: unknown;error: unknown}>,
  embedding: number[],
  matchThreshold: number,
  openchatLimit: number
): Promise<OpenchatRow[]> {
  const [semRpc, kwRpc] = await Promise.all([
    sb.rpc("match_openchat_semantic", {
      query_embedding: embedding,
      match_threshold: matchThreshold,
      match_count: openchatLimit,
    }),
    keywordResult,
  ]);

  // A failed source is not an empty source. Do not spend a generation call on
  // silently incomplete evidence or present it as a complete search result.
  if(semRpc.error)throw new Error('match_openchat_semantic failed');
  if(kwRpc.error)throw new Error('search_openchat_keyword failed');

  const byId = new Map<string, OpenchatRow>();
  for (const row of (semRpc.data || []) as Record<string, unknown>[]) {
    const mapped = mapOpenchatRow(row);
    if (mapped.id) byId.set(mapped.id, mapped);
  }
  for (const row of (kwRpc.data || []) as Record<string, unknown>[]) {
    const mapped = mapOpenchatRow(row);
    if (!mapped.id) continue;
    const prev = byId.get(mapped.id);
    if (!prev || mapped.similarity > prev.similarity) {
      byId.set(mapped.id, mapped);
    }
  }
  return Array.from(byId.values())
    .sort((a, b) => b.similarity - a.similarity)
    .slice(0, openchatLimit);
}

/** 実トークンを列に展開。要約を呼んでいなければ null（未計測と区別する） */
function usageColumns(usage: GeminiUsage): Record<string, unknown> {
  if (usage.calls === 0) return {};
  return {
    gemini_model: usage.model,
    gemini_prompt_tokens: usage.prompt_tokens,
    gemini_output_tokens: usage.output_tokens,
    gemini_thought_tokens: usage.thought_tokens,
    gemini_calls: usage.calls,
  };
}

async function logSearchEvent(
  sb: SupabaseClient<any>,
  payload: Record<string, unknown>
): Promise<void> {
  try {
    const { error } = await sb.from("app_qa_search_events").insert(payload);
    if (error) {
      console.error("app_qa_search_events insert failed", error.message);
    }
  } catch (err) {
    console.error("app_qa_search_events insert exception", err);
  }
}

/** 意味検索で拾った投稿から、コミュニティの「融資情報1・2」を除く（lib/loanForum.ts、12/9）。
 * match_comments_semantic は分類を返さないので、拾った投稿の分類を引いて確かめる。引けなければ投稿は使わない（安全側）。 */
export async function withoutLoanForumHits(sb: SupabaseClient, rows: Array<Record<string, unknown>>, limit: number): Promise<Array<Record<string, unknown>>> {
  const ids = [...new Set(rows.map((r) => asString(r.comment_id)).filter(Boolean))];
  if (!ids.length) return [];
  const excluded = new Set<string>();
  for (let i = 0; i < ids.length; i += 100) {
    const page = await sb.from("comments").select("comment_id,forum_category").in("comment_id", ids.slice(i, i + 100));
    if (page.error) { console.warn("comments category read failed", page.error.message); return []; }
    for (const r of (page.data || []) as Array<Record<string, unknown>>) if (isExcludedForumCategory(r.forum_category)) excluded.add(asString(r.comment_id));
  }
  return rows.filter((r) => !excluded.has(asString(r.comment_id))).slice(0, limit);
}

type GluconLoanResult = { answer: string; usedSources: string; chunks: TranscriptChunk[]; posts: LoanPost[];
  sources: Array<Record<string, unknown>>; meta: Record<string, unknown> };

/** グルコンの融資情報の表。その月のグルコンが無い・字幕に融資の部分が無いときは、表ではなくその旨を返す。読めなければ null（ふつうの回答へ）。 */
async function answerGluconLoan(
  sb: SupabaseClient, query: string, gluconReq: ReturnType<typeof gluconLoanRequest> & object,
  usage: GeminiUsage, signal?: AbortSignal,
): Promise<GluconLoanResult | null> {
  const src = await sb.from("knowledge_sources").select("id,source_key,title,video_url,origin_path,content_channel,meta_json")
    .eq("content_channel", "seminar_video").eq("meta_json->>course", GLUCON_COURSE).limit(200);
  if (src.error) return null;
  const today = new Date(Date.now() + 9 * 3600000).toISOString().slice(0, 10);
  const picked = pickGluconMonth(gluconVideos((src.data || []) as Array<Record<string, unknown>>), gluconReq, today);
  const none = (answer: string, status: string): GluconLoanResult => ({ answer, usedSources: '{"comment_ids":[],"chunk_keys":[],"openchat_ids":[]}',
    chunks: [], posts: [], sources: [], meta: { status, month: gluconReq.month, year: gluconReq.year } });
  if (!picked.videos.length) {
    return none(`${gluconReq.year ? gluconReq.year + "年" : ""}${gluconReq.month ? gluconReq.month + "月の" : ""}グルコン動画がまだ登録されていません。登録済みの月を指定して、もう一度聞いてください。`, "no_video");
  }
  const date = picked.videos[0].date, month = monthLabel(date);
  const sections: Array<{ video: typeof picked.videos[number]; chunks: TranscriptChunk[] }> = [];
  for (const video of picked.videos) {
    const all: TranscriptChunk[] = [];
    for (let offset = 0; ; offset += 500) {
      const page = await sb.from("knowledge_chunks").select("chunk_key,source_id,start_sec,end_sec,content")
        .eq("source_id", video.id).order("start_sec").range(offset, offset + 499);
      if (page.error) return null;
      all.push(...(page.data || []).map((r: Record<string, unknown>) => ({ chunk_key: asString(r.chunk_key), source_id: Number(r.source_id),
        start_sec: asNullableNumber(r.start_sec), end_sec: asNullableNumber(r.end_sec), content: fixLoanMishearing(asString(r.content)) })));
      if ((page.data || []).length < 500) break;
    }
    const section = loanSection(all);
    if (section.chunks.length) sections.push({ video, chunks: section.chunks });
  }
  const chunks = sections.flatMap((s) => s.chunks);
  if (!chunks.length) return { ...none(`${month}のグルコン動画の字幕から、融資情報の部分を見つけられませんでした。`, "no_section"), sources: [] };
  const range = postPeriod(date, picked.previousDate);
  const period = periodLabel(range);
  // 12/9 第5回運営協議: コミュニティの「融資情報1・2」は AIナビの根拠に使わない（lib/loanForum.ts）。表はグルコン動画の字幕だけで作る。
  const posts: LoanPost[] = [];
  const chosen = pickLoanPosts(posts, bankNames(chunks.map((c) => c.content).join("\n")));
  const generated = await generateText(buildGluconLoanPrompt(month, picked.videos, sections, chosen, period), usage, signal, 32768);
  const answer = gluconLoanAnswer(month, generated.text, picked.videos, period, chosen.length, generated.truncated);
  return { answer, chunks, posts: chosen,
    usedSources: JSON.stringify({ comment_ids: chosen.map((p) => p.comment_id), chunk_keys: chunks.map((c) => c.chunk_key), openchat_ids: [] }),
    sources: picked.videos.map((v) => { const row = (src.data || []).find((r: Record<string, unknown>) => Number(r.id) === v.id) as Record<string, unknown>;
      return { id: v.id, source_key: asString(row?.source_key), title: asString(row?.title), video_url: asString(row?.video_url) || null,
        origin_path: asString(row?.origin_path) || null, content_channel: asString(row?.content_channel) || null }; }),
    meta: { status: "ok", month: date.slice(0, 7), source_ids: picked.videos.map((v) => v.id), section_chunks: chunks.length,
      section_start_sec: chunks[0].start_sec, posts_in_period: posts.length, posts_used: chosen.length, truncated: generated.truncated } };
}

/** 表など決まった形の出力用。今の回答モデルで1回だけ呼ぶ。
 * 12/9 本番確認: 考える分（約1.6万トークン）が出力の上限を使い切り、表が途中で切れた。
 * 考える量を少なくし（thinkingLevel=low）、上限を広げる。設定が通らないモデルなら設定なしで1回だけ呼び直す。
 * それでも上限で止まったら、途中で切れたことを返す（truncated）。 */
export async function generateText(prompt: string, usage: GeminiUsage, signal: AbortSignal | undefined, maxOutputTokens: number): Promise<{ text: string; truncated: boolean }> {
  const apiKey = (Deno.env.get("GEMINI_API_KEY") || "").trim();
  if (!apiKey) throw new Error("Missing env: GEMINI_API_KEY");
  const call = (thinking: boolean) => fetch(`${GEMINI_GENERATE_URL}?key=${encodeURIComponent(apiKey)}`, {
    method: "POST", signal, headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ contents: [{ role: "user", parts: [{ text: prompt }] }],
      generationConfig: { temperature: 0.1, maxOutputTokens, ...(thinking ? { thinkingConfig: { thinkingLevel: "low" } } : {}) } }),
  });
  let response = await call(true);
  if (response.status === 400) { await response.text().catch(() => ""); response = await call(false); }
  if (!response.ok) { await response.text().catch(() => ""); throw new Error(`gemini_generation_http_${response.status}`); }
  const payload = await response.json();
  addUsageMetadata(usage, payload?.usageMetadata);
  const candidate = payload?.candidates?.[0];
  const text = asString(candidate?.content?.parts?.map((p: { text?: unknown }) => asString(p?.text)).join("")).trim();
  if (!text) throw new Error("Gemini generate response is empty");
  return { text, truncated: asString(candidate?.finishReason) === "MAX_TOKENS" };
}

export async function handleSemanticSearch(req: Request): Promise<Response> {
  if (req.method === "OPTIONS") {
    return new Response("ok", { headers: corsHeaders() });
  }
  if (req.method !== "POST") {
    return json({ errorMessage: "method_not_allowed" }, 405);
  }

  const body = (await req.json().catch(() => null)) as SemanticSearchRequest | null;
  if (!(await isAuthorized(req, body))) {
    return json({ errorMessage: "forbidden" }, 403);
  }

  const query = asString(body?.query).trim();
  const listOpenchat = body?.list_openchat === true;
  const history = normalizeHistory(body?.history);
  const searchQuery = contextualSearchQuery(query, history);

  if (!query && !listOpenchat) {
    return json({
      answer: REFUSAL,
      usedSources: '{"comment_ids":[],"chunk_keys":[],"openchat_ids":[]}',
      relatedComments: [],
      relatedChunks: [],
      relatedSources: [],
      relatedOpenchat: [],
      answerContext: "",
      hitCount: 0,
    });
  }

  const supabaseUrl = (Deno.env.get("SUPABASE_URL") || "").trim();
  const serviceKey = (Deno.env.get("SUPABASE_SERVICE_ROLE_KEY") || "").trim();
  if (!supabaseUrl || !serviceKey) {
    return json({ errorMessage: "Missing env: SUPABASE_URL or SUPABASE_SERVICE_ROLE_KEY" }, 500);
  }
  const sb = createClient(supabaseUrl, serviceKey, {
    auth: { persistSession: false, autoRefreshToken: false },
    global:{fetch:(input,init)=>fetch(input,{...init,signal:req.signal})},
  });

  const sessionId = asString(body?.session_id) || null;
  const userId = asString(body?.user_id) || null;
  const baseEvent = {
    search_mode: listOpenchat ? "openchat_list" : "semantic",
    query_text: (query || asString(body?.chat_title)).slice(0, 2000),
    session_id: sessionId,
    user_id: userId,
  };

  // Phase 14-1: emergency kill switch (no redeploy needed)
  if ((Deno.env.get("SEMANTIC_SEARCH_DISABLED") || "").trim() === "1" && !listOpenchat) {
    await logSearchEvent(sb, {
      ...baseEvent,
      result_status: "disabled",
      error_message: "SEMANTIC_SEARCH_DISABLED=1",
    });
    return json(
      {
        errorMessage:
          "意味検索は一時停止中です。通常検索（意味検索モードOFF）をご利用ください",
        code: "semantic_disabled",
      },
      503
    );
  }

  const geminiUsage = newGeminiUsage();
  let embeddingProviderCalls=0;
  // 限定オプチャの判定は先に始めておき、オプチャを返す直前で待つ（失敗しても見せない側に倒れるだけで止めない）
  const hiddenP = openchatHiddenFor(sb, req, body);
  try {
    const openchatLimit = Math.max(
      1,
      Math.min(MAX_OPENCHAT_LIMIT, Number(body?.openchat_limit ?? DEFAULT_OPENCHAT_LIMIT))
    );

    // 一覧／KW ブラウズ（意味検索タブ用・シークレット必須は isAuthorized 済み）
    if (listOpenchat) {
      const openchatId =
        asString(body?.openchat_id).trim() ||
        (looksLikeOpenchatId(query) ? query.trim() : "");

      // 「DBで見る」: id は本文 KW に出ないため、eq で1件取得する
      if (openchatId) {
        const { data, error } = await sb
          .from("line_openchat_logs")
          .select(OPENCHAT_LIST_SELECT)
          .eq("ingest_status", "ready")
          .eq("id", openchatId)
          .limit(1);
        if (error) throw new Error(`openchat by id failed: ${error.message}`);
        let relatedOpenchat = filterOpenchatRows(((data || []) as Record<string, unknown>[]).map((row) =>
          mapOpenchatRow({ ...row, similarity: 0 })
        ), await hiddenP);
        if (body?.with_threads === true) relatedOpenchat = await attachThreadNumbers(sb, relatedOpenchat);
        await logSearchEvent(sb, {
          ...baseEvent,
          query_text: openchatId.slice(0, 2000),
          comment_hit_count: 0,
          chunk_hit_count: 0,
          result_status: "ok",
          used_sources: JSON.stringify({ openchat_ids: relatedOpenchat.map((r) => r.id) }),
        });
        return json({
          relatedOpenchat,
          hitCount: relatedOpenchat.length,
          meta: {
            openchatHitCount: relatedOpenchat.length,
            mode: "by_id",
            openchatId,
          },
        });
      }

      // スレッドごとに読む（番号を押したとき）: そのスレッドの書き込みを古い順に
      const threadNo = Number(body?.thread_no || 0);
      const threadChat = asString(body?.chat_title).trim();
      if (Number.isInteger(threadNo) && threadNo > 0 && threadChat) {
        const { data: tData, error: tError } = await sb
          .from("qa_openchat_threads")
          .select(OPENCHAT_THREAD_SELECT)
          .eq("chat_title", threadChat)
          .eq("thread_no", threadNo)
          .limit(1);
        if (tError) throw new Error(`openchat thread lookup failed: ${tError.message}`);
        const thread = filterOpenchatRows(((tData || []) as Record<string, unknown>[]).map(mapThreadInfo), await hiddenP)[0] || null;
        let threadRows: OpenchatRow[] = [];
        if (thread) {
          const { data: rData, error: rError } = await sb
            .from("line_openchat_logs")
            .select(OPENCHAT_LIST_SELECT)
            .eq("ingest_status", "ready")
            .eq("stream_type", "thread")
            .eq("chat_title", thread.chat_title)
            .eq("thread_title", thread.thread_key)
            .order("posted_at", { ascending: true, nullsFirst: false })
            .limit(500);
          if (rError) throw new Error(`openchat thread rows failed: ${rError.message}`);
          threadRows = ((rData || []) as Record<string, unknown>[]).map((row) => ({
            ...mapOpenchatRow({ ...row, similarity: 0 }),
            thread_no: thread.thread_no,
            thread_heading: thread.heading,
          }));
          const root = await fetchThreadRootRow(sb, thread);
          if (root) threadRows = [root, ...threadRows];
        }
        await logSearchEvent(sb, {
          ...baseEvent,
          query_text: `thread:${threadChat}#${threadNo}`.slice(0, 2000),
          comment_hit_count: 0,
          chunk_hit_count: 0,
          result_status: "ok",
          used_sources: JSON.stringify({ openchat_ids: threadRows.map((r) => r.id) }),
        });
        return json({
          relatedOpenchat: threadRows,
          hitCount: threadRows.length,
          meta: { openchatHitCount: threadRows.length, mode: "thread", thread },
        });
      }

      let q = sb
        .from("line_openchat_logs")
        .select(OPENCHAT_LIST_SELECT)
        .eq("ingest_status", "ready")
        .order("posted_at", { ascending: false, nullsFirst: false })
        .limit(Math.min(200, openchatLimit * 5));
      const titleFilter = asString(body?.chat_title).trim();
      if (body?.only_attachments === true) q = q.eq("source_system", "line_openchat_attachment");
      if (titleFilter) {
        q = q.ilike("chat_title", `%${titleFilter}%`);
      }
      if (query) {
        const literal=query.replace(/\\/g,"\\\\").replace(/"/g,'\\"');
        // id.eq も併用（oc_ 以外の旧 id や手貼り対策）
        q = q.or(
          `id.eq."${literal}",content.ilike."%${literal}%",chat_title.ilike."%${literal}%",sender_name.ilike."%${literal}%",thread_title.ilike."%${literal}%"`
        );
      }
      const { data, error } = await q;
      if (error) throw new Error(`openchat list failed: ${error.message}`);
      let relatedOpenchat = filterOpenchatRows(((data || []) as Record<string, unknown>[]).map((row) =>
        mapOpenchatRow({ ...row, similarity: 0 })
      ), await hiddenP);
      if (body?.with_threads === true) relatedOpenchat = await attachThreadNumbers(sb, relatedOpenchat);
      await logSearchEvent(sb, {
        ...baseEvent,
        comment_hit_count: 0,
        chunk_hit_count: 0,
        result_status: "ok",
        used_sources: JSON.stringify({ openchat_ids: relatedOpenchat.map((r) => r.id) }),
      });
      return json({
        relatedOpenchat,
        hitCount: relatedOpenchat.length,
        meta: { openchatHitCount: relatedOpenchat.length, mode: "list" },
      });
    }

    const commentLimit = Math.max(
      1,
      Math.min(MAX_COMMENT_LIMIT, Number(body?.comment_limit ?? DEFAULT_COMMENT_LIMIT))
    );
    const chunkLimit = Math.max(
      1,
      Math.min(MAX_CHUNK_LIMIT, Number(body?.chunk_limit ?? DEFAULT_CHUNK_LIMIT))
    );
    const matchThreshold = Number.isFinite(Number(body?.match_threshold))
      ? Number(body?.match_threshold)
      : DEFAULT_MATCH_THRESHOLD;
    const skipAnswer = body?.skip_answer === true;
    const liteAnswer = body?.answer_tier === "lite";

    // 「2026年11月のグルコンの融資情報を一覧にして」→ 運営の一覧と同じ列の表で答える（スイッチ glucon_loan_table、2026-12-09）。
    const gluconReq = body?.glucon_loan_table === true && !skipAnswer ? gluconLoanRequest(query) : null;
    if (gluconReq) {
      const loan = await answerGluconLoan(sb, query, gluconReq, geminiUsage, req.signal);
      if (loan) {
        await logSearchEvent(sb, {...baseEvent, comment_hit_count: loan.posts.length, chunk_hit_count: loan.chunks.length,
          answer_comment_count: loan.posts.length, answer_chunk_count: loan.chunks.length, used_sources: loan.usedSources,
          result_status: 'ok', ...usageColumns(geminiUsage), meta: {glucon_loan: loan.meta}});
        return json({answer: loan.answer, usedSources: loan.usedSources, relatedComments: [], relatedOpenchat: [],
          relatedChunks: [], relatedSources: loan.sources, referenceLabels: {}, referenceSelection: 'provided-context',
          answerModel: geminiUsage.calls ? geminiUsage.model : '', restrictedUsed: false, hitCount: loan.chunks.length + loan.posts.length,
          meta: {answerChunkCount: loan.chunks.length, answerCommentCount: loan.posts.length, answerOpenchatCount: 0, embeddingProviderCalls: 0}});
      }
    }

    // 融資情報1・2を外す・決まった答えは、raimo-auth が loan_policy を付けた人（運営・松野さん、lib/loanForum.ts）だけ。
    const loanPolicy = body?.loan_policy === true;
    // "最新の融資情報そのもの"を求める質問には、決まった文面だけを返す（12/9 第5回運営協議。AIは呼ばない）。講座動画の中の融資の話は対象外。
    // 融資の事例・体験を聞く質問は通常どおり答え、末尾に1行を添える（12/10 松野さん決定「中」）。
    const loanCase = loanPolicy && !skipAnswer && isLoanCaseRequest(query);
    if (loanPolicy && !skipAnswer && isLoanInfoRequest(query)) {
      const empty = '{"comment_ids":[],"chunk_keys":[],"openchat_ids":[]}';
      await logSearchEvent(sb, {...baseEvent, comment_hit_count: 0, chunk_hit_count: 0, answer_comment_count: 0, answer_chunk_count: 0,
        used_sources: empty, result_status: 'ok', ...usageColumns(geminiUsage), meta: {loan_info_excluded: 'rule'}});
      return json({answer: LOAN_INFO_EXCLUDED_ANSWER, usedSources: empty, relatedComments: [], relatedOpenchat: [], relatedChunks: [],
        relatedSources: [], referenceLabels: {}, referenceSelection: 'provided-context', answerModel: '', restrictedUsed: false, hitCount: 0,
        meta: {answerChunkCount: 0, answerCommentCount: 0, answerOpenchatCount: 0, embeddingProviderCalls: 0, loanInfoExcluded: true}});
    }

    // A named lesson is an identity constraint, not a similarity hint. Resolve it
    // before query rewriting so that the title/URL cannot be lost in a plan.
    const choicesOn = body?.lesson_choices === true;
    if ((body?.named_lesson_summary === true || choicesOn) && !skipAnswer) {
      const catalogue: Array<Record<string, unknown>> = [];
      for (let offset = 0; ; offset += 500) {
        const page = await sb.from('knowledge_sources')
          .select('id,source_key,title,video_url,origin_path,content_channel,meta_json')
          .eq('content_channel', 'seminar_video').order('id').range(offset, offset + 499);
        if (page.error) throw new Error('named lesson catalogue unavailable');
        catalogue.push(...(page.data || []));
        if ((page.data || []).length < 500) break;
      }
      const selectedId = choicesOn ? body.lesson_source_id : undefined;
      const selected = selectedId === undefined ? undefined : catalogue.find(row => Number(row.id) === selectedId);
      const target = selectedId === undefined ? resolveNamedLesson(query, catalogue) : {
        requested:true, rows:selected ? catalogue.filter(row => lessonIdentity(row) === lessonIdentity(selected)) : [],
      };
      const lookup = VIDEO_WORD_RE.test(query) && (FIND_WORD_RE.test(query) || /あった|覚えて|思い出|だった/.test(query));
      const vagueSummary = VIDEO_WORD_RE.test(query) && /要約|まとめて/.test(query);
      const identities = new Set(target.rows.map(lessonIdentity));
      if (choicesOn && selectedId === undefined && (identities.size > 1 || (!identities.size && (lookup || vagueSummary || target.requested)) || (lookup && /探|一覧|おすすめ/.test(query) && !/要約|まとめて/.test(query)))) {
        const choices = await chooseLessons(sb, catalogue, target, query, lookup, history.at(-1)?.question || '');
        const answer = choices.length ? 'どの講座をお探しですか？\n\n'+choices.map(videoLine).join('\n')
          : '講座を絞り込めませんでした。覚えているテーマやタイトルの一部を教えてください。';
        await logSearchEvent(sb,{...baseEvent,result_status:'ok',comment_hit_count:0,chunk_hit_count:0,meta:{lesson_choices:choices.length}});
        return json({answer,lessonChoices:choices.map(({id,title,course})=>({id,title,course})),clarification:true,hitCount:choices.length});
      }
      if (target.requested) {
        const sources = target.rows;
        // Multiple videos in one lesson are allowed; different lessons need clarification.
        const lessons = choicesOn ? new Set(sources.map(lessonIdentity)) : new Set(sources.map(s => {
          const m = sourceMeta(s);
          return asString(m.lesson_slug) || asString(m.lesson_url) || asString(s.source_key);
        }));
        let chunks: ChunkRow[] = [], partial = false;
        if (lessons.size === 1) {
          const ids = sources.map(s => Number(s.id));
          const all: ChunkRow[] = [];
          for (let offset = 0; ; offset += 500) {
            const page = await sb.from('knowledge_chunks')
              .select('chunk_key,source_id,start_sec,end_sec,speaker,content')
              .in('source_id', ids).order('source_id').order('start_sec').order('chunk_key').range(offset, offset + 499);
            if (page.error) throw new Error('named lesson transcript unavailable');
            all.push(...(page.data || []).map((r: Record<string, unknown>) => ({
              chunk_key: asString(r.chunk_key), source_id: asNullableNumber(r.source_id),
              start_sec: asNullableNumber(r.start_sec), end_sec: asNullableNumber(r.end_sec),
              speaker: asString(r.speaker) || null, content: asString(r.content), similarity: 1,
              source_key: asString(sources.find(s => Number(s.id) === Number(r.source_id))?.source_key),
            })));
            if ((page.data || []).length < 500) break;
          }
          const excerpts = lessonExcerpts(all);
          chunks = excerpts.rows; partial = excerpts.partial;
        }
        const sourceMap = new Map(sources.map(s => [Number(s.id), s]));
        const notice = '指定された講座の登録済み字幕をもとにまとめます。字幕の欠落・聞き間違いがある可能性があります。'
          + (partial ? '長いため全体から抜粋した範囲の要約です。' : '');
        const context = '[指定講座] この講座の字幕だけを根拠に回答する。別の講座・一般知識で補わない。字幕だけで確認できない内容や動画全体の網羅性は断定しない。\n'
          + buildAnswerContext([], chunks, sourceMap, [], true, 60000);
        const answer = chunks.length
          ? notice + '\n\n' + await summarizeAnswer(query, context, geminiUsage, req.signal, false, [])
          : lessons.size > 1 ? '指定に合う講座が複数あります。正確な講座名かWeStudyのレッスンURLを教えてください。'
          : sources.length ? '指定の講座は見つかりましたが、要約に使える字幕が登録されていません。'
          : '指定の講座を特定できませんでした。正確な講座名かWeStudyのレッスンURLを教えてください。';
        const referenceLabels = labelAnswerSources([], chunks, []);
        const usedSources = JSON.stringify({comment_ids: [], chunk_keys: chunks.map(c => c.chunk_key), openchat_ids: []});
        await logSearchEvent(sb, {...baseEvent, comment_hit_count: 0, chunk_hit_count: chunks.length,
          answer_comment_count: 0, answer_chunk_count: chunks.length, used_sources: usedSources,
          result_status: 'ok', ...usageColumns(geminiUsage),
          meta: {named_lesson_summary: {source_ids: sources.map(s => s.id), partial, status: chunks.length ? 'resolved' : 'unresolved'}}});
        return json({answer, usedSources, relatedComments: [], relatedOpenchat: [],
          relatedChunks: attachReferenceLabels(chunks.map(c => ({...c, content: buildSnippet(c.content, 240)})), 'chunk_key', referenceLabels.chunks),
          relatedSources: sources.map(({meta_json: _meta, ...s}) => s), referenceLabels,
          referenceSelection: 'provided-context', answerModel: geminiUsage.calls ? geminiUsage.model : '',
          restrictedUsed: false, hitCount: chunks.length, namedLessonSummary: true,
          meta: {answerChunkCount: chunks.length, answerCommentCount: 0, answerOpenchatCount: 0, embeddingProviderCalls: 0}});
      }
    }

    // 調べる前に、省略を補った質問に言い直す。意図が読めなければ調べずに聞き返す（chat_context の人だけ）。
    let plan: QueryPlan | null = null;
    if (body?.clarify === true && !skipAnswer) {
      plan = await planQuery(query, history, geminiUsage, req.signal);
      if (plan?.action === "ask") {
        const answer = clarificationAnswer(plan);
        await logSearchEvent(sb, { ...baseEvent, comment_hit_count: 0, chunk_hit_count: 0, result_status: "ok",
          used_sources: '{"comment_ids":[],"chunk_keys":[],"openchat_ids":[]}', ...usageColumns(geminiUsage), meta: { clarification: true } });
        return json({ answer, clarification: true, usedSources: '{"comment_ids":[],"chunk_keys":[],"openchat_ids":[]}',
          relatedComments: [], relatedChunks: [], relatedSources: [], relatedOpenchat: [], referenceLabels: {}, referenceSelection: "provided-context",
          answerModel: geminiUsage.calls > 0 ? geminiUsage.model : "", hitCount: 0 });
      }
    }
    const vectorQuery = plan ? plan.searchQuery : searchQuery;
    const finderOn = body?.video_finder === true;
    const finderKeywords = skipAnswer || !finderOn ? null : videoFinderKeywords(query);
    const finderResult = finderKeywords
      ? findVideosByTitle(sb, finderKeywords).catch(() => ({ matches: [] as VideoMatch[], rows: [] as Array<Record<string, unknown>>, talk: [] as VideoMatch[] }))
      : Promise.resolve({ matches: [] as VideoMatch[], rows: [] as Array<Record<string, unknown>>, talk: [] as VideoMatch[] });

    // Keyword retrieval does not depend on the vector. Start it immediately,
    // while retaining its rejection for the eventual join (including embed failure).
    const retrievalStarted=performance.now();
    const keywordResult=Promise.resolve(sb.rpc("search_openchat_keyword", {
      query_text: (plan ? plan.searchQuery : query).slice(0, 80), match_count: openchatLimit,
    }));
    void keywordResult.catch(()=>{});
    const embeddingStarted=performance.now();
    const cached=await queryEmbeddingCache.get(await embeddingKey(GEMINI_EMBED_MODEL,'RETRIEVAL_QUERY',GEMINI_EMBED_DIM,vectorQuery),
      signal=>{embeddingProviderCalls++;return embedQuery(vectorQuery,signal);},req.signal);
    const embedding=cached.values;
    const embeddingMs=Math.round(performance.now()-embeddingStarted);

    // Only the chunk result is needed to resolve video titles/URLs. Do not
    // serialize that read behind unrelated comment or LINE queries.
    const chunkPipeline=(async()=>{
      const chunksRpc=await sb.rpc("match_chunks_semantic", {
        query_embedding: embedding, match_threshold: matchThreshold, match_count: chunkLimit,
      });
      if(chunksRpc.error)throw new Error(`match_chunks_semantic failed: ${chunksRpc.error.message}`);
      const chunkRowsRaw: ChunkRow[] = (chunksRpc.data || []).map((row: Record<string, unknown>) => ({
        chunk_key: asString(row.chunk_key),
        source_id: asNullableNumber(row.source_id),
        start_sec: asNullableNumber(row.start_sec),
        end_sec: asNullableNumber(row.end_sec),
        speaker: asString(row.speaker) || null,
        content: buildSnippet(row.content),
        similarity: Number(row.similarity || 0),
      }));

      const sourceIds = Array.from(
        new Set(
          chunkRowsRaw
            .map((row) => row.source_id)
            .filter((value): value is number => typeof value === "number")
        )
      );

      let relatedSources: Array<Record<string, unknown>> = [];
      if (sourceIds.length > 0) {
        const { data: sources, error } = await sb
          .from("knowledge_sources")
          .select("id,source_key,title,video_url,origin_path,content_channel")
          .in("id", sourceIds);
        if (error) throw new Error(`knowledge_sources fetch failed: ${error.message}`);
        relatedSources = (sources || []).map((row: Record<string, unknown>) => ({
          id: Number(row.id),
          source_key: asString(row.source_key),
          title: asString(row.title),
          video_url: asString(row.video_url) || null,
          origin_path: asString(row.origin_path) || null,
          content_channel: asString(row.content_channel) || null,
        }));
      }

      return {chunkRowsRaw,relatedSources};
    })();
    const [commentsRpc, chunkData, openchatRowsRaw] = await Promise.all([
      sb.rpc("match_comments_semantic", {
        // 融資情報1・2を後で除くので、その分を見込んで多めに取る（除いた後に commentLimit 件まで）
        query_embedding: embedding, match_threshold: matchThreshold, match_count: loanPolicy ? Math.min(MAX_COMMENT_LIMIT * 2, commentLimit * 2) : commentLimit,
      }),
      chunkPipeline,
      fetchOpenchatHits(sb, keywordResult, embedding, matchThreshold, openchatLimit),
    ]);
    if(commentsRpc.error)throw new Error(`match_comments_semantic failed: ${commentsRpc.error.message}`);
    const commentHits = loanPolicy
      ? await withoutLoanForumHits(sb, (commentsRpc.data || []) as Array<Record<string, unknown>>, commentLimit)
      : (commentsRpc.data || []) as Array<Record<string, unknown>>;
    const openchatVisible = filterOpenchatRows(openchatRowsRaw, await hiddenP);
    const openchatRows = body?.with_threads === true ? await attachThreadNumbers(sb, openchatVisible) : openchatVisible;
    const commentRows: CommentRow[] = commentHits.map((row: Record<string, unknown>) => ({
      source_type: asString(row.source_type) || null,
      comment_id: asString(row.comment_id) || null,
      posted_at: asString(row.posted_at) || null,
      author_name: asString(row.author_name) || null,
      content: buildSnippet(row.content),
      similarity: Number(row.similarity || 0),
    }));
    const {chunkRowsRaw,relatedSources}=chunkData;

    const sourceById = new Map<number, Record<string, unknown>>();
    for (const source of relatedSources) {
      sourceById.set(Number(source.id), source);
    }

    const relatedChunks: ChunkRow[] = chunkRowsRaw.map((row) => ({
      ...row,
      source_key:
        row.source_id != null
          ? asString(sourceById.get(row.source_id)?.source_key) || null
          : null,
    }));

    const openchatsForAnswer = openchatRows
      .slice()
      .sort((a, b) => b.similarity - a.similarity)
      .slice(0, Math.min(liteAnswer ? LITE_LIMITS.openchats : ANSWER_OPENCHAT_LIMIT, openchatRows.length));

    const commentsForAnswer = mergeSimilarityAndRecency(
      commentRows,
      Math.min(liteAnswer ? LITE_LIMITS.comments : ANSWER_COMMENT_LIMIT, commentRows.length),
      commentKey,
      recencyScore
    );
    let chunksForAnswer = relatedChunks
      .slice()
      .sort((a, b) => b.similarity - a.similarity)
      .slice(0, Math.min(liteAnswer ? LITE_LIMITS.chunks : ANSWER_CHUNK_LIMIT, relatedChunks.length));

    const finder = await finderResult;
    if (finder.matches.length) {
      for (const row of finder.rows) {
        const id = Number(row.id);
        if (!sourceById.has(id)) {
          const src = { id, source_key: asString(row.source_key), title: asString(row.title), video_url: asString(row.video_url) || null,
            origin_path: asString(row.origin_path) || null, content_channel: asString(row.content_channel) || null };
          sourceById.set(id, src);
          relatedSources.push(src);
        }
      }
      const already = new Set(chunksForAnswer.map((row) => Number(row.source_id)));
      const extra = (await videoFinderChunks(sb, finder.matches, already)).map((row) => ({
        ...row, source_key: asString(sourceById.get(Number(row.source_id))?.source_key) || null }));
      const known = new Set(relatedChunks.map((row) => row.chunk_key));
      extra.forEach((row) => { if (!known.has(row.chunk_key)) relatedChunks.push(row); });
      chunksForAnswer = [...extra, ...chunksForAnswer.filter((row) => !extra.some((e) => e.chunk_key === row.chunk_key))];
    }
    const talkShown = finder.talk.slice(0, videoFinderTalkLimit(finder.matches.length));
    const finderNote = finder.matches.length || talkShown.length
      ? `[講座一覧] この質問は講座動画を探す依頼です。${finder.matches.length ? `タイトルが合う講座動画: ${finder.matches.slice(0, VIDEO_FINDER_LIST_LIMIT).map((m) => m.title).join(" / ")}。` : ""}${talkShown.length ? `話の中でその言葉が出てくる講座動画: ${talkShown.map((m) => m.title).join(" / ")}。` : ""}一覧は画面で回答の最初に表示されるので、本文では各動画で何を話しているかを動画ごとに短く紹介すること。\n\n`
      : "";
    const answerContext = finderNote + buildAnswerContext(
      commentsForAnswer,
      chunksForAnswer,
      sourceById,
      openchatsForAnswer,
      finderOn
    );
    const retrievalMs=Math.round(performance.now()-retrievalStarted);
    const answerBody = skipAnswer ? "" : await summarizeAnswer(query, answerContext, geminiUsage, req.signal, liteAnswer, history, plan ? plan.searchQuery : "", loanPolicy && !loanCase);

    // 事例・体験の質問は印の規則をプロンプトに入れない（決まった答えにしない）。万一印が出ても文面から消す。
    const marked = loanPolicy && !loanCase ? applyLoanInfoMarker(answerBody)
      : { answer: loanCase ? answerBody.split(LOAN_INFO_MARKER).join("").trim() : answerBody, excluded: false };
    const shownBody = loanCase ? withLoanCaseFooter(marked.answer) : marked.answer;
    const answer = marked.excluded ? marked.answer
      : shownBody ? videoFinderHeader(finder.matches, finderKeywords || [], finder.talk) + shownBody : shownBody;
    const referenceLabels=labelAnswerSources(commentsForAnswer,chunksForAnswer,openchatsForAnswer);
    const knownLabels=new Set([...Object.values(referenceLabels.comments),...Object.values(referenceLabels.chunks),...Object.values(referenceLabels.openchats)]);
    const mentioned=mentionedSourceLabels(answer,knownLabels);
    chunksForAnswer.forEach(row=>{
      const title=displaySourceTitle(asString(sourceById.get(Number(row.source_id))?.title));
      if(title && answer.includes(title) && answer.includes(formatMmSs(row.start_sec)))mentioned.add(referenceLabels.chunks[row.chunk_key]);
    });
    const hasMentioned=mentioned.size>0;
    // 決まった文面に差し替えた時は、根拠を出さない（回答の下の参考情報も空にする）
    const usedSources = marked.excluded ? '{"comment_ids":[],"chunk_keys":[],"openchat_ids":[]}' : JSON.stringify({
      comment_ids: commentsForAnswer.filter(row=>!hasMentioned||mentioned.has(referenceLabels.comments[asString(row.comment_id)])).map((row) => asString(row.comment_id)).filter(Boolean),
      chunk_keys: chunksForAnswer.filter(row=>!hasMentioned||mentioned.has(referenceLabels.chunks[asString(row.chunk_key)])).map((row) => asString(row.chunk_key)).filter(Boolean),
      openchat_ids: openchatsForAnswer.filter(row=>!hasMentioned||mentioned.has(referenceLabels.openchats[asString(row.id)])).map((row) => asString(row.id)).filter(Boolean),
    });

    const commentsForUi = orderCommentsForUi(commentRows);
    const relatedCommentsForClient = commentsForUi.map((row) => ({
      ...row,
      content: buildSnippet(row.content, 240),
    }));
    const relatedChunksForClient = relatedChunks.map((row) => ({
      ...row,
      content: buildSnippet(row.content, 240),
    }));
    const relatedOpenchatForClient = openchatRows.map((row) => ({
      ...row,
      content: buildSnippet(row.content, 240),
    }));

    await logSearchEvent(sb, {
      ...baseEvent,
      comment_hit_count: commentRows.length,
      chunk_hit_count: relatedChunks.length,
      answer_comment_count: commentsForAnswer.length,
      answer_chunk_count: chunksForAnswer.length,
      match_threshold: matchThreshold,
      used_sources: usedSources,
      result_status: "ok",
      ...usageColumns(geminiUsage),
      meta:{...(marked.excluded?{loan_info_excluded:'model'}:{}),...(loanCase?{loan_case_footer:true}:{}),...(plan?{rewritten_query:plan.searchQuery}:{}),...(finderKeywords?{video_finder:{keywords:finderKeywords,matched:finder.matches.slice(0,VIDEO_FINDER_LIST_LIMIT).map((m)=>m.id),...(talkShown.length?{talk:talkShown.map((m)=>m.id)}:{})}}:{}),embedding_cache_hit:cached.cacheHit,embedding_ms:embeddingMs,embedding_provider_calls:embeddingProviderCalls,retrieval_ms:retrievalMs},
    });

    return json({
      answer,
      usedSources,
      relatedComments: marked.excluded ? [] : attachReferenceLabels(relatedCommentsForClient,"comment_id",referenceLabels.comments),
      relatedChunks: marked.excluded ? [] : attachReferenceLabels(relatedChunksForClient,"chunk_key",referenceLabels.chunks),
      relatedSources: marked.excluded ? [] : relatedSources,
      relatedOpenchat: marked.excluded ? [] : attachReferenceLabels(relatedOpenchatForClient,"id",referenceLabels.openchats),
      referenceLabels: marked.excluded ? {} : referenceLabels,
      referenceSelection:hasMentioned?"mentioned":"provided-context",
      // (2) 評価と結び付けるため、実際に答えたモデルを返す（要約を呼ばなかったときは空）。11/11
      answerModel: geminiUsage.calls>0?geminiUsage.model:"",
      // 限定オプチャを使った答えは、見てよい人だけのもの。同じ質問の使い回しに保存させない（2026-11-18）。
      restrictedUsed: openchatRows.some(isRestrictedOpenchat),
      hitCount: commentRows.length + relatedChunks.length + openchatRows.length,
      meta: {
        embeddingProviderCalls,
        retrievalMs,
        embeddingCacheHit:cached.cacheHit,
        embeddingMs,
        commentHitCount: commentRows.length,
        chunkHitCount: relatedChunks.length,
        openchatHitCount: openchatRows.length,
        answerCommentCount: commentsForAnswer.length,
        answerChunkCount: chunksForAnswer.length,
        answerOpenchatCount: openchatsForAnswer.length,
        matchThreshold,
      },
    });
  } catch (error) {
    const original = error instanceof Error ? error.message : "semantic_search_failed";
    const message=/^gemini_(embedding|generation)_http_\d{3}$/.test(original)?original:(error instanceof Error?error.name:"semantic_search_failed");
    await logSearchEvent(sb, {
      ...baseEvent,
      result_status: "error",
      error_message: String(message).slice(0, 500),
      ...usageColumns(geminiUsage),
    });
    return json({ errorMessage: "意味検索を完了できませんでした。時間を置いて再試行してください。", code:"semantic_search_failed" }, 500);
  }
}
