/**
 * m19m 宛のメールの扱い（アイテム443・2026-12-12）。
 *
 * 個人 Gmail（m19m）宛のメールは admin@ へ転送で届く。triage_items では account=m19m（宛先）、
 * メールがある受信箱は payload.mailbox_account（admin）。
 *  - 本文取得・既読化・添付: メールがある受信箱の token（mailboxAccount）
 *  - 返信の名義: account の token（m19m）。スレッド ID は admin 受信箱の物なので m19m からは渡さない
 */

type RowLike = {
  account?: string | null;
  payload?: unknown;
};

function payloadOf(row: RowLike): Record<string, unknown> {
  return row.payload && typeof row.payload === "object" ? (row.payload as Record<string, unknown>) : {};
}

/** そのメールが実際にある受信箱（本文取得・既読化・添付に使うアカウント） */
export function mailboxAccount(row: RowLike): string {
  const mb = payloadOf(row).mailbox_account;
  const v = typeof mb === "string" ? mb.trim() : "";
  return v || String(row.account || "admin").trim() || "admin";
}

/** 返信に既存スレッド ID を付けてよいか（送る名義の受信箱にそのスレッドがある時だけ） */
export function threadIdForSend(
  row: RowLike & { gmail_thread_id?: string | null },
  sendAccount: string,
): string | null {
  const tid = String(row.gmail_thread_id || "").trim();
  if (!tid) return null;
  return sendAccount.trim().toLowerCase() === mailboxAccount(row).toLowerCase() ? tid : null;
}

/** デスクに出す宛先ラベル。admin 宛（既定）は出さない */
export function accountBadge(account: string | null | undefined): string | null {
  const a = String(account || "").trim().toLowerCase();
  if (a === "m19m" || a === "mail_m19m") return "宛先: m19m";
  if (a === "estate" || a === "mail_estate") return "宛先: estate";
  return null;
}
