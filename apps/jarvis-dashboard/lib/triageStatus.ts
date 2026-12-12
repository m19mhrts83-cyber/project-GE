/** triage_items.status — Mac 夜間トリアージと揃える */
export type TriageStatus =
  | "pending"
  | "sent"
  | "skipped"
  | "snoozed"
  | "done"; // 旧 UI 互換（対応済み）

export const UNREAD_STATUS = "pending" as const;

export const CLOSED_STATUSES: TriageStatus[] = [
  "sent",
  "skipped",
  "snoozed",
  "done",
];

export const STATUS_LABEL: Record<TriageStatus, string> = {
  pending: "未読",
  sent: "送信済み",
  skipped: "スキップ",
  snoozed: "後で",
  done: "対応済み（旧）",
};

export function isUnread(status: string | null | undefined): boolean {
  return (status || "pending") === "pending";
}

export function isClosed(status: string | null | undefined): boolean {
  return CLOSED_STATUSES.includes((status || "") as TriageStatus);
}

export const NEEDS_REVIEW_LABEL = "要確認: 送信先が返信不可アドレス";

export const SPOOF_REVIEW_LABEL = "要確認: なりすましの可能性";

function payloadRecord(payload: unknown): Record<string, unknown> {
  return payload && typeof payload === "object" ? (payload as Record<string, unknown>) : {};
}

/** 要確認バッジの文言。支払い・漏えいの見逃し防止で上げた通知はなりすまし（フィッシング）の可能性 */
export function needsReviewLabel(payload: unknown): string {
  const why = payloadRecord(payload).must_see;
  return why === "payment" || why === "leak" ? SPOOF_REVIEW_LABEL : NEEDS_REVIEW_LABEL;
}

/** 取り込み時に付けた注意文（payload.caution）。無ければ空 */
export function reviewCaution(payload: unknown): string {
  const c = payloadRecord(payload).caution;
  return typeof c === "string" ? c.trim() : "";
}

/** 送信の最終関門が返信不可宛で止めたカード（payload.needs_review=true） */
export function needsReview(payload: unknown): boolean {
  return (
    !!payload &&
    typeof payload === "object" &&
    (payload as { needs_review?: unknown }).needs_review === true
  );
}
