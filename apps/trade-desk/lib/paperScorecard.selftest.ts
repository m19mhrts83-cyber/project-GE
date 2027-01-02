/**
 * Run: npx tsx lib/paperScorecard.selftest.ts
 * 仮の銘柄・仮の数字だけを使う（実データなし）。
 */
import {
  addDays,
  computeScorecard,
  headline,
  mondayOf,
  renderMarkdown,
  type ScorecardInput,
  type Thresholds,
} from "./paperScorecard";

function assert(cond: unknown, msg: string): asserts cond {
  if (!cond) throw new Error(msg);
}

const th: Thresholds = {
  benchmark_symbol: "BENCH",
  benchmark_label: "仮の物差し",
  answer_check_days: 14,
  period: { min_weeks: { green: 8, yellow: 4 }, min_decisions: { green: 20, yellow: 10 } },
  max_drawdown_pct: { green: 5, yellow: 8 },
  profit_loss_ratio: { green: 1.5, yellow: 1.0 },
  answer_hit_rate_pct: { green: 55, yellow: 50 },
  review_rate_pct: { green: 80, yellow: 50 },
};

assert(addDays("2026-12-31", 1) === "2027-01-01", "addDays");
assert(mondayOf("2026-12-12") === "2026-12-07", "mondayOf 土曜→月曜");
assert(mondayOf("2026-12-07") === "2026-12-07", "mondayOf 月曜");

// --- 空データ: 全部⚪か🔴で落ちない
const empty = computeScorecard(
  { today: "2026-12-12", capital: 100, daily: [], positions: [], signals: [], prices: [], reviews: [] },
  th
);
assert(empty.total === 7 && empty.greenCount === 0, "空: 達成0");
assert(empty.metrics.find((m) => m.key === "return")!.light === "gray", "空: 損益は⚪");
assert(headline(empty).includes("7つ中 0つ"), "見出し");

// --- 仮データ: 8週・日次の資産が上がって一度下がる
const days: string[] = [];
for (let i = 0; i < 60; i++) days.push(addDays("2026-10-05", i));
const equities = days.map((_, i) => 100 + i * 0.2 - (i >= 30 && i < 35 ? 3 : 0)); // 5日間だけ −3 下がる
const prices: ScorecardInput["prices"] = [];
days.forEach((d, i) => {
  prices.push({ symbol: "BENCH", trade_date: d, close: 1000 + i }); // 物差し: 60日で約 +5.9%
  prices.push({ symbol: "AAA", trade_date: d, close: 500 + (i < 20 ? i : 20 - (i - 20)) }); // 20日目まで上がり、その後下がる
});
prices.push({ symbol: "BENCH", trade_date: "2026-10-04", close: 1000 });
const base: ScorecardInput = {
  today: addDays("2026-10-05", 59),
  capital: 100,
  daily: days.map((d, i) => ({ trade_date: d, equity: equities[i]! })),
  positions: [
    { symbol: "AAA", opened_at: "2026-10-06", closed_at: "2026-10-20", status: "closed", stop_price: 490, realized_pnl: 30 },
    { symbol: "AAA", opened_at: "2026-10-21", closed_at: "2026-10-25", status: "closed", stop_price: 400, realized_pnl: -10 },
    { symbol: "AAA", opened_at: "2026-10-26", closed_at: "2026-11-02", status: "closed", stop_price: 400, realized_pnl: 20 },
  ],
  signals: [
    { signal_date: "2026-10-06", symbol: "AAA", side: "buy" }, // +14日後も上がっている → 当たり
    { signal_date: "2026-10-30", symbol: "AAA", side: "buy" }, // 14日後は下がっている → はずれ
    { signal_date: "2026-10-20", symbol: "AAA", side: "sell" }, // 売って以降下がる → 当たり
    { signal_date: "2026-10-21", symbol: "AAA", side: "hold" }, // hold は数えない
    { signal_date: "2026-12-01", symbol: "AAA", side: "buy" }, // 14日未満 → 集計しない
  ],
  prices,
  reviews: [],
};
const sc = computeScorecard(base, th);
assert(sc.decisions === 4, `判断件数 hold 除外 ${sc.decisions}`);
assert(sc.weeks != null && sc.weeks >= 8, `週数 ${sc.weeks}`);
assert(sc.raw.returnPct != null && Math.abs(sc.raw.returnPct - (equities[59]! / 100 - 1)) < 1e-9, "損益率");
assert(sc.raw.benchmarkPct != null && Math.abs(sc.raw.benchmarkPct - (1059 / 1000 - 1)) < 1e-9, "物差しの騰落");
assert(sc.metrics.find((m) => m.key === "return")!.light === "green", "物差しを上回る → 🟢");
// 物差しを上回っても損益がマイナスなら🟡
const neg = computeScorecard(
  { ...base, daily: base.daily.map((r, i) => ({ ...r, equity: 100 - i * 0.1 })), prices: prices.map((p) => (p.symbol === "BENCH" ? { ...p, close: 3000 - 2 * Number(p.close) } : p)) },
  th
);
assert(neg.raw.returnPct! < 0 && neg.raw.benchmarkPct! < neg.raw.returnPct!, "マイナスだが物差しより上");
assert(neg.metrics.find((m) => m.key === "return")!.light === "yellow", "物差しを上回ってもマイナスは🟡");
const fastBench = computeScorecard(
  { ...base, prices: prices.map((p) => (p.symbol === "BENCH" ? { ...p, close: Number(p.close) + (p.trade_date.slice(0, 7) === "2026-12" ? 300 : 0) } : p)) },
  th
);
assert(fastBench.metrics.find((m) => m.key === "return")!.light === "yellow", "物差し以下でもプラス → 🟡");
assert(sc.raw.maxDrawdownPct != null && sc.raw.maxDrawdownPct > 0.02 && sc.raw.maxDrawdownPct < 0.05, `最大下げ幅 ${sc.raw.maxDrawdownPct}`);
assert(sc.metrics.find((m) => m.key === "drawdown")!.light === "green", "下げ幅🟢");
assert(sc.raw.closedTrades === 3 && Math.abs(sc.raw.winRate! - 2 / 3) < 1e-9, "勝率");
assert(Math.abs(sc.raw.profitLossRatio! - 25 / 10) < 1e-9, "損益比 25/10");
assert(sc.metrics.find((m) => m.key === "plratio")!.light === "green", "損益比🟢");
assert(sc.raw.noStopCount === 0, "損切りなし0");
assert(sc.raw.answerEvaluated === 3, `答え合わせ集計件数 ${sc.raw.answerEvaluated}`);
assert(sc.metrics.find((m) => m.key === "period")!.light === "red", "件数が足りず🔴");

// --- 試行の開始日: 開始日より前の売買は数えない
const early = computeScorecard({ ...base, from: "2026-11-20" }, th);
assert(early.weeks! < 8 && early.decisions === 1, `開始日以降だけ ${early.decisions}`);
assert(early.metrics.find((m) => m.key === "period")!.light === "red", "期間は開始日から数える");

// --- 勝ちが無い・負けが無い
const allLoss = computeScorecard({ ...base, positions: [base.positions[1]!] }, th);
assert(allLoss.raw.profitLossRatio === 0 && allLoss.metrics.find((m) => m.key === "plratio")!.light === "red", "全敗は損益比0で🔴");
const allWin = computeScorecard({ ...base, positions: [base.positions[0]!] }, th);
assert(allWin.metrics.find((m) => m.key === "plratio")!.value === "損失なし", "全勝は損失なし");

// --- 規律: 損切り値段なし・割ったのに持った
const bad: ScorecardInput = {
  ...base,
  positions: [
    ...base.positions,
    { symbol: "AAA", opened_at: "2026-11-03", closed_at: "2026-11-20", status: "closed", stop_price: null, realized_pnl: -5 },
  ],
};
assert(computeScorecard(bad, th).raw.noStopCount === 1, "損切りなし検出");
assert(computeScorecard(bad, th).metrics.find((m) => m.key === "discipline")!.light === "yellow", "無しのみ🟡");
const breach: ScorecardInput = {
  ...base,
  positions: [{ symbol: "AAA", opened_at: "2026-10-06", closed_at: "2026-11-30", status: "closed", stop_price: 505, realized_pnl: -1 }],
};
assert(computeScorecard(breach, th).raw.breachCount === 1, "割って持ち続けた");
assert(computeScorecard(breach, th).metrics.find((m) => m.key === "discipline")!.light === "red", "破り🔴");

// --- 振り返り: 自動の資産レビュー行は数えない
const autoOnly = computeScorecard(
  { ...base, reviews: [{ week_start: "2026-10-12", user_comment: null, payload: { iso_week: "x" } }] },
  th
);
assert(autoOnly.metrics.find((m) => m.key === "review")!.light === "gray", "自動行は数えない→空欄");
const human = computeScorecard(
  {
    ...base,
    reviews: Array.from({ length: 8 }, (_, i) => ({
      week_start: addDays("2026-10-05", i * 7),
      user_comment: "振り返りの記録",
      payload: null,
    })),
  },
  th
);
assert(human.metrics.find((m) => m.key === "review")!.light === "green", "8/8週で🟢");

// --- 物差しが無いとき
const noBench = computeScorecard({ ...base, prices: prices.filter((p) => p.symbol !== "BENCH") }, th);
assert(noBench.metrics.find((m) => m.key === "return")!.light === "gray", "物差し未取得は⚪");
assert(noBench.metrics.find((m) => m.key === "return")!.note.includes("未取得"), "未取得と出す");

// --- 元手の変更（10万円→100万円）: 差額90万円を利益や下げ幅の異常にせず、試行前も変えない
{
  const beforeRows = [
    { trade_date: "2026-08-12", equity: 100_000, payload: { capital_jpy: 100_000 } },
    { trade_date: "2026-11-20", equity: 98_771.4, payload: { capital_jpy: 100_000 } },
    { trade_date: "2026-12-11", equity: 98_771.4, payload: { capital_jpy: 100_000 } },
  ];
  const trialRows = [
    { trade_date: "2026-12-14", equity: 98_771.4, payload: { capital_jpy: 100_000 } },
    { trade_date: "2027-01-01", equity: 98_771.4, payload: { capital_jpy: 100_000 } },
    // 2027-01-04 に元手だけ +900,000（売買損益 0）
    { trade_date: "2027-01-04", equity: 998_771.4, payload: { capital_jpy: 1_000_000 } },
  ];
  const common = { positions: [], signals: [], prices: [], reviews: [] };

  // 1) 試行前（before）は input.capital が 100万円でも、行の元手 10万円基準で変わらない
  const beforeOld = computeScorecard(
    { today: "2026-12-11", capital: 100_000, daily: beforeRows, ...common },
    th
  );
  const beforeNew = computeScorecard(
    { today: "2026-12-11", capital: 1_000_000, daily: beforeRows, ...common },
    th
  );
  assert(Math.abs(beforeOld.raw.returnPct! - beforeNew.raw.returnPct!) < 1e-12, "試行前の損益率が変わらない");
  assert(Math.abs(beforeOld.raw.maxDrawdownPct! - beforeNew.raw.maxDrawdownPct!) < 1e-12, "試行前の最大下げ幅が変わらない");
  assert(Math.abs(beforeNew.raw.returnPct! - (98_771.4 / 100_000 - 1)) < 1e-9, "試行前の損益率は約−1.2%");

  // 2) 試行期間中に 10万円→100万円に増えても、差額90万円は利益にも下げ幅にも見えない
  const flatJump = computeScorecard(
    { today: "2027-01-04", from: "2026-12-12", capital: 1_000_000, daily: [...beforeRows, ...trialRows], ...common },
    th
  );
  assert(Math.abs(flatJump.raw.returnPct!) < 1e-12, `元手増だけでは損益0% (${flatJump.raw.returnPct})`);
  assert(Math.abs(flatJump.raw.maxDrawdownPct!) < 1e-12, `元手増だけでは下げ幅0% (${flatJump.raw.maxDrawdownPct})`);

  // 3) 元手増の翌日に実損益が出た時は、100万円基準の実損益だけを計算する
  const withPnl = computeScorecard(
    {
      today: "2027-01-06",
      from: "2026-12-12",
      capital: 1_000_000,
      daily: [
        ...beforeRows,
        ...trialRows,
        { trade_date: "2027-01-05", equity: 1_008_759.114, payload: { capital_jpy: 1_000_000 } }, // +1.0%
        { trade_date: "2027-01-06", equity: 988_583.93172, payload: { capital_jpy: 1_000_000 } }, // 最高値から -2.0%
      ],
      ...common,
    },
    th
  );
  assert(Math.abs(withPnl.raw.returnPct! - (1.01 * 0.98 - 1)) < 1e-6, `元手増後の実損益 (${withPnl.raw.returnPct})`);
  assert(Math.abs(withPnl.raw.maxDrawdownPct! - 0.02) < 1e-6, `元手増後の最大下げ幅 (${withPnl.raw.maxDrawdownPct})`);

  // 4) 100万円→10万円に戻しても、差額−90万円を損失と誤認しない
  const revert = computeScorecard(
    {
      today: "2027-01-05",
      from: "2026-12-12",
      capital: 100_000,
      daily: [
        ...beforeRows,
        ...trialRows,
        { trade_date: "2027-01-05", equity: 98_771.4, payload: { capital_jpy: 100_000 } },
      ],
      ...common,
    },
    th
  );
  assert(Math.abs(revert.raw.returnPct!) < 1e-12, `元手戻しだけでは損益0% (${revert.raw.returnPct})`);
  assert(Math.abs(revert.raw.maxDrawdownPct!) < 1e-12, `元手戻しだけでは下げ幅0% (${revert.raw.maxDrawdownPct})`);
}

// --- Markdown に金額・資金が出ない
const md = renderMarkdown(sc);
assert(md.includes("実際の売買へ進む合格線まで"), "md見出し");
assert(!/capital|円/.test(md), "mdに金額を出さない");

console.log("paperScorecard.selftest OK");
