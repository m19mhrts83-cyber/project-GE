/**
 * Jarvis AI Team の投稿を「室の隊長の名前とアイコン」で出す（Vercel 側。2026-11-30 松野さん決定の案C）。
 *
 * 表は data/slackCaptainFaces.json（Python の scripts/jarvis_slack_captain.py と同じ1枚）。
 * 届かないのが一番悪いので、chat:write.customize が無い・失敗した時は今の Webhook で出す。
 * 結果が分からない時（送った後の切断など）は履歴を読んで確かめ、無ければ Webhook、
 * 確かめられなければ再送せず失敗を返す（呼び出し側が次の回にやり直す）。
 * ボタンの押下結果はカードの差し替え（response_url・chat.update）なので、ここは通らない。
 */
import faces from "../data/slackCaptainFaces.json" with { type: "json" };

const SCOPE = "chat:write.customize";
const API = "https://slack.com/api/";
const AMBIGUOUS = new Set(["fatal_error", "internal_error", "request_timeout", "service_unavailable"]);

type ChannelKey = keyof typeof faces.channels;
const WEBHOOK_ENVS: Record<ChannelKey, string> = {
  report: "SLACK_WEBHOOK_AI_TEAM_REPORT",
  consult: "SLACK_WEBHOOK_AI_TEAM_CONSULT",
  ops: "SLACK_WEBHOOK_AI_TEAM_OPS",
  hub: "SLACK_WEBHOOK_AI_TEAM_HUB",
  deal: "SLACK_WEBHOOK_AI_TEAM_DEAL_ACTIVE",
};

export type Face = { username: string; icon_url: string };
export type CaptainDeps = { fetch?: typeof fetch; env?: Record<string, string | undefined> };

const captains: Record<string, Face> = faces.captains;
const rooms: Record<string, string> = faces.rooms;
const aliases: Record<string, string> = faces.agent_aliases;

/** 室（"300"）・社員番号（"814"）・"hawk" → 表のキー。分からなければ 000。 */
export function captainKey(who: string | undefined): string {
  let raw = String(who || "").trim();
  if (!raw) return faces.default;
  if (captains[raw.toLowerCase()]) return raw.toLowerCase();
  for (const [alias, agent] of Object.entries(aliases)) {
    if (new RegExp(`(?<![A-Za-z0-9])${alias}(?![A-Za-z0-9])`).test(raw)) {
      raw = agent;
      break;
    }
  }
  const num = raw.match(/(?<!\d)\d{3}(?!\d)/)?.[0];
  if (!num) return faces.default;
  const key = rooms[num] ?? rooms[`${num[0]}00`] ?? faces.default;
  return captains[key] ? key : faces.default;
}

export function faceFor(who: string | undefined): Face {
  return captains[captainKey(who)];
}

function channelForWebhook(url: string, env: Record<string, string | undefined>): string {
  if (!url.startsWith("https://hooks.slack.com/")) return "";
  for (const [key, name] of Object.entries(WEBHOOK_ENVS)) {
    if ((env[name] || "").trim() === url) return faces.channels[key as ChannelKey];
  }
  return "";
}

const scopeCache = new Map<string, boolean>();

async function hasCustomize(token: string, f: typeof fetch): Promise<boolean> {
  const cached = scopeCache.get(token);
  if (cached !== undefined) return cached;
  try {
    const res = await f(`${API}auth.test`, {
      method: "POST",
      headers: { Authorization: `Bearer ${token}` },
      cache: "no-store",
      signal: AbortSignal.timeout(3000),
    });
    const scopes = (res.headers.get("x-oauth-scopes") || "").split(",").map((s) => s.trim());
    const body = (await res.json()) as { ok?: boolean };
    const has = Boolean(body.ok) && scopes.includes(SCOPE);
    // 無い時は覚えない（権限を足した後、温まったままの関数でもすぐ切り替わるように）
    if (has) scopeCache.set(token, true);
    return has;
  } catch {
    return false;
  }
}

type Outcome = "sent" | "fallback" | "unknown";

async function landed(token: string, channel: string, text: string, f: typeof fetch): Promise<boolean | null> {
  const norm = (t: string) =>
    t
      .replace(/<([^<>|]+)\|([^<>]*)>/g, "$2")
      .replace(/<((?:https?:\/\/|mailto:)[^<>]*)>/g, "$1")
      .replace(/&lt;/g, "<")
      .replace(/&gt;/g, ">")
      .replace(/&amp;/g, "&")
      .split(/\s+/)
      .filter(Boolean)
      .join(" ");
  try {
    const oldest = (Date.now() / 1000 - 180).toFixed(6);
    const res = await f(`${API}conversations.history?channel=${channel}&oldest=${oldest}&limit=50`, {
      headers: { Authorization: `Bearer ${token}` },
      cache: "no-store",
      signal: AbortSignal.timeout(3000),
    });
    const body = (await res.json()) as { ok?: boolean; has_more?: boolean; messages?: Array<{ text?: string }> };
    if (!body.ok) return null;
    const want = norm(text).slice(0, 200);
    const messages = body.messages || [];
    if (want && messages.some((m) => norm(m.text || "").startsWith(want))) return true;
    return body.has_more ? null : false;
  } catch {
    return null;
  }
}

async function postAsCaptain(webhookUrl: string, text: string, who: string, deps: CaptainDeps): Promise<Outcome> {
  const env = deps.env ?? process.env;
  const f = deps.fetch ?? fetch;
  const token = (env.SLACK_BOT_TOKEN || "").trim();
  const off = ["1", "true", "yes", "on"].includes((env.JARVIS_SLACK_CAPTAIN_DISABLE || "").trim().toLowerCase());
  const channel = channelForWebhook(webhookUrl, env);
  if (off || !token.startsWith("xoxb-") || !channel) return "fallback";
  if (!(await hasCustomize(token, f))) return "fallback";

  try {
    const res = await f(`${API}chat.postMessage`, {
      method: "POST",
      headers: { Authorization: `Bearer ${token}`, "Content-Type": "application/json; charset=utf-8" },
      body: JSON.stringify({ channel, text, ...faceFor(who) }),
      cache: "no-store",
      signal: AbortSignal.timeout(5000),
    });
    if (res.status >= 400 && res.status < 500) return "fallback";
    if (res.status >= 500) throw new Error("slack_5xx"); // 届いたか分からない → 履歴で確かめる
    const body = (await res.json()) as { ok?: boolean; error?: string };
    if (body.ok) return "sent";
    if (!AMBIGUOUS.has(body.error || "")) return "fallback";
  } catch {
    /* 下で履歴を確かめる */
  }
  const seen = await landed(token, channel, text, f);
  if (seen === true) return "sent";
  return seen === false ? "fallback" : "unknown";
}

/**
 * 今まで Webhook へ POST していた所の置き換え。届いたら true。
 * who は社員番号か室（分からない・横断は "000"）。例外は投げない。
 */
export async function sendSlackAsCaptain(
  webhookUrl: string,
  text: string,
  who: string,
  deps: CaptainDeps = {},
): Promise<boolean> {
  const f = deps.fetch ?? fetch;
  let outcome: Outcome = "fallback";
  try {
    outcome = await postAsCaptain(webhookUrl, text, who, deps);
  } catch {
    outcome = "fallback"; // 送る前の失敗（表の読み違いなど）
  }
  if (outcome === "sent") return true;
  if (outcome === "unknown") return false;
  try {
    const res = await f(webhookUrl, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ text }),
      cache: "no-store",
    });
    return res.ok;
  } catch {
    return false;
  }
}
