/**
 * KPI「通勤ブリーフ：話した件数÷載せた件数」（アイテム589）の数え方。純関数だけ（送り元は Mac の scripts/jarvis_kpi_commute_brief.py）。
 * まとめが無い日の「話した件数」は null。0 とせず、率の分母にも入れない。
 */
export type CommuteDay = {
  day: string;
  loaded: number;
  spoken: number | null;
  /** stated＝まとめに数字があった、matched＝載せた項目とまとめの突き合わせ（推定）、none＝まとめなし */
  how: "stated" | "matched" | "none";
};

export const COMMUTE_WINDOW = 14;
/** 前の期間と比べるのに要る、まとめがあった日の数（1〜2日だけの率で上下を言わない） */
export const COMMUTE_MIN_DAYS = 3;

export type CommuteSum = {
  /** ブリーフを出した日 */
  briefs: number;
  /** そのうち、話した件数が数えられた日 */
  counted: number;
  estimated: number;
  spoken: number;
  loaded: number;
  rate: number | null;
};

export function commuteDays(rows: { payload: unknown }[]): CommuteDay[] {
  return rows
    .map((r) => r.payload as CommuteDay | null)
    .filter((p): p is CommuteDay => !!p && typeof p.day === "string" && Number(p.loaded) > 0)
    .sort((a, b) => a.day.localeCompare(b.day));
}

export const commuteRate = (d: CommuteDay) => (d.spoken == null ? null : Math.round((100 * d.spoken) / d.loaded));

/** from 以上 to 以下（YYYY-MM-DD）の合計。率は、話した件数が分かる日だけで割る */
export function commuteSum(days: CommuteDay[], from: string, to: string): CommuteSum {
  const xs = days.filter((d) => d.day >= from && d.day <= to);
  const got = xs.filter((d) => d.spoken != null);
  const spoken = got.reduce((a, d) => a + (d.spoken as number), 0);
  const loaded = got.reduce((a, d) => a + d.loaded, 0);
  return {
    briefs: xs.length,
    counted: got.length,
    estimated: got.filter((d) => d.how === "matched").length,
    spoken,
    loaded,
    rate: loaded ? Math.round((100 * spoken) / loaded) : null,
  };
}
