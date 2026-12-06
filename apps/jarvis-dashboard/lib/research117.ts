/**
 * 117 物件調査代行係の台帳（Supabase property_research_117_runs・回ごとに1行）。
 * 書くのは scripts/jarvis_property_research_117.py --mode apply。画面は /agent-handoffs。
 * 件数と成否だけ（物件名・URL・金額は無い）。ここは純粋関数だけ（テスト用）。
 */

export type Research117Row = {
  run_id: string;
  run_date: string;
  planned_owner: string | null;
  holder: string | null;
  is_proxy: boolean;
  trigger: string | null;
  targets: number;
  imported: number;
  inserted: number;
  updated: number;
  import_failed: number;
  held: number;
  b_lane: number;
  result: "success" | "partial" | "failed" | string;
  final_status: string | null;
  reason: string | null;
  is_test: boolean;
  finished_at: string | null;
};

export const RESEARCH117_COLS =
  "run_id,run_date,planned_owner,holder,is_proxy,trigger,targets,imported,inserted,updated,import_failed,held,b_lane,result,final_status,reason,is_test,finished_at";

const OWNER_LABEL: Record<string, string> = { hawk: "ホーク", banto: "番頭", orca: "117", matsuno: "松野さん" };
export const RESULT117_LABEL: Record<string, string> = { success: "成功", partial: "部分成功", failed: "失敗" };
const TRIGGER_LABEL: Record<string, string> = { manual: "手動", schedule: "定時", stop_notice: "止まり予告" };

export function ownerLabel(v: string | null | undefined): string {
  return v ? OWNER_LABEL[v] || v : "—";
}

export function triggerLabel(v: string | null | undefined): string {
  return v ? TRIGGER_LABEL[v] || v : "";
}

/** 担当の欄。代理の日は「予定→実際（代理）」、担当を確保しなかった日は予定だけ */
export function ownerCell(r: Pick<Research117Row, "planned_owner" | "holder" | "is_proxy">): string {
  if (!r.holder) return `${ownerLabel(r.planned_owner)}（117 は担当外）`;
  if (r.is_proxy) return `${ownerLabel(r.planned_owner)}→${ownerLabel(r.holder)}（代理）`;
  return ownerLabel(r.holder);
}

/** 件数の欄（調査・取込（新規/追記）・B・保留/失敗） */
export function countCell(r: Research117Row): string {
  const parts = [`調査${r.targets}`, `取込${r.imported}`];
  if (r.inserted || r.updated) parts[1] += `（新${r.inserted}・追${r.updated}）`;
  parts.push(`B${r.b_lane}`);
  const bad = (r.held || 0) + (r.import_failed || 0);
  if (bad) parts.push(`保留・失敗${bad}`);
  return parts.join("・");
}

/** 直近 N 日の集計（試しの行は除く） */
export function summarize117(rows: Research117Row[]): {
  runs: number;
  success: number;
  partial: number;
  failed: number;
  proxy: number;
  imported: number;
  b_lane: number;
} {
  const real = rows.filter((r) => !r.is_test);
  return {
    runs: real.length,
    success: real.filter((r) => r.result === "success").length,
    partial: real.filter((r) => r.result === "partial").length,
    failed: real.filter((r) => r.result === "failed").length,
    proxy: real.filter((r) => r.is_proxy).length,
    imported: real.reduce((a, r) => a + (r.imported || 0), 0),
    b_lane: real.reduce((a, r) => a + (r.b_lane || 0), 0),
  };
}
