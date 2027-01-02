/**
 * 紙の売買の成績表（アイテム433・第0段）。AI を呼ばない純粋な計算。
 * 入力は既存の表（trade_daily_pnl / trade_positions / trade_signals / trade_prices / trade_reviews）の行。
 * 新しい表・列は要らない。合格線は config/paper_scorecard.json 1か所。
 * 画面（/paper）と書き出し（scripts/paperScorecard.ts）が同じ関数を使う。
 */

export type Light = "green" | "yellow" | "red" | "gray";

export const LIGHT_ICON: Record<Light, string> = {
  green: "🟢",
  yellow: "🟡",
  red: "🔴",
  gray: "⚪",
};

export type Thresholds = {
  /** 試行の開始日。これ以降の売買だけで7指標を数える（省略時は全期間） */
  trial_start?: string | null;
  benchmark_symbol: string;
  benchmark_label: string;
  answer_check_days: number;
  period: {
    min_weeks: { green: number; yellow: number };
    min_decisions: { green: number; yellow: number };
  };
  max_drawdown_pct: { green: number; yellow: number };
  profit_loss_ratio: { green: number; yellow: number };
  answer_hit_rate_pct: { green: number; yellow: number };
  review_rate_pct: { green: number; yellow: number };
};

export type DailyPnlRow = {
  trade_date: string;
  equity: number | string | null;
  /** その日の仮の売買の元手（省略時は payload.capital_jpy を参照） */
  capital_jpy?: number | string | null;
  payload?: { capital_jpy?: number | string | null } | null;
};
export type PositionRow = {
  symbol: string;
  opened_at: string;
  closed_at: string | null;
  status: string;
  stop_price: number | string | null;
  realized_pnl: number | string | null;
};
export type SignalRow = { signal_date: string; symbol: string; side: string };
export type PriceRow = { symbol: string; trade_date: string; close: number | string | null };
export type ReviewRow = {
  week_start: string;
  user_comment: string | null;
  payload: Record<string, unknown> | null;
};

export type ScorecardInput = {
  /** 期間の終わり（JST の今日）。YYYY-MM-DD */
  today: string;
  /** 期間の始まり。省略時は最初の日次記録の日 */
  from?: string | null;
  /** 仮の運用資金（始値の基準にだけ使う。出力には出さない） */
  capital: number | null;
  daily: DailyPnlRow[];
  positions: PositionRow[];
  signals: SignalRow[];
  prices: PriceRow[];
  reviews: ReviewRow[];
};

export type Metric = {
  key: string;
  title: string;
  light: Light;
  /** 一番大きく見せる値 */
  value: string;
  /** 補足（1〜2行） */
  note: string;
  /** 合格線の説明 */
  rule: string;
};

export type Scorecard = {
  from: string | null;
  to: string;
  weeks: number | null;
  decisions: number;
  metrics: Metric[];
  greenCount: number;
  total: number;
  /** 試行の開始日より前の成績（参考。7指標には入れない） */
  before?: {
    from: string | null;
    to: string;
    decisions: number;
    returnPct: number | null;
    benchmarkPct: number | null;
    maxDrawdownPct: number | null;
    greenCount: number;
  } | null;
  raw: {
    returnPct: number | null;
    benchmarkPct: number | null;
    maxDrawdownPct: number | null;
    winRate: number | null;
    profitLossRatio: number | null;
    closedTrades: number;
    noStopCount: number;
    breachCount: number;
    answerHitRate: number | null;
    answerEvaluated: number;
    reviewRate: number | null;
  };
};

const num = (v: unknown): number | null => {
  if (v == null || v === "") return null;
  const n = Number(v);
  return Number.isFinite(n) ? n : null;
};

const d10 = (s: string): string => String(s).slice(0, 10);

export function daysBetween(a: string, b: string): number {
  const ms = Date.parse(`${d10(b)}T00:00:00Z`) - Date.parse(`${d10(a)}T00:00:00Z`);
  return Math.round(ms / 86_400_000);
}

export function addDays(s: string, n: number): string {
  const t = Date.parse(`${d10(s)}T00:00:00Z`) + n * 86_400_000;
  return new Date(t).toISOString().slice(0, 10);
}

/** その日を含む週の月曜 */
export function mondayOf(s: string): string {
  const dow = new Date(`${d10(s)}T00:00:00Z`).getUTCDay(); // 0=日
  return addDays(s, -((dow + 6) % 7));
}

const pct = (v: number | null, digits = 1): string =>
  v == null ? "—" : `${(v * 100).toFixed(digits)}%`;
const pctSigned = (v: number | null, digits = 1): string => {
  if (v == null) return "—";
  const x = (v * 100).toFixed(digits);
  return v > 0 ? `+${x}%` : v < 0 ? `−${Math.abs(v * 100).toFixed(digits)}%` : "±0%";
};

type PriceMap = Map<string, { d: string; c: number }[]>;

function buildPriceMap(rows: PriceRow[]): PriceMap {
  const m: PriceMap = new Map();
  for (const r of rows) {
    const c = num(r.close);
    if (c == null) continue;
    const arr = m.get(r.symbol) ?? [];
    arr.push({ d: d10(r.trade_date), c });
    m.set(r.symbol, arr);
  }
  for (const arr of m.values()) arr.sort((a, b) => (a.d < b.d ? -1 : 1));
  return m;
}

/** date 以前で最後の終値 */
function closeOnOrBefore(arr: { d: string; c: number }[] | undefined, date: string) {
  if (!arr) return null;
  let hit: { d: string; c: number } | null = null;
  for (const x of arr) {
    if (x.d <= date) hit = x;
    else break;
  }
  return hit;
}
/** date より前で最後の終値 */
function closeBefore(arr: { d: string; c: number }[] | undefined, date: string) {
  return closeOnOrBefore(arr, addDays(date, -1));
}
/** date 以降で最初の終値 */
function closeOnOrAfter(arr: { d: string; c: number }[] | undefined, date: string) {
  if (!arr) return null;
  return arr.find((x) => x.d >= date) ?? null;
}

export function computeScorecard(input: ScorecardInput, th: Thresholds): Scorecard {
  const to = d10(input.today);
  const daily = [...input.daily]
    .filter((r) => num(r.equity) != null)
    .sort((a, b) => (a.trade_date < b.trade_date ? -1 : 1));
  const firstDate =
    input.from ??
    daily[0]?.trade_date ??
    input.signals.map((s) => s.signal_date).sort()[0] ??
    null;
  const from = firstDate ? d10(firstDate) : null;
  const inRange = (d: string | null) => d != null && from != null && d10(d) >= from && d10(d) <= to;

  const weeks = from ? Math.max(0, daysBetween(from, to)) / 7 : null;

  // 売買の判断件数（hold は数えない）
  const decisionSignals = input.signals.filter(
    (s) => s.side !== "hold" && inRange(s.signal_date)
  );
  const decisions = decisionSignals.length;

  // --- 損益と物差し（元手の変更による差額は利益・下げ幅に数えない）---
  const series = daily.filter((r) => inRange(r.trade_date));
  const prior = from ? [...daily].reverse().find((r) => r.trade_date < from) : undefined;
  const rowCap = (r?: DailyPnlRow) => num(r?.capital_jpy ?? r?.payload?.capital_jpy);
  const startCap = rowCap(series[0]);
  const baseline = prior ? num(prior.equity) : (startCap ?? input.capital);
  const lastEq = series.length ? num(series[series.length - 1]!.equity) : null;

  // 日次で元手の増減 (curCap - prevCap) を除いて時間加重リターンと最大下げ幅を連鎖計算する。
  // 元手が一度も変わらない場合は、従来の lastEq / baseline - 1 と完全に一致する。
  let returnPct: number | null = null;
  let maxDd: number | null = null;
  if (series.length > 0) {
    let wealth = 1.0;
    let peakW = 1.0;
    let worst = 0;
    let prevEq = baseline != null && baseline > 0 ? baseline : num(series[0]!.equity);
    let prevCap = prior ? (rowCap(prior) ?? startCap ?? input.capital) : (startCap ?? input.capital);
    for (const r of series) {
      const e = num(r.equity)!;
      const curCap = rowCap(r) ?? prevCap;
      const dC = curCap != null && prevCap != null ? curCap - prevCap : 0;
      const denom = prevEq != null ? prevEq + dC : null;
      if (denom != null && denom > 0) {
        wealth = wealth * (e / denom);
      }
      if (wealth > peakW) peakW = wealth;
      if (peakW > 0) worst = Math.max(worst, (peakW - wealth) / peakW);
      prevEq = e;
      prevCap = curCap;
    }
    returnPct = baseline != null && baseline > 0 && lastEq != null ? wealth - 1 : null;
    maxDd = worst;
  }

  const prices = buildPriceMap(input.prices);
  const bench = prices.get(th.benchmark_symbol);
  let benchmarkPct: number | null = null;
  if (from && bench) {
    const b0 = closeBefore(bench, from) ?? closeOnOrAfter(bench, from);
    const lastDate = series.length ? d10(series[series.length - 1]!.trade_date) : to;
    const b1 = closeOnOrBefore(bench, lastDate);
    if (b0 && b1 && b1.d > b0.d && b0.c > 0) benchmarkPct = b1.c / b0.c - 1;
  }

  // --- 勝率・損益比（期間内に閉じた建玉）---
  const closed = input.positions.filter(
    (p) => p.status === "closed" && inRange(p.closed_at) && num(p.realized_pnl) != null
  );
  const wins = closed.filter((p) => num(p.realized_pnl)! > 0).map((p) => num(p.realized_pnl)!);
  const losses = closed.filter((p) => num(p.realized_pnl)! < 0).map((p) => -num(p.realized_pnl)!);
  const winRate = closed.length ? wins.length / closed.length : null;
  const avg = (a: number[]) => a.reduce((s, x) => s + x, 0) / a.length;
  let plRatio: number | null = null;
  let plNoLoss = false;
  if (wins.length && losses.length) plRatio = avg(wins) / avg(losses);
  else if (wins.length && !losses.length) plNoLoss = true;
  else if (!wins.length && losses.length) plRatio = 0; // 勝ちが1件も無い

  // --- 規律 ---
  const heldInRange = input.positions.filter(
    (p) => from != null && d10(p.opened_at) <= to && (p.status === "open" || (p.closed_at != null && d10(p.closed_at) >= from))
  );
  const noStop = heldInRange.filter((p) => num(p.stop_price) == null);
  // 損切りの値段を終値が割ったのに、その翌日以降まで持った建玉
  const breached = heldInRange.filter((p) => {
    const stop = num(p.stop_price);
    if (stop == null) return false;
    const arr = prices.get(p.symbol);
    if (!arr) return false;
    const end = p.status === "closed" && p.closed_at ? d10(p.closed_at) : to;
    return arr.some((x) => x.d >= d10(p.opened_at) && x.d < end && x.c <= stop);
  });

  // --- 答え合わせ（判断から N 日後）---
  const N = th.answer_check_days;
  let hit = 0;
  let evaluated = 0;
  for (const s of decisionSignals) {
    const target = addDays(s.signal_date, N);
    if (target > to) continue;
    const arr = prices.get(s.symbol);
    const p0 = closeOnOrBefore(arr, d10(s.signal_date));
    const p1 = closeOnOrAfter(arr, target);
    if (!p0 || !p1 || p1.d > addDays(target, 7)) continue; // 14日後の近くの終値が無ければ集計しない
    evaluated += 1;
    const buyLike = s.side === "buy" || s.side === "inverse_buy";
    if (buyLike ? p1.c > p0.c : p1.c < p0.c) hit += 1;
  }
  const answerHitRate = evaluated > 0 ? hit / evaluated : null;

  // --- 振り返りの実施率（人の振り返りだけ数える。資産の自動レビュー行は数えない）---
  const reviewedWeeks = new Set<string>();
  if (from) {
    const w0 = mondayOf(from);
    for (const r of input.reviews) {
      const w = d10(r.week_start);
      if (w < w0 || w > to) continue;
      const human =
        (r.user_comment ?? "").trim() !== "" ||
        (r.payload && (r.payload as Record<string, unknown>).review_kind === "paper_weekly");
      if (human) reviewedWeeks.add(w);
    }
  }
  // 分母は「振り返りの期限が来た週」。週（開始日から7日ずつ）の振り返りは、週が明けた日（土曜）に
  // 成績表を書き出した後で行うので、書き出しの日に締まった週はまだ期限前。数えると、毎週の振り返りを
  // 欠かさなくても1週分足りない率になる（アイテム589）。翌日以降は期限が来た週として数える。
  const daysIn = from ? Math.max(0, daysBetween(from, to)) : 0;
  const weeksDue = daysIn > 0 ? Math.floor((daysIn - 1) / 7) : 0;
  const reviewRate =
    reviewedWeeks.size > 0 && weeksDue > 0 ? Math.min(1, reviewedWeeks.size / weeksDue) : null;

  // ===== 信号の判定 =====
  const metrics: Metric[] = [];

  // 1 期間・件数
  {
    const p = th.period;
    const w = weeks ?? 0;
    let light: Light = "red";
    if (w >= p.min_weeks.green && decisions >= p.min_decisions.green) light = "green";
    else if (w >= p.min_weeks.yellow && decisions >= p.min_decisions.yellow) light = "yellow";
    metrics.push({
      key: "period",
      title: "期間・件数",
      light,
      value: `${w.toFixed(1)}週・${decisions}件`,
      note: from ? `${from} 〜 ${to} の売買の判断` : "記録なし",
      rule: `🟢 ${p.min_weeks.green}週以上かつ${p.min_decisions.green}件以上（🟡 ${p.min_weeks.yellow}週・${p.min_decisions.yellow}件）`,
    });
  }

  // 2 損益 vs 物差し
  {
    let light: Light = "gray";
    if (returnPct != null && benchmarkPct != null) {
      light =
        returnPct > benchmarkPct && returnPct > 0 ? "green" : returnPct >= 0 || returnPct > benchmarkPct ? "yellow" : "red";
    }
    metrics.push({
      key: "return",
      title: "損益（物差し比）",
      light,
      value: pctSigned(returnPct),
      note:
        benchmarkPct == null
          ? `${th.benchmark_label}: 未取得`
          : `${th.benchmark_label}: ${pctSigned(benchmarkPct)}（差 ${pctSigned(returnPct == null ? null : returnPct - benchmarkPct)}）`,
      rule: "🟢 物差しを上回り、かつプラス（🟡 どちらか一方だけ）",
    });
  }

  // 3 最大の下げ幅
  {
    const g = th.max_drawdown_pct.green / 100;
    const y = th.max_drawdown_pct.yellow / 100;
    const light: Light = maxDd == null ? "gray" : maxDd <= g ? "green" : maxDd <= y ? "yellow" : "red";
    metrics.push({
      key: "drawdown",
      title: "最大の下げ幅",
      light,
      value: maxDd == null ? "—" : `−${(maxDd * 100).toFixed(1)}%`,
      note: "期間内の最高値からいちばん下がった幅",
      rule: `🟢 −${th.max_drawdown_pct.green}% 以内（🟡 −${th.max_drawdown_pct.yellow}% 以内）`,
    });
  }

  // 4 損益比（勝率は参考）
  {
    const g = th.profit_loss_ratio.green;
    const y = th.profit_loss_ratio.yellow;
    let light: Light = "gray";
    if (plRatio != null) light = plRatio >= g ? "green" : plRatio >= y ? "yellow" : "red";
    else if (plNoLoss) light = "green";
    metrics.push({
      key: "plratio",
      title: "損益比",
      light,
      value: plRatio != null ? plRatio.toFixed(2) : plNoLoss ? "損失なし" : "—",
      note: `勝率（参考）${winRate == null ? "—" : pct(winRate, 0)}・決済 ${closed.length}件`,
      rule: `🟢 ${g} 以上＝平均の利益÷平均の損失（🟡 ${y} 以上）`,
    });
  }

  // 5 規律
  {
    let light: Light = "gray";
    if (heldInRange.length > 0) {
      light = breached.length > 0 ? "red" : noStop.length > 0 ? "yellow" : "green";
    }
    metrics.push({
      key: "discipline",
      title: "規律（損切り）",
      light,
      value: heldInRange.length ? `無し${noStop.length}件・破り${breached.length}件` : "—",
      note: `損切りの値段が無い売買 ${noStop.length}件／決めた損切りを割ったのに持ち続けた売買 ${breached.length}件`,
      rule: "🟢 どちらも0件（破りがあれば🔴）",
    });
  }

  // 6 答え合わせ
  {
    const g = th.answer_hit_rate_pct.green / 100;
    const y = th.answer_hit_rate_pct.yellow / 100;
    const light: Light =
      answerHitRate == null ? "gray" : answerHitRate >= g ? "green" : answerHitRate >= y ? "yellow" : "red";
    metrics.push({
      key: "answer",
      title: `答え合わせ（${N}日後）`,
      light,
      value: answerHitRate == null ? "未集計" : pct(answerHitRate, 0),
      note:
        evaluated > 0
          ? `判断${decisions}件のうち${evaluated}件で集計。買いは上がった・売りは下がったら当たり`
          : `判断から${N}日たった分の終値がまだ無い`,
      rule: `🟢 当たり率 ${th.answer_hit_rate_pct.green}% 以上（🟡 ${th.answer_hit_rate_pct.yellow}%）`,
    });
  }

  // 7 振り返り
  {
    const g = th.review_rate_pct.green / 100;
    const y = th.review_rate_pct.yellow / 100;
    const light: Light =
      reviewRate == null ? "gray" : reviewRate >= g ? "green" : reviewRate >= y ? "yellow" : "red";
    metrics.push({
      key: "review",
      title: "週の振り返り",
      light,
      value: reviewRate == null ? "記録なし" : pct(reviewRate, 0),
      note:
        reviewRate == null
          ? weeksDue === 0
            ? "振り返りの期限が来た週がまだ無い"
            : "振り返りの記録（trade_reviews）がまだ無い"
          : `期限の来た${weeksDue}週のうち ${Math.min(reviewedWeeks.size, weeksDue)}週`,
      rule: `🟢 実施率 ${th.review_rate_pct.green}% 以上（🟡 ${th.review_rate_pct.yellow}%）`,
    });
  }

  return {
    from,
    to,
    weeks,
    decisions,
    metrics,
    greenCount: metrics.filter((m) => m.light === "green").length,
    total: metrics.length,
    raw: {
      returnPct,
      benchmarkPct,
      maxDrawdownPct: maxDd,
      winRate,
      profitLossRatio: plRatio,
      closedTrades: closed.length,
      noStopCount: noStop.length,
      breachCount: breached.length,
      answerHitRate,
      answerEvaluated: evaluated,
      reviewRate,
    },
  };
}

export function beforeLine(b: NonNullable<Scorecard["before"]>): string {
  return `${b.from ?? "—"}〜${b.to}・判断${b.decisions}件・損益${pctSigned(b.returnPct)}（物差し${pctSigned(b.benchmarkPct)}）・最大の下げ幅${b.maxDrawdownPct == null ? "—" : `−${(b.maxDrawdownPct * 100).toFixed(1)}%`}。試行の数には入れない`;
}

export function headline(sc: Scorecard): string {
  return `実際の売買へ進む合格線まで: ${sc.total}つ中 ${sc.greenCount}つ達成`;
}

/** 土曜の振り返り用 Markdown。金額・資金は載せない（率と件数だけ）。 */
export function renderMarkdown(sc: Scorecard): string {
  const lines: string[] = [];
  lines.push(`# 紙の売買 成績表 ${sc.to}`);
  lines.push("");
  lines.push(`**${headline(sc)}**`);
  lines.push("");
  lines.push(`期間: ${sc.from ?? "—"} 〜 ${sc.to}（${sc.weeks == null ? "—" : sc.weeks.toFixed(1)}週）・判断 ${sc.decisions}件`);
  lines.push("");
  lines.push("| 信号 | 指標 | 値 | 補足 | 合格線 |");
  lines.push("|---|---|---|---|---|");
  for (const m of sc.metrics) {
    lines.push(`| ${LIGHT_ICON[m.light]} | ${m.title} | ${m.value} | ${m.note} | ${m.rule} |`);
  }
  lines.push("");
  if (sc.before) lines.push(`参考（試行の前）: ${beforeLine(sc.before)}`, "");
  lines.push("- 実発注なしの仮想の売買の成績。合格線は `apps/trade-desk/config/paper_scorecard.json`。⚪は未集計・未取得（不合格ではない）。");
  lines.push("- 進むかどうかを決めるのは松野さん。この表は判断の材料。");
  lines.push("");
  return lines.join("\n");
}
