/**
 * householdBsCompose.selftest.ts
 * Run: npx tsx lib/householdBsCompose.selftest.ts
 */
import {
  composeHouseholdBs,
  householdBsViewFromSnapshot,
  type HouseholdConfig,
} from "./householdBsCompose";
import { AI_CONSULT_INCOME_LABEL } from "./aiConsultIncome";
import { buildHouseholdBsSummary } from "./householdBsInsights";
import { computeJgbFloat10 } from "./jgbFloat10";

function assert(cond: unknown, msg: string): asserts cond {
  if (!cond) throw new Error(msg);
}

const cfg: HouseholdConfig = {
  insurance_pairs: [
    {
      gross_id: "sony_life",
      loan_id: "sony_life_policy_loan",
      label: "ソニー生命",
    },
  ],
  securities: [{ id: "sbi_index", label: "SBI", band: "sleep" }],
  static_rows: [],
  loan_match: { mini_patterns: ["MINI"], mini_label: "MINI", exclude_patterns: ["奨学金"] },
  expense_flow: { exclude_category_patterns: ["奨学金", "15F", "合計", "19", "賃貸", "マンション"] },
  income_categories: ["給与"],
};

const taxMetrics = [
  {
    scope: "personal",
    fiscal_year: 2025,
    filing_status: "filed",
    filed_on: null,
    note: null,
    source: "test",
    taxable_income_jpy: null,
    income_tax_jpy: null,
    refund_or_pay: null,
    revenue_jpy: null,
    ordinary_income_jpy: null,
    corporate_tax_jpy: null,
    tax_payable_jpy: null,
    payload: { re_revenue_jpy: 4_371_840 },
  },
] as import("./taxInsights").TaxYearMetricRow[];

const view2025 = composeHouseholdBs({
  year: "2025",
  config: cfg,
  portfolioSnaps: [],
  securitiesSnaps: [],
  liquiditySnaps: [],
  mqFacts: [],
  loanTracker: [],
  categoryYear: [
    {
      fiscal_year: 2025,
      category: "給与（本業）",
      income_jpy: 8_000_000,
      expense_jpy: 0,
    },
    {
      fiscal_year: 2025,
      category: "19.2不労所得(売却)",
      income_jpy: 100_000,
      expense_jpy: 0,
    },
  ],
  propertyUnits: [
    {
      property_id: "grandole-ii",
      property_name: "G2",
      room: "201",
      status: "occupied",
      rent: 40_000,
      note: null,
      payload: { management_fee: 2_000, total_rent: 42_000 },
    },
  ],
  taxMetrics,
});

assert(
  view2025.rows.find((r) => r.id === "re_rent_filed_personal")?.amountJpy === 4_371_840,
  "filed revenue 2025"
);
assert(
  view2025.rows.find((r) => r.id === "re_rent_gross")?.countsTowardTotal === false,
  "occupancy not in total when filed"
);
assert(view2025.totals.expenseJpy === 0, "no mgmt expense when filed");

const view2026 = composeHouseholdBs({
  year: "2026",
  config: cfg,
  portfolioSnaps: [],
  securitiesSnaps: [],
  liquiditySnaps: [],
  mqFacts: [],
  loanTracker: [],
  categoryYear: [],
  propertyUnits: [
    {
      property_id: "grandole-ii",
      property_name: "G2",
      room: "201",
      status: "occupied",
      rent: 40_000,
      note: null,
      payload: { management_fee: 2_000, total_rent: 42_000 },
    },
  ],
  taxMetrics,
});

assert(
  view2026.rows.some((r) => r.id === "re_rent_gross" && r.countsTowardTotal),
  "2026 uses occupancy"
);


// ---- 変動10年に回せる額: 渡さなければ行なし／null は未確認の行／結果は合計に入れない
{
  const base = {
    year: "2026",
    config: cfg,
    portfolioSnaps: [],
    securitiesSnaps: [],
    liquiditySnaps: [],
    mqFacts: [],
    loanTracker: [],
  };
  const none = composeHouseholdBs(base);
  assert(!none.rows.some((r) => r.id === "jgb_float10_capacity"), "no jgb row when not computed");
  assert(none.jgbFloat10 === undefined, "no jgb block when not computed");

  const unreadable = composeHouseholdBs({ ...base, jgbFloat10: null });
  const urow = unreadable.rows.find((r) => r.id === "jgb_float10_capacity");
  assert(urow && urow.amountJpy === null, "unreadable config is 未確認, not 0");
  assert(unreadable.jgbFloat10 === null, "null kept in view");
  const back = householdBsViewFromSnapshot(JSON.parse(JSON.stringify(unreadable)));
  assert(back && back.jgbFloat10 === null, "null survives snapshot round trip");

  const res = computeJgbFloat10({
    config: {
      deposit_account_ids: ["x"],
      planned_outflows_status: "unconfirmed",
      planned_outflows: [],
    },
    balances: [{ id: "x", label: "見本", balanceJpy: 100_000, asOf: new Date().toISOString().slice(0, 10) }],
    livingMonthlyJpy: 100_000,
    asOfMonth: "2026-12",
  });
  const withRow = composeHouseholdBs({ ...base, jgbFloat10: res });
  const row = withRow.rows.find((r) => r.id === "jgb_float10_capacity");
  assert(row && row.amountJpy === 0 && !row.countsTowardTotal, "negative formula shows 0, not in totals");
  assert(withRow.totals.assetJpy === none.totals.assetJpy, "jgb row does not change totals");
  const round = householdBsViewFromSnapshot(JSON.parse(JSON.stringify(withRow)));
  assert(round && round.jgbFloat10 && round.jgbFloat10.amountJpy === 0, "result survives snapshot round trip");
}

// ---- AIコンサルの収入: 収入の1行。合計に1回だけ入り、ポケットの収入には入れない。保険金は不動産の側（番号の付け直しの前と後の名前）
for (const [ai, insurance] of [["19.5 事業収入(AIコンサル)", "19.6_保険金収入"], ["21 事業収入(AIコンサル)", "19.5_保険金収入"]]) {
  const cat = (category: string, income_jpy: number, expense_jpy = 0, fiscal_year = 2026) => ({ fiscal_year, category, income_jpy, expense_jpy });
  const compose = (categoryYear: ReturnType<typeof cat>[]) =>
    composeHouseholdBs({
      year: "2026", config: cfg, portfolioSnaps: [], securitiesSnaps: [], liquiditySnaps: [], mqFacts: [], loanTracker: [], taxMetrics: [], categoryYear,
    });
  const others = [cat("0.1給与所得", 500), cat("19.4 事業収入(不動産)", 6), cat(insurance, 3), cat("21F.AIコンサル", 0, 9)];
  const before = compose([...others, cat(ai, 80, 0, 2025)]);
  assert(!before.rows.some((r) => r.id === "ai_consult_income"), "other year makes no row");
  const after = compose([...others, cat(ai, 70)]);
  const hit = after.rows.filter((r) => r.quadrant === "income" && r.amountJpy === 70);
  assert(hit.length === 1 && hit[0].label === AI_CONSULT_INCOME_LABEL && hit[0].countsTowardTotal, "one income row");
  const re = after.rows.filter((r) => r.id.startsWith("zaim_re_other_")).map((r) => r.amountJpy);
  assert(JSON.stringify(re) === "[6,3]", `real estate side: ${JSON.stringify(re)}`);
  assert(after.totals.incomeJpy === before.totals.incomeJpy + 70, "counted once");
  assert(after.totals.expenseJpy === before.totals.expenseJpy, "21F expense unchanged");
  assert(buildHouseholdBsSummary(after).pocketIncomeJpy === buildHouseholdBsSummary(before).pocketIncomeJpy, "not pocket income");
}

// 618（2027-01-02）: 手入力の値の基準日と、貸付の引きすぎ防止。額はすべて架空
{
  const pair = cfg.insurance_pairs[0];
  const compose = (gross: { as_of: string; source: string; note?: string }) =>
    composeHouseholdBs({
      year: "2026",
      config: cfg,
      portfolioSnaps: [
        { account_id: pair.gross_id, value_jpy: 1000, ...gross },
        { account_id: pair.loan_id, as_of: "2026-12-01", value_jpy: 300, source: "manual_value" },
      ],
      securitiesSnaps: [],
      liquiditySnaps: [],
      mqFacts: [],
      loanTracker: [],
      taxMetrics: [],
      categoryYear: [],
    }).rows.find((r) => r.id === `ins_net_${pair.gross_id}`)!;
  const before = compose({ as_of: "2026-04-21", source: "manual_value", note: "kind=surrender;loan=before;via=manual" });
  assert(before.amountJpy === 700, "loan deducted once");
  assert(before.asOf === "2026-04-21", "manual basis date kept");
  const after = compose({ as_of: "2026-04-21", source: "manual_value", note: "kind=surrender;loan=after;via=manual" });
  assert(after.amountJpy === 1000, "already net: no second deduction"); // 控除後の額から貸付をもう一度引かない
  const legacy = compose({ as_of: "2026-12-28", source: "weekly_manual" });
  assert(legacy.asOf === null, "legacy weekly date is not a basis date"); // 旧い手入力の行の日付は基準日ではない
  assert(legacy.hint?.includes("基準日不明"), "legacy hint");
}

console.log("householdBsCompose.selftest: ok");
