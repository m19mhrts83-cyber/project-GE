/** 885: shared vocabulary; preferences are existing rule_review decisions. */
export const IMPORTANT = ["deadline", "approval", "serious_fault"] as const;
export const RESTORABLE = ["decision", "answer", "progress", "done", "coordination", "normal"] as const;
export type NotificationKind = typeof RESTORABLE[number];
export const LABELS: Record<string, string> = { deadline: "期限直前", approval: "明示承認", serious_fault: "重大な異常", decision: "急がない判断", answer: "求めた回答", progress: "着手・経過", done: "完了", coordination: "AI同士の連絡", normal: "正常・その他" };
export function validRule(source: unknown, kind: unknown, mode: unknown): boolean {
  return typeof source === "string" && /^[A-Za-z0-9_.-]{1,60}$/.test(source)
    && RESTORABLE.includes(kind as NotificationKind) && ["immediate", "digest", "quiet"].includes(String(mode));
}
export function choice(source: string, kind: NotificationKind, mode: string, op: string) {
  if (!validRule(source, kind, mode) || !/^[a-zA-Z0-9-]{1,80}$/.test(op)) throw new Error("通知の選択が不正です");
  return { surface: "rule_review", action: mode === "quiet" ? "rule_revert" : "rule_accept", source: "dashboard",
    targetType: "notification_rule", targetId: `${source}:${kind}`, idemKey: `notification:${op}`,
    subject: `${source} ${LABELS[kind]}`, payload: { notification_mode: mode, notification_source: source, notification_category: kind } };
}
