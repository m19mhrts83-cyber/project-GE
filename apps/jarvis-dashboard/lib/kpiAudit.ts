/**
 * 監査の画面（ミッション011・アイテム855）。見られるのは松野さん本人の役だけ。ボットの役では件数の1行も出さない。
 * 判定は表に持たず、監査の道具（scripts/jarvis_audit_events.py）が毎回作る。持つのは ID だけで本文は無い。
 */
export type AuditFinding = {
  id: string;
  verdict: "正常" | "疑い" | "判定不能";
  rule: string;
  evidence: { key: string; href?: string | null }[];
  owner: string | null;
  status: "未対応" | "確認中" | "解決" | "問題なし" | null;
};
export type AuditSource = { source: string; ok: boolean; judged: number | null; total: number | null; last_read_at: string | null };
export type AuditData = { sample?: boolean; sources: AuditSource[]; findings: AuditFinding[] };

export const SAMPLE_MARK = "架空の出力（13場面）です。本番の記録はまだ読んでいません";

/** プレビューの例の指定。1行→詳細→戻る で同じ例を保つ */
export const auditQuery = (variant?: string): string => (variant === "zero" || variant === "none" ? `?audit=${variant}` : "");

export const RULE_LABEL: Record<string, string> = {
  missing_approval: "必要な承認が記録に無い",
  version_mismatch: "承認と違う版",
  hash_mismatch: "宛先・件名・本文・添付が承認と違う",
  duplicate_send: "二重の送信",
  abnormal_retry: "短時間の再試行",
  approver_not_owner: "本人の役でない承認",
  actor_unconfirmed: "操作した人が未確定",
  sent_before_approval: "承認より前の送信",
  schedule_missing: "定時の欠落",
  schedule_contradiction: "定時の結果の矛盾",
  source_changed: "元の記録の書き換え",
  source_unreadable: "記録を読めない",
  route_undefined: "送信の道が未登録",
  no_result: "結果の記録が無い",
  hash_missing: "照合の印が無い",
  ok: "問題なし",
};

/** 失敗（役が分からない・エラー）は見せない側に倒す */
export const canSeeAudit = (viewer: unknown): boolean => viewer === "owner";

/** 本人の役でなければ、記録を読みにも行かない */
export async function loadAuditForViewer(viewer: unknown, load: () => Promise<AuditData | null>): Promise<{ allowed: false } | { allowed: true; data: AuditData | null }> {
  if (!canSeeAudit(viewer)) return { allowed: false };
  return { allowed: true, data: await load().catch(() => null) };
}

export function auditCounts(d: AuditData) {
  const read = d.sources.flatMap((s) => (s.last_read_at ? [Date.parse(s.last_read_at)] : [])).filter(Number.isFinite);
  return {
    suspect: d.findings.filter((f) => f.verdict === "疑い").length,
    unknown: d.findings.filter((f) => f.verdict === "判定不能").length,
    down: d.sources.filter((s) => !s.ok).map((s) => s.source),
    /** いちばん古い「最後に読めた時刻」（新しい方を出すと、止まった記録元が隠れる） */
    lastReadAt: read.length ? new Date(Math.min(...read)).toISOString() : null,
  };
}
