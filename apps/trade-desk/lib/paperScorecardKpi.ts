/**
 * 成績表の🟢の数と「すべて🟢が続いた週」を KPI（/kpi?b=value の R3）へ渡す。
 * 同じ更新で「実売買の記録」（R4）の件数も書く。
 * 書くのは本番だけにある設定行の measurements.green_signals・green_weeks・live_trades だけ。段・合格線・他の実測は触らない。
 * 仕組みは scripts/stock_fx_backtest/earnings/mirror.py の record_measurement と同じ:
 * 読んだ時と中身が同じ場合だけ更新し、同時の編集を上書きしない。
 */
import { addDays, daysBetween, type Scorecard } from "./paperScorecard";

export const KPI_SOURCE = "value-pipeline";
const SIGNAL_COUNT = 7;

export type SettingsStore = {
  /** 設定行の metadata（JSON 文字列）。行が無ければ null */
  read: () => Promise<string | null>;
  /** metadata が before のままなら after に替える。替えたら true */
  replace: (before: string, after: string) => Promise<boolean>;
};

export type WeekCard = Pick<Scorecard, "from" | "to" | "greenCount" | "total">;

/** その日を含む「土曜〜金曜」の週の土曜。土曜に出せず日曜〜金曜に出し直した分も、その土曜の週に入る */
function saturdayOf(day: string): string {
  const dow = new Date(`${day}T00:00:00Z`).getUTCDay(); // 0=日
  return addDays(day, -((dow + 1) % 7));
}

/**
 * 7つすべて🟢の週が、今週からさかのぼって何週続いているか。
 * - 1週に数えるのは最初の1枚（平日の試しの書き出しで週の結果を変えない）
 * - 期間の始まりが今の成績表と違うもの（--from の試し・試行のやり直し前）は使わない
 * - 成績表の無い週はそこで途切れる（欠けた週を🟢とみなさない）
 */
export function countGreenWeeks(history: WeekCard[], current: WeekCard): number {
  const weeks = new Map<string, WeekCard>();
  const cards = [...history, current]
    .filter((c) => c.from === current.from && c.to <= current.to)
    .sort((a, b) => daysBetween(b.to, a.to));
  for (const c of cards) {
    const week = saturdayOf(c.to);
    if (!weeks.has(week)) weeks.set(week, c);
  }
  let n = 0;
  for (let week = saturdayOf(current.to); ; week = addDays(week, -7)) {
    const c = weeks.get(week);
    if (!c || c.total !== SIGNAL_COUNT || c.greenCount !== SIGNAL_COUNT) return n;
    n += 1;
  }
}

export type LivePosition = { payload: { fills?: unknown } | null };

/**
 * 実売買の約定の件数。建玉の行数ではなく、行ごとの payload.fills（約定1回＝1件。買い増し・一部売りも1件）を足す。
 * fills の無い行は何回の約定か分からないので、少なく数えずに投げる。
 */
export function countLiveTrades(positions: LivePosition[]): number {
  return positions.reduce((n, p) => {
    const fills = p.payload?.fills;
    if (!Array.isArray(fills) || !fills.length) throw new Error("約定の履歴（payload.fills）が無い建玉がある");
    return n + fills.length;
  }, 0);
}

/** greenWeeks・liveTrades が null（読めない）の時はその項目を触らず、前の値と日時を残す */
export async function recordGreenSignals(
  store: SettingsStore,
  sc: Pick<Scorecard, "greenCount" | "total">,
  observedAt: string,
  greenWeeks: number | null,
  liveTrades: number | null = null
): Promise<number> {
  if (sc.total !== SIGNAL_COUNT) throw new Error(`信号が${SIGNAL_COUNT}つではない（${sc.total}）`);
  for (let i = 0; i < 3; i++) {
    const before = await store.read();
    if (before == null) throw new Error("KPI の設定行が無い");
    const metadata = JSON.parse(before);
    metadata.measurements = {
      ...(metadata.measurements ?? {}),
      green_signals: { value: sc.greenCount, observed_at: observedAt },
      ...(greenWeeks == null ? {} : { green_weeks: { value: greenWeeks, observed_at: observedAt } }),
      ...(liveTrades == null ? {} : { live_trades: { value: liveTrades, observed_at: observedAt } }),
    };
    if (await store.replace(before, JSON.stringify(metadata))) return sc.greenCount;
  }
  throw new Error("KPI の設定行が編集中で書けない");
}
