/**
 * 見積もり精度と監査の読み込み（サーバー専用）。本番の表はまだ無いので、本番では null（画面は「元なし」）。
 * 本番以外で、架空の記録のファイルを環境変数で指した時だけ読む（REPORT_LOG_FIXTURE＝1行1作業の JSONL、AUDIT_FIXTURE＝JSON）。
 */
import { readFile } from "node:fs/promises";
import type { AuditData } from "@/lib/kpiAudit";
import type { ReportRow } from "@/lib/kpiReport";

const fixture = (name: "REPORT_LOG_FIXTURE" | "AUDIT_FIXTURE") => (process.env.NODE_ENV !== "production" ? process.env[name] : undefined);

export async function loadReportRows(): Promise<ReportRow[] | null> {
  const f = fixture("REPORT_LOG_FIXTURE");
  if (!f) return null;
  return (await readFile(f, "utf8")).split("\n").filter((l) => l.trim()).map((l) => JSON.parse(l) as ReportRow);
}

export async function loadAudit(): Promise<AuditData | null> {
  const f = fixture("AUDIT_FIXTURE");
  return f ? (JSON.parse(await readFile(f, "utf8")) as AuditData) : null;
}
