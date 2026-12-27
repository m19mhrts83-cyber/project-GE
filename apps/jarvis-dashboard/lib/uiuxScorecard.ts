import raw from "@/config/uiux_scorecard.json";
import { isAppEval } from "@/lib/uiuxByApp";

/** UI/UX採点表（config/uiux_scorecard.json）の読み出しと計算 */

export type Region = "world" | "japan";
export const REGIONS: Region[] = ["world", "japan"];
export const REGION_LABEL: Record<Region, string> = { world: "世界", japan: "日本" };

export type Axis = { key: string; label: string; question: string; world_bar: string; japan_bar: string };
export type AppDef = { key: string; label: string; href: string };
export type Benchmark = { name: string; url: string };
/** target_region が目標。もう一方の地域の点は参考線（一流水準）として表示する */
export type Goal = { set_on: string; review_on: string; target_region: Region; world: number; japan: number; note?: string };
export type ImprovementStatus = "todo" | "doing" | "done";
/** status なし＝todo 扱い。done_on（YYYY-MM-DD）と pr（URL）は済みにした時に付ける */
export type Improvement = { axis: string; gap: string; next: string; status?: ImprovementStatus; done_on?: string; pr?: string };
export type Evaluation = {
  date: string;
  /** "app"（無ければ app）＝アプリ全体の点。"/mail" のようなページの道＝そのページだけの点（札・推移・帯には出さない） */
  scope?: string;
  /** scope がページの時の対象アプリ */
  app?: string;
  method: string;
  by?: string;
  scores: Record<string, Record<Region, Record<string, number>>>;
  improvements: Record<string, Improvement[]>;
  /** その日に採点し直した軸。無い評価は全軸の採点 */
  rescored?: { app: string; axis: string; world: number; japan: number; note: string; page?: string; pr?: string }[];
};
export type Scorecard = {
  apps: AppDef[];
  axes: Axis[];
  benchmarks: Record<Region, Benchmark[]>;
  goals: Goal[];
  evaluations: Evaluation[];
};

export const scorecard = raw as unknown as Scorecard;

/** 項目0〜10の合計を100点換算（未採点の項目は除いて割る） */
export function total(axisScores: Record<string, number> | undefined, axes: Axis[] = scorecard.axes): number | null {
  if (!axisScores) return null;
  const vals = axes.map((a) => axisScores[a.key]).filter((v): v is number => typeof v === "number");
  if (!vals.length) return null;
  return Math.round((vals.reduce((s, v) => s + v, 0) / (vals.length * 10)) * 100);
}

/** その日に有効なゴール（set_on が date 以前で最も新しいもの） */
export function goalAt(date: string, goals: Goal[] = scorecard.goals): Goal | null {
  const ok = goals.filter((g) => g.set_on <= date).sort((a, b) => a.set_on.localeCompare(b.set_on));
  return ok[ok.length - 1] ?? null;
}

/** アプリ全体の評価だけ（古い順）。札・ホームの帯・推移はこれを読む */
export function sortedEvaluations(evals: Evaluation[] = scorecard.evaluations): Evaluation[] {
  return evals.filter(isAppEval).sort((a, b) => a.date.localeCompare(b.date));
}

/** ページ別の評価（古い順）。小さな「ページ別」の表用 */
export function pageEvaluations(evals: Evaluation[] = scorecard.evaluations): Evaluation[] {
  return evals.filter((e) => !isAppEval(e)).sort((a, b) => a.date.localeCompare(b.date));
}

/** アプリ×地域の点数の推移（古い順） */
export function history(appKey: string, region: Region, evals: Evaluation[] = sortedEvaluations()): { date: string; score: number }[] {
  const out: { date: string; score: number }[] = [];
  for (const e of evals) {
    const t = total(e.scores[appKey]?.[region]);
    if (t != null) out.push({ date: e.date, score: t });
  }
  return out;
}

/** 日付ごとの全アプリ平均（古い順・小数1桁） */
export function averageHistory(region: Region, evals: Evaluation[] = sortedEvaluations(), apps: AppDef[] = scorecard.apps): { date: string; score: number }[] {
  const out: { date: string; score: number }[] = [];
  for (const e of evals) {
    const totals = apps.map((a) => total(e.scores[a.key]?.[region])).filter((v): v is number => v != null);
    if (totals.length) out.push({ date: e.date, score: Math.round((totals.reduce((s, v) => s + v, 0) / totals.length) * 10) / 10 });
  }
  return out;
}

export function improvementStatus(m: Improvement): ImprovementStatus {
  return m.status === "doing" || m.status === "done" ? m.status : "todo";
}

export function todayJst(now = new Date()): string {
  return new Intl.DateTimeFormat("sv-SE", { timeZone: "Asia/Tokyo" }).format(now);
}
