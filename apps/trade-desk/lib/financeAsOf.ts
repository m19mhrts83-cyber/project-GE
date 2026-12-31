/** 年×費目の実績（kurashift_finance_category_year）が、いつ時点の数字かを出す。 */

import { tokyoYmd } from "./reFinanceYtd";

export type FinanceSourceRow = {
  fiscal_year: number;
  kind: string;
  file_mtime: string | null;
  metadata?: { rollup?: boolean; raw_file_mtime?: string | null } | null;
};

/**
 * サマリー CSV から入れた年は、サマリーと元の明細の古い方。
 * 取引明細から作った年（rollup）は、明細 CSV の時点。
 */
export function financeAsOf(sources: FinanceSourceRow[], year: number): Date | null {
  const mine = sources.filter((s) => s.fiscal_year === year);
  const rawAt = mine.find((s) => s.kind === "zaim_raw")?.file_mtime ?? null;
  const times = mine
    .filter((s) => s.kind === "zaim_lifeplan_summary")
    .flatMap((s) => (s.metadata?.rollup ? [rawAt] : [s.file_mtime, s.metadata?.raw_file_mtime]))
    .flatMap((t) => (t ? [Date.parse(t)] : []))
    .filter(Number.isFinite);
  return times.length ? new Date(Math.min(...times)) : null;
}

/** 「通年」「1〜6月（6/28時点）」。中身の時点で決め、今日の日付では決めない。 */
export function periodLabel(year: number, asOf: Date | null): string {
  if (!asOf) return "時点不明";
  const at = tokyoYmd(asOf);
  if (at.year > year) return "通年";
  if (at.year < year) return "時点不明";
  return `1〜${at.month}月（${at.month}/${at.day}時点）`;
}
