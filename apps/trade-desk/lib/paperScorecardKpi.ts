/**
 * 成績表の🟢の数を KPI（/kpi?b=value の R3「成績表の🟢」）へ渡す。
 * 書くのは本番だけにある設定行の measurements.green_signals だけ。段・合格線・他の実測は触らない。
 * 仕組みは scripts/stock_fx_backtest/earnings/mirror.py の record_measurement と同じ:
 * 読んだ時と中身が同じ場合だけ更新し、同時の編集を上書きしない。
 */
import type { Scorecard } from "./paperScorecard";

export const KPI_SOURCE = "value-pipeline";
const SIGNAL_COUNT = 7;

export type SettingsStore = {
  /** 設定行の metadata（JSON 文字列）。行が無ければ null */
  read: () => Promise<string | null>;
  /** metadata が before のままなら after に替える。替えたら true */
  replace: (before: string, after: string) => Promise<boolean>;
};

export async function recordGreenSignals(
  store: SettingsStore,
  sc: Pick<Scorecard, "greenCount" | "total">,
  observedAt: string
): Promise<number> {
  if (sc.total !== SIGNAL_COUNT) throw new Error(`信号が${SIGNAL_COUNT}つではない（${sc.total}）`);
  for (let i = 0; i < 3; i++) {
    const before = await store.read();
    if (before == null) throw new Error("KPI の設定行が無い");
    const metadata = JSON.parse(before);
    metadata.measurements = {
      ...(metadata.measurements ?? {}),
      green_signals: { value: sc.greenCount, observed_at: observedAt },
    };
    if (await store.replace(before, JSON.stringify(metadata))) return sc.greenCount;
  }
  throw new Error("KPI の設定行が編集中で書けない");
}
