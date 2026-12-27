/**
 * 承認リンク（/api/g/…）の署名の鍵を窓口ごとに分ける。
 *
 * - 署名は窓口ごとの鍵（ACTION_KEY_ENV）で付ける。
 * - 移行のあいだだけ、窓口の鍵が未設定なら物件ゲートの鍵（PROPERTY_GATE_ACTION_TOKEN）で署名・照合する。
 *   照合は「窓口の鍵 → 物件ゲートの鍵」の両方を試すので、鍵を入れた直後も既に出したリンクは通る。
 *   ACTION_KEYS_STRICT=1 で、この予備をやめる（窓口の鍵だけ）。
 * - 鍵がどれも空なら、署名は空文字・照合は必ず拒否する。
 * - リンクの期限: s= を `<署名>.<期限 unix 秒>` にし、期限を署名に含める。期限切れは拒否。
 *   期限の無い古いリンク（`<署名>` だけ）は移行のあいだだけ通す。ACTION_LINK_REQUIRE_EXPIRY=1 で拒否。
 *
 * Python 側（scripts/jarvis_action_keys.py）と同じ規則にすること。
 */
import { createHmac, timingSafeEqual } from "crypto";

export type ActionChannel = "gate" | "mail" | "vendor" | "t312" | "t313" | "s9" | "d113" | "relogin" | "wa" | "send";

export const ACTION_KEY_ENV: Record<ActionChannel, string> = {
  gate: "PROPERTY_GATE_ACTION_TOKEN",
  mail: "MAIL_ACTION_TOKEN",
  vendor: "VENDOR_REPLY_ACTION_TOKEN",
  t312: "TODOIST_312_ACTION_TOKEN",
  t313: "TODOIST_313_ACTION_TOKEN",
  s9: "S9_ACTION_TOKEN",
  d113: "DEAL_ACTIVE_113_ACTION_TOKEN",
  relogin: "RELOGIN_ACTION_TOKEN",
  wa: "WATCH_ASK_ACTION_TOKEN",
  send: "SEND_APPROVAL_ACTION_TOKEN",
};

/** 移行のあいだの予備の鍵（窓口の鍵が未設定の時だけ使う）。 */
export const LEGACY_SHARED_KEY_ENV = "PROPERTY_GATE_ACTION_TOKEN";

/** リンクの有効日数（署名する側の既定）。 */
export const DEFAULT_LINK_TTL_DAYS = 14;

type Env = Record<string, string | undefined>;

function flagOn(raw: string | undefined): boolean {
  return ["1", "true", "yes", "on"].includes(String(raw || "").trim().toLowerCase());
}

export function strictKeys(env: Env = process.env): boolean {
  return flagOn(env.ACTION_KEYS_STRICT);
}

export function requireExpiry(env: Env = process.env): boolean {
  return flagOn(env.ACTION_LINK_REQUIRE_EXPIRY);
}

/** 署名に使う鍵（無ければ空文字）。 */
export function signingKey(ch: ActionChannel, env: Env = process.env): string {
  return verifyKeys(ch, env)[0] || "";
}

/** 照合に使う鍵（先頭が署名用）。空なら照合は必ず失敗させる。 */
export function verifyKeys(ch: ActionChannel, env: Env = process.env): string[] {
  const out: string[] = [];
  const own = String(env[ACTION_KEY_ENV[ch]] || "").trim();
  if (own) out.push(own);
  if (!strictKeys(env)) {
    const legacy = String(env[LEGACY_SHARED_KEY_ENV] || "").trim();
    if (legacy && !out.includes(legacy)) out.push(legacy);
  }
  return out;
}

/** どの設定名で署名しているか（値は出さない。ログ・表示用）。 */
export function signingKeyName(ch: ActionChannel, env: Env = process.env): string {
  if (String(env[ACTION_KEY_ENV[ch]] || "").trim()) return ACTION_KEY_ENV[ch];
  if (!strictKeys(env) && String(env[LEGACY_SHARED_KEY_ENV] || "").trim()) return LEGACY_SHARED_KEY_ENV;
  return "";
}

export function hmac10(key: string, msg: string): string {
  return createHmac("sha256", key).update(msg, "utf8").digest("hex").slice(0, 10);
}

function same(a: string, b: string): boolean {
  if (!a || a.length !== b.length) return false;
  try {
    return timingSafeEqual(Buffer.from(a), Buffer.from(b));
  } catch {
    return false;
  }
}

/** msg の署名が、窓口の照合用の鍵のどれかで合うか。鍵が無ければ false。 */
export function sigMatches(
  ch: ActionChannel,
  msg: string,
  sig: string | null | undefined,
  env: Env = process.env,
): boolean {
  const got = String(sig || "").trim().toLowerCase();
  if (!got) return false;
  for (const key of verifyKeys(ch, env)) {
    if (same(got, hmac10(key, msg))) return true;
  }
  return false;
}

/** 署名（鍵が無ければ空文字）。 */
export function sign(ch: ActionChannel, msg: string, env: Env = process.env): string {
  const key = signingKey(ch, env);
  return key ? hmac10(key, msg) : "";
}

// ---------------------------------------------------------------- 期限つきリンク

export function linkTtlDays(env: Env = process.env): number {
  const n = Number(String(env.ACTION_LINK_TTL_DAYS || "").trim());
  return Number.isFinite(n) && n > 0 ? n : DEFAULT_LINK_TTL_DAYS;
}

/** 期限（unix 秒）。 */
export function linkExp(nowMs: number = Date.now(), env: Env = process.env, ttlSec?: number): number {
  if (ttlSec !== undefined && ttlSec > 0) return Math.floor(nowMs / 1000) + Math.round(ttlSec);
  return Math.floor(nowMs / 1000) + Math.round(linkTtlDays(env) * 86400);
}

function withExp(msg: string, exp: number): string {
  return `${msg}:e${exp}`;
}

/**
 * 期限つきの署名トークン（URL の s= にそのまま入れる）: `<署名10桁>.<期限 unix 秒>`。
 * 鍵が無ければ空文字（照合で必ず拒否される）。
 */
export function signLink(
  ch: ActionChannel,
  msg: string,
  nowMs: number = Date.now(),
  env: Env = process.env,
  ttlSec?: number,
): string {
  const e = linkExp(nowMs, env, ttlSec);
  const s = sign(ch, withExp(msg, e), env);
  return s ? `${s}.${e}` : "";
}

export type LinkCheck = "ok" | "expired" | "bad";

/**
 * s= のトークンの署名と期限を確かめる。
 * - `<署名>.<期限>`: 署名に期限を含めて照合し、期限切れなら expired。
 * - `<署名>` だけ: 期限の無い古いリンク。ACTION_LINK_REQUIRE_EXPIRY=1 なら bad、それ以外は署名だけ照合。
 * 鍵が空なら必ず bad。
 */
export function checkLink(
  ch: ActionChannel,
  msg: string,
  token: string | null | undefined,
  nowMs: number = Date.now(),
  env: Env = process.env,
): LinkCheck {
  const t = String(token ?? "").trim().toLowerCase();
  const m = t.match(/^([0-9a-f]{10})(?:\.(\d{9,11}))?$/);
  if (!m) return "bad";
  const [, sig, eStr] = m;
  if (eStr) {
    const exp = Number(eStr);
    if (!sigMatches(ch, withExp(msg, exp), sig, env)) return "bad";
    return exp * 1000 < nowMs ? "expired" : "ok";
  }
  if (requireExpiry(env)) return "bad";
  return sigMatches(ch, msg, sig, env) ? "ok" : "bad";
}

export const LINK_ERROR_TEXT: Record<Exclude<LinkCheck, "ok">, string> = {
  expired: "リンクの期限が切れています。新しい通知のボタンか、ダッシュボードから操作してください。",
  bad: "署名が無効です（リンクが古いか、署名の鍵が揃っていません）。",
};
