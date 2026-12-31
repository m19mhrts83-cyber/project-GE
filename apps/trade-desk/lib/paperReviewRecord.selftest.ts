/**
 * Run: npx tsx lib/paperReviewRecord.selftest.ts
 * 仮の日付・仮の本文だけを使う（実データなし）。
 */
import assert from "node:assert/strict";
import { computeScorecard, type Thresholds } from "./paperScorecard";
import { reviewRowsToAdd } from "./paperReviewRecord";

const text = "# 振り返り\nSECRET-BODY-LINE";

// 土曜の振り返りは、その週の月曜の行になる
const rows = reviewRowsToAdd(
  [
    { name: "review_20261219.md", text },
    { name: "review_20261226.md", text },
    { name: "20261226.md", text }, // 成績表そのものは数えない
  ],
  [],
  "2027-01-02"
);
assert.deepEqual(
  rows.map((r) => [r.week_start, r.payload.reviewed_on, r.payload.review_kind]),
  [
    ["2026-12-14", "2026-12-19", "paper_weekly"],
    ["2026-12-21", "2026-12-26", "paper_weekly"],
  ]
);
assert.ok(!JSON.stringify(rows).includes("SECRET-BODY-LINE"), "本文は写さない");

// 2回目は足さない（表にある週）。資産の自動レビュー行は同じ週でも「ある」とみなさない
const again = reviewRowsToAdd(
  [
    { name: "review_20261219.md", text },
    { name: "review_20261226.md", text },
  ],
  [
    { week_start: "2026-12-14", payload: { review_kind: "paper_weekly" } },
    { week_start: "2026-12-21", payload: { iso_week: "2026-W52" } },
  ],
  "2027-01-02"
);
assert.deepEqual(again.map((r) => r.week_start), ["2026-12-21"]);

// 同じ週に2つ・空のファイル・先の日付・ありえない日付は数えない
const odd = reviewRowsToAdd(
  [
    { name: "review_20261222.md", text }, // 土曜（12/19）に出せず火曜に出し直し → 12/19 の週
    { name: "review_20261225.md", text }, // 同じ週の2つ目 → 足さない
    { name: "review_20261226.md", text },
    { name: "review_20261227.md", text: "  \n" },
    { name: "review_20270109.md", text },
    { name: "review_20260230.md", text },
  ],
  [],
  "2027-01-02"
);
assert.deepEqual(
  odd.map((r) => [r.week_start, r.payload.reviewed_on]),
  [
    ["2026-12-14", "2026-12-22"],
    ["2026-12-21", "2026-12-26"],
  ]
);

// 足した行で、成績表の「週の振り返り」が数えられる（12/12 開始・土曜の書き出し前に2週分の振り返り）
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
const review = (today: string, reviews: { week_start: string; user_comment: string | null; payload: Record<string, unknown> | null }[]) =>
  computeScorecard(
    { today, from: "2026-12-12", capital: 100, daily: [], positions: [], signals: [], prices: [], reviews },
    th
  ).metrics.find((m) => m.key === "review")!;

const added = rows.map((r) => ({ week_start: r.week_start, user_comment: null, payload: r.payload }));
// 土曜 1/2 の書き出し: 期限の来た週は 12/12〜と 12/19〜 の2週（12/26〜の週は、この後に振り返る）
const sat = review("2027-01-02", added);
assert.equal(sat.light, "green", "2週とも振り返り済みで🟢");
assert.ok(sat.note.includes("期限の来た2週のうち 2週"), sat.note);
// 日曜 1/3 になっても 1/2 の振り返りが無ければ、3週のうち2週で🟡
assert.equal(review("2027-01-03", added).light, "yellow", "期限の過ぎた週の欠けは数える");
// 最初の土曜（12/19）は期限の来た週がまだ無い → ⚪（不合格ではない）
const first = review("2026-12-19", []);
assert.equal(first.light, "gray");
assert.ok(first.note.includes("期限が来た週がまだ無い"), first.note);
// 記録が無いまま期限が過ぎた週がある → ⚪（記録なし）。これまでと同じ
assert.ok(review("2026-12-26", []).note.includes("記録（trade_reviews）がまだ無い"));

console.log("paperReviewRecord.selftest: ok");
