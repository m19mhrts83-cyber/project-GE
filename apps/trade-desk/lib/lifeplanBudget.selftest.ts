/** 予算編成・支出の見方の試験。費目名は実際の並び、金額はすべて作り物 */
import assert from "node:assert/strict";
import { aggregateAbgFromCategoryYear, classifyAbg, guessAbg } from "./abgClassify";
import { AI_CONSULT_INCOME_LABEL, isAiConsultIncome } from "./aiConsultIncome";
import { composeBudgetLines, planYearSummary, yearTotals, type ActualYearCat, type BudgetRow } from "./budgetCompose";
import { fetchAllPages, PAGE_SIZE } from "./fetchAllPages";
import { financeAsOf, periodLabel } from "./financeAsOf";
import { composeLifeplanBoard } from "./lifeplanBoard";
import { annualNoticeCopy, isAnnualLifeplanWindow } from "./lifeplanNotices";
import { aggregateReCfFromCategoryYear } from "./reFinanceYtd";

// 1. 1000行で切れずに全件読む
const CATS = Array.from({ length: 24 }, (_, i) => `${i + 1}X.見本${i + 1}`);
const YEARS = [2022, 2023, 2024, 2025, 2026];
const table: BudgetRow[] = YEARS.flatMap((y) =>
  CATS.flatMap((c) =>
    Array.from({ length: 12 }, (_, m) => ({
      plan_year: y, month: m + 1, numbers_category: c, category_key: c, amount_yen: 100,
    }))
  )
);
const server = (from: number, to: number) =>
  Promise.resolve({ data: table.slice(from, Math.min(to + 1, from + 1000)), error: null });

async function main() {
  assert.ok(table.length > PAGE_SIZE);
  const rows = await fetchAllPages(server);
  assert.equal(rows.length, table.length);
  const full = composeBudgetLines(rows, [], 2026, [2022, 2023, 2024, 2025]);
  assert.ok(full.every((l) => l.months.every((m) => m === 100) && l.planAnnual[2026] === 1200));
  // ホーム: 1000行を超える支出の明細も、最後の月まで足す
  const txns = Array.from({ length: 2500 }, (_, i) => ({ category: "β.1X.見本1", txn_date: i < 2000 ? "2026-01-05" : "2026-03-05", expense_jpy: 1 }));
  const allTxns = await fetchAllPages((f, t) => Promise.resolve({ data: txns.slice(f, Math.min(t + 1, f + 1000)), error: null }));
  const board = composeLifeplanBoard([{ plan_year: 2026, month: 1, numbers_category: "1X", category_key: "1X.見本1", amount_yen: 2000 }], allTxns, 2026, 3);
  assert.deepEqual([board.actualYtd, board.gapYtd, board.actualThroughLabel], [2500, 500, "1〜3月 実績（〜3/5）"]);
  // ちょうど1000行の時も止まる。途中の失敗は例外にする
  assert.equal((await fetchAllPages((f, t) => Promise.resolve({ data: table.slice(0, 1000).slice(f, t + 1), error: null }))).length, 1000);
  await assert.rejects(
    fetchAllPages((f) => Promise.resolve(f ? { data: null, error: { message: "途中で失敗" } } : { data: table.slice(0, 1000), error: null })),
    /途中で失敗/
  );
}

// 2. 区分は取込の印が先、推測は後
assert.equal(classifyAbg("6.2C 自己投資・寄付", "gamma"), "gamma");
assert.equal(classifyAbg("3C.水道/光熱", "alpha"), "alpha"); // 印が推測と違えば印
assert.equal(classifyAbg("γ.3C.水道/光熱"), "gamma");
assert.equal(classifyAbg("10.3F.学資保険", "other"), "alpha"); // 古い取込の other は印ではない
// 印が無い時の推測（scripts/tests/test_jarvis_kurashift_abg.py と同じ見本）
const GUESS: Record<string, string> = {
  "0.1給与所得": "income", "1F.住まい": "beta", "2C.食費": "beta", "6.1C.エ/交際/被服/趣味": "beta",
  "6.2C 自己投資・寄付": "gamma", "10.1C.こども服/雑貨/写真": "beta", "10.2C.こども教育": "gamma",
  "10.2F.こども学費/結婚_固定": "gamma", "10.3F.学資保険": "alpha", "11.1F.クルマ維持": "beta",
  "12.C.その他/使途不明": "beta", "13.1F.生命保険": "alpha", "13.2F.自動車保険": "beta",
  "15F.奨学金返済": "beta", "17S.帰省・旅行": "beta", "19F.賃貸経営(法人)": "delta_re",
  "19.1 家賃収入(個人)": "delta_re", "19.4 事業収入(不動産)": "delta_re", "19.5 事業収入(AIコンサル)": "income",
  "21 事業収入(AIコンサル)": "income", "19.5_保険金収入": "delta_re", "19.6_保険金収入": "delta_re",
  "20.1S.大型出費": "beta", "21F.AIリスキリング": "delta_re", "21F.AIコンサル": "delta_re",
  "A.C.会社費用": "beta", "A.会社費用(収入)": "other", "B.C.投資": "alpha", "D.保険増加分": "other",
  "E.車売却": "other", "G.ローン借換/新規": "other", "J.外国債受取": "other", 合計: "other",
};
for (const [c, want] of Object.entries(GUESS)) assert.equal(guessAbg(c), want, c);
{
  const cat = (category: string, expense_jpy: number, abg: string) => ({ fiscal_year: 2026, category, income_jpy: 0, expense_jpy, abg });
  const y = aggregateAbgFromCategoryYear(
    [cat("6.2C 自己投資・寄付", 10, "gamma"), cat("13.1F.生命保険", 20, "alpha"), cat("A.C.会社費用", 30, "beta"), cat("合計", 60, "other")],
    2026, "通年"
  );
  assert.deepEqual([y.alpha, y.beta, y.gamma, y.spendTotal], [20, 30, 10, 60]);
}

// 5. 年の切り替えは日本時間（UTC ではまだ 12/31 の 15:00 以降）
const jstNewYear = new Date("2026-12-31T15:00:00Z");
assert.deepEqual([annualNoticeCopy(jstNewYear).actualsYear, annualNoticeCopy(jstNewYear).planYear], [2026, 2027]);
assert.equal(annualNoticeCopy(new Date("2026-12-31T14:59:59Z")).planYear, 2026);
assert.equal(isAnnualLifeplanWindow(jstNewYear), true);
assert.equal(isAnnualLifeplanWindow(new Date("2027-02-28T15:00:00Z")), false);

// 6. ラベルは中身の時点で決める
const src = (file_mtime: string, metadata = {}, kind = "zaim_lifeplan_summary") => ({ fiscal_year: 2026, kind, file_mtime, metadata });
const label = (...s: ReturnType<typeof src>[]) => periodLabel(2026, financeAsOf(s, 2026));
assert.equal(label(src("2026-06-28T00:52:00Z")), "1〜6月（6/28時点）");
assert.equal(label(src("2027-01-02T01:00:00Z")), "通年");
assert.equal(label(src("2026-12-31T15:00:00Z")), "通年"); // 日本では 1/1
assert.equal(label(src("2027-01-02T01:00:00Z", { raw_file_mtime: "2026-12-31T03:00:00Z" })), "1〜12月（12/31時点）");
assert.equal(label(src("2027-03-01T00:00:00Z", { rollup: true }), src("2026-11-05T00:00:00Z", {}, "zaim_raw")), "1〜11月（11/5時点）");
assert.equal(label(src("2026-06-28T00:52:00Z", {}, "zaim_raw")), "時点不明");

// 7. 計画に無い実績も行になる。収入だけの費目は支出の合計に混ぜない。8. 合計の行は数えない
{
  const plan = (category_key: string, numbers_category: string): BudgetRow => ({ plan_year: 2026, month: 1, numbers_category, category_key, amount_yen: 5 });
  const act = (category: string, income_jpy: number, expense_jpy: number, fiscal_year = 2025): ActualYearCat => ({ fiscal_year, category, income_jpy, expense_jpy });
  const actuals = [
    act("A.C.会社費用", 0, 300), act("A.会社費用(収入)", 40, 0), act("12.C.その他/使途不明", 0, -7),
    act("21F.AIコンサル", 0, 11), act("J.外国債受取", 21, 0), act("E.車売却", 22, 0), act("G.ローン借換/新規", 23, 0),
    act("0.1給与所得", 500, 0), act("19F.賃貸経営(法人)", 0, 90), act("H.株売却", 0, 0), act("合計", 606, 394),
    act("G.ローン借換/新規", 0, 24, 2024),
  ];
  const lines = composeBudgetLines([plan("A.C.会社費用", "A. 会社費用"), plan("12.C.その他/使途不明", "12 使途不明金・その他")], actuals, 2026, [2024, 2025]);
  const get = (c: string) => lines.find((l) => l.category === c)!;
  assert.equal(get("A. 会社費用").actualAnnual[2025], 300);
  assert.deepEqual([get("A.会社費用(収入)").section, get("A.会社費用(収入)").actualAnnual[2025]], ["income", 40]);
  assert.equal(get("12 使途不明金・その他").actualAnnual[2025], -7);
  assert.deepEqual([get("21F.AIコンサル").section, get("21F.AIコンサル").actualAnnual[2025]], ["household", 11]);
  for (const c of ["J.外国債受取", "E.車売却"]) assert.equal(get(c).section, "income", c);
  // 年によって支出も収入もある費目: 収入の年は合計に入れず、収入として持つ
  assert.deepEqual([get("G.ローン借換/新規").actualAnnual[2025], get("G.ローン借換/新規").actualIncomeAnnual![2025], get("G.ローン借換/新規").actualAnnual[2024]], [null, 23, 24]);
  assert.equal(get("H.株売却"), undefined);
  assert.equal(get("合計"), undefined);
  assert.deepEqual(yearTotals(lines, [2025])[0], { year: 2025, plan: 0, actual: 300 - 7 + 11 });
}

// 9. AIコンサルの収入は家計の収入の1行。不動産にも支出の合計にも入れない。21F の支出は δ のまま。
//    番号は付け直しで変わるので、前の名前と今の名前の両方で、総収入だけでなく内訳（AI・不動産）まで確かめる
for (const [ai, insurance] of [["19.5 事業収入(AIコンサル)", "19.6_保険金収入"], ["21 事業収入(AIコンサル)", "19.5_保険金収入"]]) {
  for (const c of [ai, `δ.${ai}`, "事業収入（AIコンサル）"]) {
    assert.equal(isAiConsultIncome(c), true, c);
    assert.equal(classifyAbg(c, "delta_re"), "income", c); // 前の取込が推測で入れた値
    assert.equal(guessAbg(c.replace(/^δ\./, "")), "income", c);
  }
  for (const c of [insurance, "19.5", "21", "19.4 事業収入(不動産)", "19.1 家賃収入(個人)", "21F.AIコンサル", "21F.AIリスキリング", "", null]) assert.equal(isAiConsultIncome(c), false, String(c));
  assert.equal(classifyAbg(insurance), "delta_re");
  const row = (category: string, income_jpy: number, expense_jpy: number, abg: string) =>
    ({ fiscal_year: 2026, category, income_jpy, expense_jpy, net_jpy: income_jpy - expense_jpy, abg });
  const rows = [
    row("0.1給与所得", 500, 0, "income"), row(ai, 70, 0, "delta_re"), row("19.1 家賃収入(個人)", 40, 0, "delta_re"),
    row("19.4 事業収入(不動産)", 6, 0, "delta_re"), row(insurance, 3, 0, "delta_re"),
    row("21F.AIコンサル", 0, 9, "delta_re"), row("21F.AIリスキリング", 0, 2, "delta_re"), row("2C.食費", 0, 30, "beta"),
  ];
  const y = aggregateAbgFromCategoryYear(rows, 2026, "通年");
  assert.deepEqual([y.incomeHousehold, y.incomeAiConsult, y.deltaRe, y.spendTotal], [570, 70, 11, 30]);
  assert.equal(aggregateReCfFromCategoryYear(rows, 2026).combined.income, 49);
  const lines = composeBudgetLines([], rows, 2027, [2023, 2024, 2025, 2026]);
  const hit = lines.filter((l) => isAiConsultIncome(l.categoryKey));
  assert.deepEqual(hit.map((l) => [l.category, l.section, l.actualAnnual[2026]]), [[AI_CONSULT_INCOME_LABEL, "income", 70]]);
  assert.deepEqual(
    lines.filter((l) => l.section === "realestate").map((l) => l.category).sort(),
    ["19.1 家賃収入(個人)", "19.4 事業収入(不動産)", insurance].sort()
  );
  assert.equal(lines.find((l) => l.category === "21F.AIコンサル")!.section, "household");
  assert.equal(yearTotals(lines, [2026])[0].actual, 41);
}

// 10. 不動産と収入の計画を足しても、ホームの家計の計画と、支出の合計は膨らまない
{
  const row = (numbers_category: string, category_key: string | null, amount_yen: number): BudgetRow => ({ plan_year: 2027, month: 1, numbers_category, category_key, amount_yen });
  const household = [row("2 食費", "2C.食費", 100), row("10 学費", "10.2F.こども学費", 10)];
  const added = [
    row("19 マンションローン・管理費(個人事業分)", "19F.賃貸経営(個人事業)", 7000),
    row("19 マンションローン・管理費(法人分)", "19F.賃貸経営(法人)", 3000),
    row("収入 個人(経常)", "0.収入(個人・経常)", 20000),
    row("収入 個人(臨時)", "0.収入(個人・臨時)", 5000),
    row("収入 法人(家賃)", "0.収入(法人・家賃)", 6000),
  ];
  const txn = (category: string, expense_jpy: number) => ({ category, txn_date: "2027-01-10", expense_jpy });
  const txns = [txn("β.2C.食費", 40), txn("19F.賃貸経営(法人)", 999), txn("0.収入(個人・経常)", 888)];
  const board = composeLifeplanBoard([...household, ...added], txns, 2027, 1);
  assert.deepEqual([board.planAnnual, board.planYtd, board.actualYtd, board.gapYtd], [110, 110, 40, -70]);
  assert.deepEqual(board, composeLifeplanBoard(household, txns, 2027, 1));
  // 費目キーの無い行も、名前が不動産なら足さない
  assert.equal(composeLifeplanBoard([row("19 マンションローン・管理費", null, 9), row("その他の支出", null, 4)], [], 2027, 1).planAnnual, 4);

  const actuals: ActualYearCat[] = [
    { fiscal_year: 2026, category: "0.1給与所得", income_jpy: 300, expense_jpy: 0 },
    { fiscal_year: 2026, category: "19F.賃貸経営(法人)", income_jpy: 0, expense_jpy: 70 },
  ];
  const lines = composeBudgetLines([...household, ...added], actuals, 2027, [2023, 2024, 2025, 2026]);
  const of = (section: string) => lines.filter((l) => l.section === section).map((l) => l.category);
  assert.deepEqual(of("realestate"), ["19 マンションローン・管理費(個人事業分)", "19 マンションローン・管理費(法人分)"]);
  assert.equal(lines.find((l) => l.categoryKey === "19F.賃貸経営(法人)")!.actualAnnual[2026], 70);
  assert.deepEqual(of("income").slice(0, 3).sort(), ["収入 個人(経常)", "収入 個人(臨時)", "収入 法人(家賃)"]);
  assert.deepEqual(of("income").slice(3), ["0.1給与所得"]);
  assert.equal(yearTotals(lines, [2027])[0].plan, 110);
  const summary = planYearSummary(lines, 2027)!;
  assert.deepEqual(summary.expense.map((r) => [r.label, r.amount]), [
    ["家計＋教育", 110],
    ["19 マンションローン・管理費(個人事業分)", 7000],
    ["19 マンションローン・管理費(法人分)", 3000],
    ["支出の合計", 10110],
  ]);
  assert.equal(summary.income.at(-1)!.amount, 31000);
  // 不動産も収入も計画に無い年は、一覧を出さない
  assert.equal(planYearSummary(composeBudgetLines(household, actuals, 2027, [2026]), 2027), null);
}

main().then(() => console.log("lifeplanBudget selftest: ok"), (e) => { console.error(e); process.exit(1); });
