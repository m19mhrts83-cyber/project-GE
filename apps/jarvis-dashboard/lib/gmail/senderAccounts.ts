/**
 * 返信の送信元（差出人）を選ぶための共通部品（2026-12-12・松野さん「基本は estate」）。
 *
 * - 既定の送信元は estate（届いた受信箱が admin・m19m でも、基本は estate から返す）
 * - clientFromEnv はトークン env が無い名義を、別名義のトークンで代用する（m19m が無いと estate）。
 *   送信・下書きでは代用を許さない（その名義の env が無ければ「送れない」）
 * - ここは純粋関数だけ（テスト用）。Gmail を呼ぶのは senderStatus.ts
 * - 自分のアドレスはここに書かない（公開リポ。実アドレスは getProfile で取る）
 */

export const SENDER_KEYS = ["estate", "admin", "m19m"] as const;
export type SenderKey = (typeof SENDER_KEYS)[number];

/** 方針上の既定（受信箱に関係なく estate） */
export const DEFAULT_SENDER: SenderKey = "estate";

export function normalizeSender(raw: string | null | undefined): SenderKey | "" {
  const a = String(raw || "").trim().toLowerCase();
  if (a === "livingsupport") return "admin";
  if (a === "mail_estate") return "estate";
  if (a === "mail_m19m") return "m19m";
  return (SENDER_KEYS as readonly string[]).includes(a) ? (a as SenderKey) : "";
}

export type SenderStatus = {
  key: SenderKey;
  /** この名義で送れる（その名義のトークンがあり、実アドレスが他の名義と重ならない） */
  ok: boolean;
  /** getProfile で得た実アドレス */
  email?: string;
  /** 送れない理由（画面に出す短い文。トークン値は含めない） */
  reason?: string;
};

/**
 * 別の名義と同じ実アドレスになっている名義を「送れない」にする（例: m19m の env に estate のトークン）。
 * estate → admin → m19m の順で先に出た名義を本物とみなす。
 */
export function markDuplicateSenders(list: SenderStatus[]): SenderStatus[] {
  const seen = new Map<string, SenderKey>();
  return list.map((s) => {
    const e = String(s.email || "").trim().toLowerCase();
    if (!s.ok || !e) return s;
    const first = seen.get(e);
    if (first) return { key: s.key, ok: false, reason: `${s.key} のトークンが ${first} と同じアカウントです` };
    seen.set(e, s.key);
    return s;
  });
}

/** 既定の送信元: estate が送れれば estate。送れなければ送れる最初の名義、何も無ければ estate のまま */
export function pickDefaultSender(statuses: SenderStatus[]): SenderKey {
  const ok = (k: SenderKey) => statuses.some((s) => s.key === k && s.ok);
  if (ok(DEFAULT_SENDER)) return DEFAULT_SENDER;
  const first = SENDER_KEYS.find((k) => ok(k));
  return first || DEFAULT_SENDER;
}
