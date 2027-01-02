/**
 * 見積もり精度と監査の読み込み（サーバー専用）。
 * 精度: 本番の表 report_log を、ログイン中の利用者の権限で読む（本人の役だけが読める）。
 * 監査: 本番の記録はまだ読まない（段3の送信承認の表は別の承認）。プレビューと手元でだけ、架空の出力（lib/kpiAuditSample.json）を出す。本番は null。
 */
import { readFile } from "node:fs/promises";
import type { SupabaseClient } from "@supabase/supabase-js";
import type { AuditData } from "@/lib/kpiAudit";
import sample from "@/lib/kpiAuditSample.json";
import { toReportRows, type ReportLogRecord, type ReportRow } from "@/lib/kpiReport";

const fixture = (name: "REPORT_LOG_FIXTURE" | "AUDIT_FIXTURE") => (process.env.NODE_ENV !== "production" ? process.env[name] : undefined);
const PAGE = 1000;
const COLS = "id,kind,item,request_ts,work_type,agent,model,est_minutes_low,est_minutes_high,processing_secs";

/** 読めない時は投げる（呼ぶ側で null＝未取得にする。0件にしない） */
export async function loadReportRows(db: SupabaseClient): Promise<ReportRow[]> {
  const f = fixture("REPORT_LOG_FIXTURE");
  if (f) return (await readFile(f, "utf8")).split("\n").filter((l) => l.trim()).map((l) => JSON.parse(l) as ReportRow);
  const all: ReportLogRecord[] = [];
  for (let from = 0; ; from += PAGE) {
    const { data, error } = await db.from("report_log").select(COLS).neq("kind", "notification").order("id").range(from, from + PAGE - 1);
    if (error) throw new Error(`report_log: ${error.code || "unknown"}`);
    all.push(...((data ?? []) as ReportLogRecord[]));
    if ((data ?? []).length < PAGE) return toReportRows(all);
  }
}

/** variant はプレビューで表示を見比べるための物: zero＝読めて0件 / none＝未取得 */
export async function loadAudit(variant?: string): Promise<AuditData | null> {
  const f = fixture("AUDIT_FIXTURE");
  if (f) return JSON.parse(await readFile(f, "utf8")) as AuditData;
  if (process.env.VERCEL_ENV !== "preview" || variant === "none") return null;
  const data = sample as AuditData;
  if (variant !== "zero") return data;
  return { ...data, sources: data.sources.map((s) => ({ ...s, ok: true, judged: s.total })), findings: [] };
}
