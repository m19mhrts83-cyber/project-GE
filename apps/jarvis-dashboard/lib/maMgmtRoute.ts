/**
 * 116 メール要対応: 管理会社・仲介の受信を専用チャンネルの会社ごとのスレッドへ出す（2026-12-29・アイテム738）。
 * 出し先を決めて投稿するのは Mac の係（scripts/jarvis_mail_action_mgmt.py・jarvis_mail_action_dio.py）。
 * ここは、誤判定を直すボタンと、［送る］の直前に別の経路で返信済みかを見る決まり。純粋関数だけ（テストから直接読む）。
 */

export const MGMT_SENDERS_KEY = "mail_action_mgmt_senders";

/** mgmtback=#consult へ戻す / mgmtmove=#管理会社 へ移す */
export type MaMgmtAction = "mgmtback" | "mgmtmove";

export function isMaMgmtAction(s: string): s is MaMgmtAction {
  return s === "mgmtback" || s === "mgmtmove";
}

const ADDR = /[\w.+\-']+@[\w-]+(?:\.[\w-]+)+/g;

export function addressesOf(text: string | null | undefined): string[] {
  return [...new Set((String(text || "").match(ADDR) || []).map((a) => a.toLowerCase()))];
}

/** 人の決定を覚える鍵。Python の写し: scripts/jarvis_mail_action_mgmt.py の sender_key。 */
export function mgmtSenderKey(row: { from_email?: string | null; folder?: string | null }): string {
  const raw = String(row.from_email || "");
  // 「名前 <アドレス>」は <> の中を見る（名前にアドレスが書かれていても間違えない）
  const addr = addressesOf(raw.match(/<([^<>]+)>\s*$/)?.[1] ?? raw)[0];
  if (addr) return addr;
  const folder = String(row.folder || "").trim();
  return folder ? `folder:${folder}` : "";
}

function asRecord(v: unknown): Record<string, unknown> {
  return v && typeof v === "object" && !Array.isArray(v) ? { ...(v as Record<string, unknown>) } : {};
}

/** 差出人ごとの決定を1件足した sync_meta の値。壊れた値は上書きせず例外（ほかの決定を消さない）。 */
export function withSenderChoice(raw: unknown, key: string, to: "mgmt" | "consult", at: string): string {
  const doc = asRecord(typeof raw === "string" && raw.trim() ? JSON.parse(raw) : raw);
  return JSON.stringify({ ...doc, senders: { ...asRecord(doc.senders), [key]: { to, at } } });
}

/** ボタンを押した後の payload。出した印を外すので、係か次の定時が出し直す。 */
export function mgmtRoutePayload(
  payload: Record<string, unknown> | null | undefined,
  action: MaMgmtAction,
  at: string,
): Record<string, unknown> {
  const out = asRecord(payload);
  out.mgmt_route = { status: action === "mgmtback" ? "returned" : "requested", at };
  delete out.slack_ma_posted_at;
  delete out.slack_ma_pending;
  // 前の場所に出た案は閉じる（移した先で新しく頼む。古い案の［送る］は「見送り済み」で止まる）
  const dio = asRecord(out.dio);
  if (["queued", "handed", "proposed", "revise_queued"].includes(String(dio.status || ""))) {
    out.dio = { ...dio, status: "dismissed", dismissed_at: at, dismissed_by: action };
  }
  return out;
}

export function mgmtRouteBlocks(action: MaMgmtAction): Array<Record<string, unknown>> {
  const text =
    action === "mgmtback"
      ? "↩️ *#consult へ戻します*（数分でカードが出ます。夜は朝8時以降）\nこの差出人のメールは、次からも #consult に出します"
      : "📁 *#管理会社 へ移します*（数分で会社のスレッドに出ます。夜は朝8時以降）\nこの差出人のメールは、次からも #管理会社 に出します";
  return [{ type: "section", text: { type: "mrkdwn", text } }];
}

/** triage_items.received_at（JST の「YYYY/MM/DD HH:MM」）→ ms。読めなければ null。 */
export function receivedAtMs(text: string | null | undefined): number | null {
  const m = String(text || "").match(/^\s*(\d{4})[/-](\d{1,2})[/-](\d{1,2})[ T](\d{1,2}):(\d{2})/);
  if (!m) return null;
  const [y, mo, d, h, mi] = m.slice(1).map(Number);
  return Date.UTC(y, mo - 1, d, h - 9, mi);
}

export function normSubject(subject: string | null | undefined): string {
  return String(subject || "")
    .replace(/^\s*((re|fw|fwd|返信|転送)\s*[:：]\s*)+/i, "")
    .replace(/\s+/g, "")
    .toLowerCase();
}

export type SentMessage = { id: string; threadId: string; at: number; to: string; subject: string };

/**
 * 受信より後に、相手へ同じ件名（か同じスレッド）で送った物。転送は返信と数えない。
 * Python の写し: scripts/jarvis_mail_action_dio.py の find_sent_reply。
 */
export function sentReplyOf(
  sent: SentMessage[],
  q: { to: string[]; since: number; subject: string; threadId?: string | null },
): SentMessage | null {
  const subject = normSubject(q.subject);
  return (
    sent.find(
      (s) =>
        s.at >= q.since &&
        !/^\s*(fw|fwd|転送)\s*[:：]/i.test(s.subject) &&
        addressesOf(s.to).some((a) => q.to.includes(a)) &&
        ((!!q.threadId && s.threadId === q.threadId) || (!!subject && normSubject(s.subject) === subject)),
    ) || null
  );
}
