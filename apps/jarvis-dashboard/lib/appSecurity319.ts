/**
 * 319 アプリ安全点検係: 点検の記録（/app-security-319・2026-12-21 松野さん U2=B）。
 * 表 app_security_319_runs を画面用にまとめる純関数。行を書くのは scripts/jarvis_app_security_319.py。ここは読むだけ。
 * 表には件数・種類・場所・重さだけ（鍵の値・秘密・個人情報・本文は入れない）。
 */

export type Severity = "high" | "mid" | "low";

export const SEVERITY_LABEL: Record<Severity, string> = { high: "高", mid: "中", low: "低" };
export const SEVERITY_MARK: Record<Severity, string> = { high: "🔴", mid: "🟡", low: "⚪" };
export const STATUS_LABEL: Record<string, string> = { ok: "🟢 正常", partial: "🟡 一部", failed: "🔴 失敗" };
export const KIND_LABEL: Record<string, string> = { deep: "深い点検", light: "軽い点検（週次の結果）" };

export type Finding = { id: string; category: string; location: string; severity: Severity };

export type SecurityRunRow = {
  run_id: string;
  ran_at: string;
  kind: string;
  target: string;
  status: string;
  findings_total: number | null;
  high: number | null;
  mid: number | null;
  low: number | null;
  findings: Finding[] | null;
  unconfirmed: string[] | null;
  weekly: { counts_app?: Record<string, number>; at?: string } | null;
  head_line: string | null;
};

const ORDER: Record<Severity, number> = { high: 0, mid: 1, low: 2 };

/** 高→中→低、同じ重さは場所の順。 */
export function sortFindings(items: Finding[] | null | undefined): Finding[] {
  return [...(items || [])].sort((a, b) => {
    const d = (ORDER[a.severity] ?? 3) - (ORDER[b.severity] ?? 3);
    return d !== 0 ? d : a.location.localeCompare(b.location);
  });
}

/** 件数の1行。結果が無い回・失敗の回は「指摘0件」と書かない。 */
export function countsText(r: SecurityRunRow): string {
  if (r.status === "failed") return "点検できていません（指摘0件ではありません）";
  if (r.kind === "deep" && r.findings_total == null) return "深い点検の結果がまだありません（指摘0件ではありません）";
  if (r.kind === "light") {
    const w = r.weekly?.counts_app;
    return w ? `週次の点検 要対応 ${w["要対応"] ?? 0}・注意 ${w["注意"] ?? 0}` : "週次の結果が読めませんでした（0件ではありません）";
  }
  return `指摘 ${r.findings_total ?? 0}件（高 ${r.high ?? 0}／中 ${r.mid ?? 0}／低 ${r.low ?? 0}）`;
}

/** 見られなかった所の1行（無ければ空）。 */
export function unconfirmedText(r: SecurityRunRow): string {
  const u = r.unconfirmed || [];
  return u.length ? `未確認（入口なし）: ${u.join("・")}` : "";
}

/** 最新の軽い点検（週次の結果）の1行。週次が読めなかった回は 0 件と書かない。 */
export function lightSummaryText(r: SecurityRunRow): string {
  const w = r.weekly?.counts_app;
  const un = (r.unconfirmed || []).length;
  const head = w
    ? `要対応 ${w["要対応"] ?? 0}・注意 ${w["注意"] ?? 0}`
    : "週次の結果が読めませんでした（0件ではありません）";
  return `${head}・未確認 ${un}`;
}
