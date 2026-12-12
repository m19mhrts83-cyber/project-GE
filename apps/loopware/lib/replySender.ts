/**
 * 返信の送信元（差出人）の選択（2026-12-12・松野さん「基本は estate」）。純粋な部品。
 *
 * - 既定は estate。届いた受信箱（admin へ転送集約・m19m 宛など）に関係なく、基本は estate から返す
 * - Jarvis が「送れない」と返した名義（トークン未設定・失効・別名義のトークンで代用）は選べないように出す
 * - 確認がまだ・取れなかったときは、選べるが「未確認」と出す（読み取り失敗を「送れない」と決めつけない）
 * - 自分のアドレスはここに書かない（公開リポ）。画面のアドレスは Jarvis が getProfile で確かめた値
 */

export const REPLY_SENDERS = [
  { k: "estate", label: "estate" },
  { k: "admin", label: "admin（会社）" },
  { k: "m19m", label: "m19m（個人）" },
] as const;

export type SenderKey = (typeof REPLY_SENDERS)[number]["k"];
export type SenderCheck = { key: string; ok: boolean; email?: string; reason?: string; unverified?: boolean };

export function normSender(raw: string | null | undefined): SenderKey | "" {
  const a = String(raw || "").trim().toLowerCase();
  if (a === "livingsupport") return "admin";
  if (a === "mail_estate") return "estate";
  if (a === "mail_m19m") return "m19m";
  return REPLY_SENDERS.some((x) => x.k === a) ? (a as SenderKey) : "";
}

export type SenderOption = {
  k: SenderKey;
  label: string;
  /** Jarvis が確かめた実アドレス（未確認なら空） */
  addr: string;
  /** 選べるか（Jarvis が送れないと返した名義だけ false） */
  usable: boolean;
  /** 確認済みで送れる */
  verified: boolean;
  note: string;
};

/** checks が null = まだ確認していない／確認に失敗 */
export function senderOptions(checks: SenderCheck[] | null): SenderOption[] {
  return REPLY_SENDERS.map((s) => {
    const c = checks?.find((x) => x.key === s.k);
    if (!c) return { ...s, addr: "", usable: true, verified: false, note: checks ? "未確認" : "確認中" };
    if (c.ok) return { ...s, addr: c.email || "", usable: true, verified: true, note: "" };
    // 一時エラーで確かめられなかった名義は、送れないとは決めない（選べるまま・既定も動かさない）
    if (c.unverified) return { ...s, addr: "", usable: true, verified: false, note: "未確認（一時的に確かめられず）" };
    return { ...s, addr: "", usable: false, verified: false, note: c.reason || "この名義では送れません" };
  });
}

/** 既定の送信元: estate（使えれば）→ 使える最初の名義 → それも無ければ estate */
export function defaultSender(checks: SenderCheck[] | null): SenderKey {
  const opts = senderOptions(checks);
  if (opts.find((o) => o.k === "estate")?.usable) return "estate";
  return opts.find((o) => o.usable)?.k || "estate";
}

/** 届いた名義の表示（admin・estate・m19m）。分からなければ空 */
export function mailboxLabel(account: string | null | undefined): string {
  const k = normSender(account);
  return k ? REPLY_SENDERS.find((s) => s.k === k)!.label : "";
}
