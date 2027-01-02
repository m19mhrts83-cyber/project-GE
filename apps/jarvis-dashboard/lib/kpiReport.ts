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

/** 表 report_log の1行（使う列だけ） */
export type ReportLogRecord = {
  id: number;
  kind: "estimate" | "estimate_update" | "result" | "stopped" | "failed" | "notification";
  item: number;
  request_ts: string;
  work_type: string;
  agent: string;
  model: string | null;
  est_minutes_low: number | null;
  est_minutes_high: number | null;
  processing_secs: number | null;
};

/**
 * 表の行を「1行＝1作業（item＋最初の依頼の時刻）」にまとめる。見込みは当初の行。
 * 処理の分は、集計（scripts/jarvis_report_log.py の works）と同じく全部の回（実績・失敗・中止）の合計で、1回でも分が無ければ未計測。分の幅は、幅の中なら差0、外なら近い端と比べる。
 */
export function toReportRows(records: ReportLogRecord[]): ReportRow[] {
  const g = new Map<string, ReportLogRecord[]>();
  for (const r of [...records].sort((a, b) => a.id - b.id)) {
    if (r.kind === "notification") continue;
    const k = `item-${r.item}@${r.request_ts}`;
    g.set(k, [...(g.get(k) ?? []), r]);
  }
  return [...g.entries()].map(([work, list]) => {
    const first = list.find((r) => r.kind === "estimate");
    const results = list.filter((r) => r.kind === "result" || r.kind === "failed" || r.kind === "stopped");
    const actual = results.length && results.every((r) => r.processing_secs != null)
      ? results.reduce((n, r) => n + (r.processing_secs as number), 0) / 60
      : null;
    const lo = first?.est_minutes_low == null ? null : Number(first.est_minutes_low);
    const hi = first?.est_minutes_high == null ? lo : Number(first.est_minutes_high);
    const est = lo == null || hi == null ? null : actual == null ? lo : Math.min(Math.max(actual, lo), hi);
    const models = [...new Set(list.flatMap((r) => (r.model ? [r.model] : [])))];
    return { work, agent: list[0].agent, model: models.join("+") || null, work_type: list[0].work_type, est_minutes: est, actual_minutes: actual };
  });
}
