/**
 * 見積もり精度（ミッション011・アイテム855）の数え方。1行＝1作業。
 * 分の見込みと処理の実績がそろった物だけを「測れた」にする。無い値は null（未計測）で、0 を入れない。
 * 担当×モデル×作業種別の中だけで数え、違う業務を順位づけしない。
 */
export type ReportRow = {
  work: string;
  agent: string;
  model: string | null;
  work_type: string;
  est_minutes: number | null;
  actual_minutes: number | null;
};

export type AccuracyGroup = {
  agent: string;
  model: string;
  workType: string;
  total: number;
  measured: number;
  unmeasured: number;
  ratePct: number;
  medianActualMin: number | null;
  actualN: number;
  medianAbsErrMin: number | null;
  medianAbsErrPct: number | null;
  /** 件数が少ないので参考値 */
  thin: boolean;
};

export const THIN_N = 5;

export function median(v: number[]): number | null {
  if (!v.length) return null;
  const s = [...v].sort((a, b) => a - b);
  const m = Math.floor(s.length / 2);
  return s.length % 2 ? s[m] : (s[m - 1] + s[m]) / 2;
}

export function accuracy(rows: ReportRow[]): AccuracyGroup[] {
  const g = new Map<string, ReportRow[]>();
  for (const r of rows) {
    const k = JSON.stringify([r.work_type, r.agent, r.model ?? "未計測"]);
    g.set(k, [...(g.get(k) ?? []), r]);
  }
  return [...g.entries()]
    .sort(([a], [b]) => a.localeCompare(b, "ja"))
    .map(([k, list]) => {
      const [workType, agent, model] = JSON.parse(k) as string[];
      const actual = list.flatMap((r) => (r.actual_minutes == null ? [] : [r.actual_minutes]));
      const both = list.filter((r) => r.est_minutes != null && r.actual_minutes != null);
      const abs = both.map((r) => Math.abs((r.actual_minutes as number) - (r.est_minutes as number)));
      const pct = both.filter((r) => (r.est_minutes as number) > 0).map((r) => (Math.abs((r.actual_minutes as number) - (r.est_minutes as number)) / (r.est_minutes as number)) * 100);
      const p = median(pct);
      return {
        agent,
        model,
        workType,
        total: list.length,
        measured: both.length,
        unmeasured: list.length - both.length,
        ratePct: Math.round((both.length / list.length) * 100),
        medianActualMin: median(actual),
        actualN: actual.length,
        medianAbsErrMin: median(abs),
        medianAbsErrPct: p == null ? null : Math.round(p),
        thin: both.length < THIN_N,
      };
    });
}
