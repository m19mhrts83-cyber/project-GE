/**
 * 質問の予約・照会台帳（アイテム642）の MCP。ジュゲム（ChatGPT）と、操作を絞ったミス・レモン（Claude・担当を返す操作は無い）。
 * - 入口: Authorization: Bearer。鍵は AI ごとに別で、鍵で担当と使えるツールが決まる（CLIENTS）。URL の鍵は受けない（履歴・ログに残るため）
 * - 台帳の鍵 ASK_LEDGER_TOKEN_* はサーバーの環境変数だけ。返事・エラー・ログに出さない
 * - 呼ぶのは ask_direct だけ。service_role は使わない（公開鍵＋ x-ask-token）
 * - 読めない・形が違う・断られた時は isError。「聞いてよい」とは返さない
 * - 試しの間は may_send を true にしない（送信権が取れても may_send_test だけ）
 * - 読めない理由は分類と HTTP 状態だけを返事とサーバーのログに出す（値・URL・例外の文は出さない）
 */
import { bearerMatches } from "./obsidianReviewAgent.ts";

/** ops: 使える操作（null＝全部）。DB の鍵（allowed_ops・read_only）でも止まる。ここは二重の止め */
type Client = { agent: string; mcpKey: string; tokenEnv: string; ops: string[] | null };
const CLIENTS: Client[] = [
  { agent: "jugemu", mcpKey: "ASK_LEDGER_MCP_KEY_JUGEMU", tokenEnv: "ASK_LEDGER_TOKEN_JUGEMU", ops: null },
  {
    agent: "miss_lemon", mcpKey: "ASK_LEDGER_MCP_KEY_MISS_LEMON", tokenEnv: "ASK_LEDGER_TOKEN_MISS_LEMON",
    ops: ["lookup", "keys", "open", "take", "send_begin", "send_result", "answer", "dup_mark"],
  },
];
const canUse = (c: Client, op: string) => !c.ops || c.ops.includes(op);
const MIN_KEY = 64;
const MAX_BODY_BYTES = 16 * 1024;
const UPSTREAM_TIMEOUT_MS = 10_000;
export const PER_MINUTE = 30;
const NOT_ALLOWED_NOTE = "この口ではできない操作。大佐に頼む";
const TEST_NOTICE = "試し。松野さんへ実際には送らない";

type Field =
  | { type: "string"; description: string; maxLength?: number; pattern?: string; enum?: string[] }
  | { type: "integer"; description: string; minimum: number; maximum: number }
  | { type: "boolean"; description: string };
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
    op: "lookup", readOnly: true, required: KEY_NAMES,
    description: "松野さんに聞く前に必ず使う。action は ask_ok（次に担当を取る）／wait（聞かずに待つ）／use_previous（前の答えを使う）。エラーなら聞かずに止め、大佐へ知らせる。is_test:true の返事は試しで、ask_ok でも松野さんへ実際には送らない。引いた記録（誰が・実行の種類・候補のID・結果）だけが残り、質問の文と鍵は残らない。",
    fields: {
      ...KEY,
      run_kind: {
        type: "string", enum: ["morning_brief", "patrol", "scheduled", "adhoc", "unknown"],
        description: "いまの実行の種類。morning_brief＝朝のまとめ／patrol＝見回り／scheduled＝ほかの定時／adhoc＝その都度／unknown＝分からない。毎回付ける",
      },
      candidate_id: {
        type: "string", pattern: "^[A-Za-z0-9][A-Za-z0-9_.:-]{0,59}$",
        description: "聞こうとしている候補の短い ID（例 brief-20261228-1）。言葉や名前は書かない。担当を取る時の request_id にも同じ値を使う",
      },
      after_send: { type: "boolean", description: "急ぎで先に聞き、後から登録する時だけ true" },
    },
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
    description: "送信権を取る。may_send が true の時だけ、質問IDを入れて1通だけ送る。may_send_test:true（is_test:true）は試しの印で、松野さんへは送らない。エラー・時間切れの時も送らない。",
    fields: {
      ask_id: id("質問ID"),
      kind: { type: "string", description: "first＝初回／followup＝フォロー", enum: ["first", "followup"] },
      dest: { type: "string", description: "送り先の種類だけ。試しの間は test_sink だけが通る。本番は slack_dm など。宛先IDは書かない", pattern: "^[a-z][a-z0-9_]{0,39}$" },
    },
  },
  ask_ledger_send_result: {
    op: "send_result", readOnly: false, required: ["send_id", "result"],
    description: "送った結果を書く。分からなければ unknown とし、送り直さない。この記録が失敗した時も送り直さず、同じ記録だけをやり直す。",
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
  ask_ledger_dup_mark: {
    op: "dup_mark", readOnly: false, required: [],
    description: "松野さんが質問に「重複」と言った時だけ、印を1つ書く。自分が送った質問なら ask_id、質問IDが無ければ request_id（台帳にない重複）。松野さんの言葉や質問の文は書かない。言われていないのに推測で書かない。",
    fields: {
      ask_id: id("自分が送った質問の質問ID"),
      place: { type: "string", description: "言われた場所。direct_chat＝直接の会話（既定）／slack_dm＝判断を聞くDM", enum: ["direct_chat", "slack_dm"] },
      said_at: time("言われた時刻（既定は今・14日前まで）"),
      request_id: text("質問IDが無い時に必須の一意な番号。やり直す時は同じ値を使う", 100),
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
    if (f.type === "boolean") {
      if (typeof v !== "boolean") return name;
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
const STOP = "聞かずに止めて大佐へ。前例なしと扱わない";
const stop = (rid: unknown, kind: string, extra: Json = {}, instruction = INSTRUCTION[String(extra.action)] ?? STOP) =>
  toolResult(rid, { ...extra, ok: false, kind, may_send: false, instruction }, true);
// 送った後の記録。断ると台帳が「送信中」のまま残るので、枠も案内もほかと分ける
const isRecord = (op: string) => ["send_result", "answer", "dup_mark"].includes(op);
const RECORD = {
  limited: "送り直さず、60秒後に同じ記録だけやり直す",
  unreadable: "送り直さず、少し待って同じ記録だけやり直す。続けて失敗したら大佐へ",
  invalid: "送り直さず、項目を直して同じ記録だけやり直す",
  refused: "送り直さず、大佐へ",
};

// 記録の項目が足りないだけの断り。直せば書ける
const FIXABLE = ["place_ref_required", "evidence_required", "until_required_within_90_days", "request_id_required", "said_at_out_of_range"];

const env = (name: string) => (process.env[name] || "").trim();
const isObject = (v: unknown): v is Json => Boolean(v) && typeof v === "object" && !Array.isArray(v);

/** 試し（既定）か本番か。鍵の test_only と違えば DB 側が mode_mismatch で止める */
const expectTest = () => env("ASK_LEDGER_MCP_LIVE") !== "1";

/** 読めない理由の分類。値は含めない */
type Unreadable = {
  reason: "not_configured" | "token_rejected" | "wrong_agent" | "mode_mismatch" | "timeout" | "network" | "http_error" | "bad_response";
  http_status?: number;
};
type Ledger = { data: Json } | { fail: Unreadable };

/** ask_direct を呼ぶ。HTTP 200 以外・形の違い・試し/本番の違いは読めない扱い */
async function askDirect(client: Client, op: string, args: Json, fetcher: typeof fetch): Promise<Ledger> {
  const url = env("NEXT_PUBLIC_SUPABASE_URL").replace(/\/+$/, "");
  const key = env("NEXT_PUBLIC_SUPABASE_ANON_KEY");
  const token = env(client.tokenEnv);
  if (!url || !key || token.length < MIN_KEY) return { fail: { reason: "not_configured" } };
  let status: number | undefined;
  try {
    const res = await fetcher(`${url}/rest/v1/rpc/ask_direct`, {
      method: "POST",
      headers: { apikey: key, "x-ask-token": token, "Content-Type": "application/json", Accept: "application/json" },
      body: JSON.stringify({ p_op: op, p: { ...args, expect_test: expectTest() } }),
      cache: "no-store",
      redirect: "error", // 鍵を別の宛先へ持ち出さない
      signal: AbortSignal.timeout(UPSTREAM_TIMEOUT_MS),
    });
    status = res.status;
    if (status !== 200) return { fail: { reason: "http_error", http_status: status } };
    const data: unknown = await res.json();
    if (isObject(data) && data.ok === false && data.kind === "not_authorized") return { fail: { reason: "token_rejected", http_status: status } };
    if (!isObject(data) || typeof data.ok !== "boolean" || typeof data.is_test !== "boolean") return { fail: { reason: "bad_response", http_status: status } };
    if (data.is_test !== expectTest()) return { fail: { reason: "mode_mismatch", http_status: status } };
    return { data };
  } catch (e) {
    // 例外の文は URL・鍵を含みうるので、種類の名前だけで分ける
    const name = e instanceof Error ? e.name : "";
    if (name === "TimeoutError" || name === "AbortError") return { fail: { reason: "timeout", http_status: status } };
    return { fail: { reason: status === undefined ? "network" : "bad_response", http_status: status } };
  }
}

/** サーバーのログ。決まった分類だけを書く */
const log = (event: Json) => console.error("[ask-ledger-mcp]", JSON.stringify(event));

/** 入口の鍵の設定の誤り。ほかの環境変数（鍵の一覧の中も含む）と同じ値なら使わせない */
function entryKeyProblem({ mcpKey }: Client): string | null {
  const key = env(mcpKey);
  if (key.length < MIN_KEY) return "entry_key_missing_or_short";
  const reused = Object.entries(process.env).some(([name, v]) => name !== mcpKey && v?.includes(key));
  return reused ? "entry_key_reused" : null;
}

// 設定の誤りは鍵なしの呼び出しでも通る所なので、同じ理由はサーバー1台につき1回だけ書く
const loggedProblems = new Set<string>();
function logProblemOnce(agent: string, reason: string) {
  const name = `${agent}:${reason}`;
  if (loggedProblems.has(name)) return;
  loggedProblems.add(name);
  log({ agent, reason });
}

/** 鍵から呼び手を決める。通らなければ null（設定の誤りはログに残す） */
function clientOf(request: Request): Client | null {
  const hit = CLIENTS.find((c) => !entryKeyProblem(c) && bearerMatches(request, c.mcpKey));
  if (hit) return hit;
  // 片方だけ使っている間、使っていない AI の「鍵なし」は出さない
  const noneSet = CLIENTS.every((c) => !env(c.mcpKey));
  for (const c of CLIENTS) {
    const reason = entryKeyProblem(c);
    if (reason && (noneSet || env(c.mcpKey))) logProblemOnce(c.agent, reason);
  }
  return null;
}

/** ok: true でも、その操作で決まった形でなければ信じない */
function wellFormed(client: Client, op: string, r: Json): boolean {
  switch (op) {
    case "lookup": return ["ask_ok", "wait", "use_previous"].includes(String(r.action));
    case "keys": return Array.isArray(r.items);
    case "open": return Array.isArray(r.items) && r.me === client.agent;
    case "take": return Number.isSafeInteger(r.ask_id) && r.holder === client.agent;
    case "dup_mark": return Number.isSafeInteger(r.mark_id);
    case "send_begin": return r.kind === "send_right" && Number.isSafeInteger(r.send_id);
    default: return Number.isSafeInteger(r.ask_id);
  }
}

// 登録した鍵が本人の物かを、使う前に確かめる（取り違えで他の AI の名前で書かない）
const ownerCheckedFor = new Map<string, string>();
async function ownerProblem(client: Client, fetcher: typeof fetch): Promise<Unreadable | null> {
  const token = env(client.tokenEnv);
  if (token && ownerCheckedFor.get(client.agent) === token) return null;
  const r = await askDirect(client, "open", {}, fetcher);
  if ("fail" in r) return r.fail;
  if (r.data.ok && typeof r.data.me === "string" && r.data.me !== client.agent) return { reason: "wrong_agent" };
  if (!r.data.ok || !wellFormed(client, "open", r.data)) return { reason: "bad_response" };
  ownerCheckedFor.set(client.agent, token);
  return null;
}

// 1分あたりの上限。AI ごと、さらに記録（結果・回答）は別の枠。サーバーの1台ごとの数え方（二重送信の防止は台帳側の索引が受け持つ）
const recent = new Map<string, number[]>();
function overLimit(client: Client, bucket: "ask" | "record", now: number): boolean {
  const name = `${client.agent}:${bucket}`;
  const times = (recent.get(name) ?? []).filter((t) => now - t < 60_000);
  recent.set(name, times);
  if (times.length >= PER_MINUTE) return true;
  times.push(now);
  return false;
}
export function resetForTest() {
  recent.clear();
  ownerCheckedFor.clear();
  loggedProblems.clear();
}

export async function handleAskLedgerMcp(request: Request, fetcher: typeof fetch = fetch): Promise<Response> {
  if (env("ASK_LEDGER_MCP_DISABLE") === "1") return rpcError(null, -32000, "disabled", 503);
  const client = clientOf(request);
  if (!client) return rpcError(null, -32001, "unauthorized", 401);
  const tools = Object.entries(TOOLS).filter(([, t]) => canUse(client, t.op));
  if (request.method === "GET") {
    // MCP クライアントの待ち受け（SSE）は持たない。JSON を返すと取り違えるので 405
    if (request.headers.get("accept")?.includes("text/event-stream")) return new Response(null, { status: 405, headers: { Allow: "POST" } });
    return reply({ ok: true, transport: "streamable-http", tools: tools.map(([name]) => name) });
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
      tools: tools.map(([name, t]) => ({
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
  if (!canUse(client, tool.op)) return stop(rid, "op_not_allowed", {}, NOT_ALLOWED_NOTE);
  if (params.arguments !== undefined && !isObject(params.arguments)) return stop(rid, "invalid_arguments");
  const args = (params.arguments ?? {}) as Json;
  const record = isRecord(tool.op);
  const bad = badField(tool, args);
  if (bad) return stop(rid, "invalid_arguments", { field: bad }, record ? RECORD.invalid : STOP);
  if (overLimit(client, record ? "record" : "ask", Date.now())) {
    return stop(rid, "rate_limited", { retry_after_seconds: 60 }, record ? RECORD.limited : STOP);
  }

  const unreadable = (fail: Unreadable) => {
    log({ agent: client.agent, op: tool.op, ...fail });
    return stop(rid, "ledger_unreadable", { ...fail }, record ? RECORD.unreadable : STOP);
  };
  const owner = await ownerProblem(client, fetcher);
  if (owner) return unreadable(owner);
  const r = await askDirect(client, tool.op, args, fetcher);
  if ("fail" in r) return unreadable(r.fail);
  const { data } = r;
  if (!data.ok) {
    const kind = typeof data.kind === "string" ? data.kind : "refused";
    return stop(rid, kind, data, record ? (FIXABLE.includes(kind) ? RECORD.invalid : RECORD.refused) : undefined);
  }
  if (!wellFormed(client, tool.op, data)) return unreadable({ reason: "bad_response", http_status: 200 });
  // 試しでは「送ってよい」と読める印を出さない
  const right = tool.op === "send_begin";
  const flags = data.is_test ? { may_send: false, may_send_test: right, notice: TEST_NOTICE } : { may_send: right };
  return toolResult(rid, { ...data, ...flags }, false);
}
