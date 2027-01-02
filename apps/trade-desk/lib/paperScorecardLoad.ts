/**
 * 成績表の入力を既存の表から読む（読み取りだけ。書き込み・表の変更はしない）。
 * 画面（anon＋ログイン）と書き出し（service role）の両方から使う。
 */
import config from "@/config/paper_scorecard.json";
import {
  addDays,
  computeScorecard,
  type Scorecard,
  type Thresholds,
} from "./paperScorecard";
import type { LivePosition } from "./paperScorecardKpi";

export const THRESHOLDS = config as unknown as Thresholds;

// supabase-js のクライアント型に依存しない最小の形
type Q = {
  select: (cols: string) => Q;
  eq: (c: string, v: unknown) => Q;
  in: (c: string, v: unknown[]) => Q;
  gte: (c: string, v: unknown) => Q;
  order: (c: string, o?: { ascending: boolean }) => Q;
  range: (a: number, b: number) => Q;
  maybeSingle: () => PromiseLike<{ data: unknown; error?: unknown }>;
  then: PromiseLike<{ data: unknown[] | null; error: unknown }>["then"];
};
export type SbLike = { from: (t: string) => Q };

async function allRows<T>(build: () => Q): Promise<T[]> {
  const out: T[] = [];
  for (let off = 0; off < 20000; off += 1000) {
    const res = (await build().range(off, off + 999)) as { data: T[] | null; error: unknown };
    if (res.error) throw new Error(`成績表: 読み取り失敗 ${JSON.stringify(res.error)}`);
    const rows = res.data ?? [];
    out.push(...rows);
    if (rows.length < 1000) break;
  }
  return out;
}

/** 実売買（mode=live）の建玉。約定の履歴は payload.fills（jarvis_kurashift_stock_order.py --record-fill が足す） */
export const loadLivePositions = (sb: SbLike) =>
  allRows<LivePosition>(() => sb.from("trade_positions").select("id, payload").eq("mode", "live").order("id"));

export function jstToday(now = new Date()): string {
  return new Intl.DateTimeFormat("sv-SE", { timeZone: "Asia/Tokyo" }).format(now);
}

export async function loadScorecard(
  sb: SbLike,
  opts: { today?: string; from?: string | null } = {}
): Promise<Scorecard> {
  const today = opts.today ?? jstToday();
  const riskRes = (await sb
    .from("trade_risk_state")
    .select("capital_jpy")
    .eq("id", "paper")
    .maybeSingle()) as { data: { capital_jpy: number | string | null } | null; error?: unknown };
  if (riskRes.error) throw new Error(`成績表: 読み取り失敗 ${JSON.stringify(riskRes.error)}`);
  const capital = riskRes.data?.capital_jpy != null ? Number(riskRes.data.capital_jpy) : null;

  const daily = await allRows<{
    trade_date: string;
    equity: number;
    payload?: { capital_jpy?: number | string | null } | null;
  }>(() =>
    sb.from("trade_daily_pnl").select("trade_date, equity, payload").eq("mode", "paper").order("trade_date")
  );
  const positions = await allRows<{
    symbol: string; opened_at: string; closed_at: string | null; status: string;
    stop_price: number | null; realized_pnl: number | null;
  }>(() =>
    sb
      .from("trade_positions")
      .select("symbol, opened_at, closed_at, status, stop_price, realized_pnl")
      .eq("mode", "paper")
      .order("opened_at")
  );
  const signals = await allRows<{ signal_date: string; symbol: string; side: string }>(() =>
    sb.from("trade_signals").select("signal_date, symbol, side").eq("status", "paper").order("signal_date")
  );
  const reviews = await allRows<{
    week_start: string; user_comment: string | null; payload: Record<string, unknown> | null;
  }>(() => sb.from("trade_reviews").select("week_start, user_comment, payload").order("week_start"));

  const start =
    opts.from ?? daily[0]?.trade_date ?? signals[0]?.signal_date ?? null;
  const symbols = Array.from(
    new Set([THRESHOLDS.benchmark_symbol, ...signals.map((s) => s.symbol), ...positions.map((p) => p.symbol)])
  );
  const prices = start
    ? await allRows<{ symbol: string; trade_date: string; close: number | null }>(() =>
        sb
          .from("trade_prices")
          .select("symbol, trade_date, close")
          .in("symbol", symbols)
          .gte("trade_date", addDays(start, -10))
          .order("trade_date")
      )
    : [];

  const data = { capital, daily, positions, signals, prices, reviews };
  const trial = opts.from ?? THRESHOLDS.trial_start ?? null;
  const card = computeScorecard({ today, from: trial, ...data }, THRESHOLDS);
  if (trial && trial > (daily[0]?.trade_date ?? trial)) {
    const b = computeScorecard({ today: addDays(trial, -1), ...data }, THRESHOLDS);
    card.before = {
      from: b.from,
      to: b.to,
      decisions: b.decisions,
      returnPct: b.raw.returnPct,
      benchmarkPct: b.raw.benchmarkPct,
      maxDrawdownPct: b.raw.maxDrawdownPct,
      greenCount: b.greenCount,
    };
  }
  return card;
}
