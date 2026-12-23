/**
 * UI/UX採点表を「アプリ × 日本・世界」の表に組み替える（表示用・純粋関数）。
 * 札の平均点・ホームの帯・/kpi の補足が、同じ計算で3アプリ分（採点表の apps すべて）を出すための入口。
 * lib/uiuxScorecard.ts と同じ total の計算（項目0〜10 → 100点換算）。node のテストから読めるよう json は読み込まない。
 */

export type UiuxRegion = "world" | "japan";
export const UIUX_REGION_ORDER: UiuxRegion[] = ["japan", "world"];
export const UIUX_REGION_NAME: Record<UiuxRegion, string> = { japan: "日本", world: "世界" };

type AxisScores = Record<string, number>;
type ScoresByApp = Record<string, Record<string, AxisScores> | undefined>;
export type UiuxEval = { date: string; scores: ScoresByApp };
export type UiuxApp = { key: string; label: string };
export type UiuxAxis = { key: string; label: string };

export function totalOf(axisScores: AxisScores | undefined, axes: UiuxAxis[]): number | null {
  if (!axisScores) return null;
  const vals = axes.map((a) => axisScores[a.key]).filter((v): v is number => typeof v === "number");
  if (!vals.length) return null;
  return Math.round((vals.reduce((s, v) => s + v, 0) / (vals.length * 10)) * 100);
}

export type RegionRow = {
  region: UiuxRegion;
  now: number | null;
  prev: number | null;
  /** 古い順の合計点の推移 */
  trend: { date: string; score: number }[];
  /** 最新採点の軸別の点（採点表の axes の順） */
  axes: { key: string; label: string; score: number | null }[];
};
export type AppRow = { key: string; label: string; regions: Record<UiuxRegion, RegionRow> };

export function appRows(apps: UiuxApp[], axes: UiuxAxis[], evals: UiuxEval[]): AppRow[] {
  const sorted = [...evals].sort((a, b) => a.date.localeCompare(b.date));
  const latest = sorted[sorted.length - 1];
  return apps.map((app) => {
    const mk = (region: UiuxRegion): RegionRow => {
      const trend: { date: string; score: number }[] = [];
      for (const e of sorted) {
        const t = totalOf(e.scores[app.key]?.[region], axes);
        if (t != null) trend.push({ date: e.date, score: t });
      }
      const s = latest?.scores[app.key]?.[region];
      return {
        region,
        now: trend.length ? trend[trend.length - 1].score : null,
        prev: trend.length > 1 ? trend[trend.length - 2].score : null,
        trend,
        axes: axes.map((a) => ({ key: a.key, label: a.label, score: typeof s?.[a.key] === "number" ? s[a.key] : null })),
      };
    };
    return { key: app.key, label: app.label, regions: { japan: mk("japan"), world: mk("world") } };
  });
}

/** 「ダッシュボード 日本85・世界75／KURASHIFT …」の1行（/kpi の補足用） */
export function appRegionLine(rows: AppRow[]): string {
  return rows
    .map((r) => `${r.label} ${UIUX_REGION_ORDER.map((g) => `${UIUX_REGION_NAME[g]}${r.regions[g].now ?? "—"}点`).join("・")}`)
    .join("／");
}
