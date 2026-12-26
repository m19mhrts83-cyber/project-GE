/**
 * 質問の予約・照会台帳（アイテム642）の MCP。ジュゲム（ChatGPT）専用。
 * - 入口: Authorization: Bearer（ASK_LEDGER_MCP_KEY_JUGEMU）。URL の鍵は受けない（履歴・ログに残るため）
 * - 台帳の鍵 ASK_LEDGER_TOKEN_JUGEMU はサーバーの環境変数だけ。返事・エラー・ログに出さない
 * - 呼ぶのは ask_direct だけ。service_role は使わない（公開鍵＋ x-ask-token）
 * - 読めない・形が違う・断られた時は isError。「聞いてよい」とは返さない
 */
import { bearerMatches } from "./obsidianReviewAgent.ts";

const MCP_KEY = "ASK_LEDGER_MCP_KEY_JUGEMU";
const LEDGER_TOKEN = "ASK_LEDGER_TOKEN_JUGEMU";
const AGENT = "jugemu";
// 他の口の鍵を使い回していたら通さない
const OTHER_KEYS = [
  LEDGER_TOKEN, "FLOWFORGE_READ_PROXY_KEY", "OBSIDIAN_REVIEW_SUBMIT_KEY", "OBSIDIAN_REVIEW_POLL_KEY",
  "OBSIDIAN_REVIEW_READ_KEY", "OBSIDIAN_VAULT_POLL_KEY", "OBSIDIAN_REVIEW_MONITOR_KEY",
];
const MIN_KEY = 64;
const MAX_BODY_BYTES = 16 * 1024;
const UPSTREAM_TIMEOUT_MS = 10_000;
export const PER_MINUTE = 30;

type Field =
  | { type: "string"; description: string; maxLength?: number; pattern?: string; enum?: string[] }
  | { type: "integer"; description: string; minimum: number; maximum: number };
type Tool = { op: string; description: string; readOnly: boolean; fields: Record<string, Field>; required: string[] };
type Json = Record<string, unknown>;

const code = (description: string): Field => ({ type: "string", description, pattern: "^[a-z0-9][a-z0-9_-]{0,59}$" });
const text = (description: string, maxLength = 200): Field => ({ type: "string", description, maxLength });
const time = (description: string): Field => ({
  type: "string",
  description: `${description}。時差つきの ISO 形式（例 2026-12-28T09:00:00+09:00）`,
  pattern: "^\\d{4}-\\d{2}-\\d{2}T\\d{2}:\\d{2}(:\\d{2}(\\.\\d{1,6})?)?(Z|[+-]\\d{2}:\\d{2})$",
});
const id = (description: string): Field => ({ type: "integer", description, minimum: 1, maximum: Number.MAX_SAFE_INTEGER });
const KEY = { theme: code("テーマ（一覧の code）"), target: code("対象（一覧の code）"), qtype: code("問いの型（一覧の code）") };
const KEY_NAMES = ["theme", "target", "qtype"];
const NO_NAMES = "物件名・取引先名・金額・個人情報は書かない";

export const TOOLS: Record<string, Tool> = {
  ask_ledger_lookup: {
    op: "lookup", readOnly: true, fields: KEY, required: KEY_NAMES,
    description: "松野さんに聞く前に必ず使う。action は ask_ok（次に take）／wait（聞かずに待つ）／use_previous（前の答えを使う）。エラーなら聞かずに止め、大佐へ知らせる。",
  },
  ask_ledger_keys: {
    op: "keys", readOnly: true, fields: {}, required: [],
    description: "台帳で使える鍵（テーマ・対象・問いの型）の一覧。無い鍵は作らず、聞かずに大佐へ。",
  },
  ask_ledger_open: {
    op: "open", readOnly: true, fields: {}, required: [],
    description: "未完了の質問の一覧（担当・状態・フォロー予定）。",
  },
  ask_ledger_take: {
    op: "take", readOnly: false, required: [...KEY_NAMES, "summary", "request_id"],
    description: "質問の担当を取る。取れてもまだ送らない。次に send_begin で送信権を取る。",
    fields: {
      ...KEY,
      summary: text(`質問の要旨。${NO_NAMES}`),
      answer_due_at: time("回答期限"),
      ttl_minutes: { type: "integer", description: "担当の期限（分・既定60）", minimum: 5, maximum: 720 },
      request_id: text("この依頼の一意な番号。通信に失敗してやり直す時は同じ値を使う", 100),
    },
  },
  ask_ledger_release: {
    op: "release", readOnly: false, fields: { ask_id: id("質問ID") }, required: ["ask_id"],
    description: "まだ送っていない自分の担当を返す。",
  },
  ask_ledger_send_begin: {
    op: "send_begin", readOnly: false, required: ["ask_id", "kind", "dest"],
    description: "送信権を取る。may_send が true の時だけ、質問IDを入れて1通だけ送る。エラー・時間切れの時は送らない。",
    fields: {
      ask_id: id("質問ID"),
      kind: { type: "string", description: "first＝初回／followup＝フォロー", enum: ["first", "followup"] },
      dest: { type: "string", description: "送り先の種類だけ（例 slack_dm）。宛先IDは書かない", pattern: "^[a-z][a-z0-9_]{0,39}$" },
    },
  },
  ask_ledger_send_result: {
    op: "send_result", readOnly: false, required: ["send_id", "result"],
    description: "送った結果を書く。分からなければ unknown とし、送り直さない。",
    fields: {
      send_id: id("send_begin が返した送信ID"),
      result: { type: "string", description: "sent＝届いた（place_ref 必須）／not_sent＝届いていないと確かめた（note 必須）／unknown＝不明", enum: ["sent", "not_sent", "unknown"] },
      place_ref: text("届いた場所の参照"),
      note: text(`確かめた根拠。${NO_NAMES}`),
    },
  },
  ask_ledger_answer: {
    op: "answer", readOnly: false, required: ["ask_id", "outcome", "summary", "ref"],
    description: "松野さんの答えを同じ質問IDに書く。answered／not_needed は valid_until、on_hold は hold_until が必須（90日まで）。答えを推測で書かない。",
    fields: {
      ask_id: id("質問ID"),
      outcome: { type: "string", description: "answered＝回答済み／not_needed＝不要／on_hold＝保留", enum: ["answered", "not_needed", "on_hold"] },
      summary: text(`答えの要旨。${NO_NAMES}`),
      condition: text("答えの条件"),
      answered_at: time("答えた時刻"),
      ref: text("答えがある場所の参照"),
      owner_decision_id: id("本人判断の記録の番号"),
      valid_until: time("答えの有効期限"),
      hold_until: time("保留の期限"),
    },
  },
};

/** 引数の誤りを項目名だけで返す（値は返さない）。問題なければ null */
export function badField(tool: Tool, args: Json): string | null {
  for (const name of Object.keys(args)) if (!Object.hasOwn(tool.fields, name)) return "unknown_field";
  for (const name of tool.required) if (!Object.hasOwn(args, name)) return name;
  for (const [name, v] of Object.entries(args)) {
    const f = tool.fields[name];
    if (f.type === "integer") {
      if (!Number.isSafeInteger(v) || (v as number) < f.minimum || (v as number) > f.maximum) return name;
      continue;
    }
    if (typeof v !== "string" || !v.trim()) return name;
    if (f.maxLength && [...v].length > f.maxLength) return name;
    if (f.pattern && !new RegExp(f.pattern).test(v)) return name;
    if (f.enum && !f.enum.includes(v)) return name;
  }
  return null;
}

const reply = (body: unknown, status = 200) =>
  Response.json(body, { status, headers: { "Cache-Control": "no-store" } });
const rpc = (rid: unknown, result: unknown) => reply({ jsonrpc: "2.0", id: rid ?? null, result });
const rpcError = (rid: unknown, c: number, message: string, status = 200) =>
  reply({ jsonrpc: "2.0", id: rid ?? null, error: { code: c, message } }, status);
const toolResult = (rid: unknown, payload: Json, isError: boolean) =>
  rpc(rid, { ...(isError ? { isError: true } : {}), content: [{ type: "text", text: JSON.stringify(payload) }] });
const INSTRUCTION: Record<string, string> = {
  wait: "聞かずに待つ",
  use_previous: "聞かずに前の答えを使う",
};
const stop = (rid: unknown, kind: string, extra: Json = {}) =>
  toolResult(rid, {
    ...extra, ok: false, kind, may_send: false,
    instruction: INSTRUCTION[String(extra.action)] ?? "聞かずに止めて大佐へ。前例なしと扱わない",
  }, true);

const env = (name: string) => (process.env[name] || "").trim();
const isObject = (v: unknown): v is Json => Boolean(v) && typeof v === "object" && !Array.isArray(v);

/** 試し（既定）か本番か。鍵の test_only と違えば DB 側が mode_mismatch で止める */
const expectTest = () => env("ASK_LEDGER_MCP_LIVE") !== "1";

/** ask_direct を呼ぶ。HTTP 200 以外・形の違い・試し/本番の違いは null（読めない） */
async function askDirect(op: string, args: Json, fetcher: typeof fetch): Promise<Json | null> {
  const url = env("NEXT_PUBLIC_SUPABASE_URL").replace(/\/+$/, "");
  const key = env("NEXT_PUBLIC_SUPABASE_ANON_KEY");
  const token = env(LEDGER_TOKEN);
  if (!url || !key || token.length < MIN_KEY) return null;
  try {
    const res = await fetcher(`${url}/rest/v1/rpc/ask_direct`, {
      method: "POST",
      headers: { apikey: key, "x-ask-token": token, "Content-Type": "application/json", Accept: "application/json" },
      body: JSON.stringify({ p_op: op, p: { ...args, expect_test: expectTest() } }),
      cache: "no-store",
      redirect: "error", // 鍵を別の宛先へ持ち出さない
      signal: AbortSignal.timeout(UPSTREAM_TIMEOUT_MS),
    });
    if (res.status !== 200) return null;
    const data: unknown = await res.json();
    if (!isObject(data) || typeof data.ok !== "boolean" || data.is_test !== expectTest()) return null;
    return data;
  } catch {
    return null; // 中身（URL・鍵を含みうる）は出さない
  }
}

/** ok: true でも、その操作で決まった形でなければ信じない */
function wellFormed(op: string, r: Json): boolean {
  switch (op) {
    case "lookup": return ["ask_ok", "wait", "use_previous"].includes(String(r.action));
    case "keys": return Array.isArray(r.items);
    case "open": return Array.isArray(r.items) && r.me === AGENT;
    case "take": return Number.isSafeInteger(r.ask_id) && r.holder === AGENT;
    case "send_begin": return r.kind === "send_right" && Number.isSafeInteger(r.send_id);
    default: return Number.isSafeInteger(r.ask_id);
  }
}

// 登録した鍵がジュゲムの物かを、書く前に確かめる（取り違えで他の AI の名前で書かない）
let ownerCheckedFor = "";
async function tokenIsJugemu(fetcher: typeof fetch): Promise<boolean> {
  const token = env(LEDGER_TOKEN);
  if (ownerCheckedFor && ownerCheckedFor === token) return true;
  const r = await askDirect("open", {}, fetcher);
  if (!r?.ok || !wellFormed("open", r)) return false;
  ownerCheckedFor = token;
  return true;
}

// 1分あたりの上限。サーバーの1台ごとの数え方（二重送信の防止は台帳側の索引が受け持つ）
let recent: number[] = [];
function overLimit(now: number): boolean {
  recent = recent.filter((t) => now - t < 60_000);
  if (recent.length >= PER_MINUTE) return true;
  recent.push(now);
  return false;
}
export function resetForTest() {
  recent = [];
  ownerCheckedFor = "";
}

export async function handleAskLedgerMcp(request: Request, fetcher: typeof fetch = fetch): Promise<Response> {
  if (env("ASK_LEDGER_MCP_DISABLE") === "1") return rpcError(null, -32000, "disabled", 503);
  if (env(MCP_KEY).length < MIN_KEY || !bearerMatches(request, MCP_KEY, OTHER_KEYS)) {
    return rpcError(null, -32001, "unauthorized", 401);
  }
  if (request.method === "GET") {
    return reply({ ok: true, transport: "streamable-http", tools: Object.keys(TOOLS) });
  }

  const raw = await request.text();
  if (Buffer.byteLength(raw, "utf8") > MAX_BODY_BYTES) return rpcError(null, -32600, "Request too large", 413);
  let body: unknown;
  try {
    body = JSON.parse(raw);
  } catch {
    return rpcError(null, -32700, "Parse error", 400);
  }
  if (!isObject(body) || body.jsonrpc !== "2.0" || typeof body.method !== "string") {
    return rpcError(null, -32600, "Invalid Request", 400);
  }
  // id の無い通知は受け取るだけ（ツールは動かさない）
  if (body.id === undefined) return new Response(null, { status: 202 });
  const rid = body.id;
  if (rid !== null && typeof rid !== "string" && typeof rid !== "number") return rpcError(null, -32600, "Invalid Request", 400);

  if (body.method === "initialize") {
    return rpc(rid, {
      protocolVersion: "2024-11-05",
      capabilities: { tools: {} },
      serverInfo: { name: "jarvis-ask-ledger", version: "1.0.0" },
    });
  }
  if (body.method === "ping") return rpc(rid, {});
  if (body.method === "tools/list") {
    return rpc(rid, {
      tools: Object.entries(TOOLS).map(([name, t]) => ({
        name,
        description: t.description,
        inputSchema: { type: "object", properties: t.fields, required: t.required, additionalProperties: false },
        annotations: { readOnlyHint: t.readOnly, destructiveHint: false, openWorldHint: false },
      })),
    });
  }
  if (body.method !== "tools/call") return rpcError(rid, -32601, "Method not found");

  const params = isObject(body.params) ? body.params : {};
  const name = typeof params.name === "string" ? params.name : "";
  if (!Object.hasOwn(TOOLS, name)) return stop(rid, "unknown_tool");
  const tool = TOOLS[name];
  if (params.arguments !== undefined && !isObject(params.arguments)) return stop(rid, "invalid_arguments");
  const args = (params.arguments ?? {}) as Json;
  const bad = badField(tool, args);
  if (bad) return stop(rid, "invalid_arguments", { field: bad });
  if (overLimit(Date.now())) return stop(rid, "rate_limited", { retry_after_seconds: 60 });

  if (!(await tokenIsJugemu(fetcher))) return stop(rid, "ledger_unreadable");
  const r = await askDirect(tool.op, args, fetcher);
  if (!r) return stop(rid, "ledger_unreadable");
  if (!r.ok) return stop(rid, typeof r.kind === "string" ? r.kind : "refused", r);
  if (!wellFormed(tool.op, r)) return stop(rid, "ledger_unreadable");
  return toolResult(rid, { ...r, may_send: tool.op === "send_begin" }, false);
}
