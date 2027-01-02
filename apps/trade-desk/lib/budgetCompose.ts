/** 予算編成シート用。月別計画 × 年次実績の突き合わせ。 */

import { AI_CONSULT_INCOME_LABEL, isAiConsultIncome } from "./aiConsultIncome";

export type BudgetRow = {
  plan_year: number;
  month: number;
  numbers_category: string;
  category_key: string | null;
  amount_yen: number | string;
};

export type ActualYearCat = {
  fiscal_year: number;
  category: string;
  income_jpy?: number | string | null;
  expense_jpy?: number | string | null;
};

export type BudgetSection = "education" | "realestate" | "household" | "income";

export type BudgetLine = {
  category: string;
  categoryKey: string | null;
  section: BudgetSection;
  months: number[]; // 12, plan year
  planAnnual: Record<number, number>;
  actualAnnual: Record<number, number | null>;
  /** 収入側の実績（不動産家賃など）。支出費目は null */
  actualIncomeAnnual?: Record<number, number | null>;
  fromPlan: boolean;
};

export const SECTION_LABEL: Record<BudgetSection, string> = {
  education: "教育（内訳）",
  realestate: "不動産（内訳）",
  household: "家計・その他",
  income: "収入（参考）",
};

export const SECTION_ORDER: BudgetSection[] = [
  "education",
  "realestate",
  "household",
  "income",
];

function yen(n: number | string | null | undefined): number {
  const v = Number(n);
  return Number.isFinite(v) ? v : 0;
}

/** Zaim / 予算キーの比較用。αβγδε 接頭辞と空白差を落とす。 */
export function normCat(cat: string | null | undefined): string {
  return (cat || "")
    .replace(/^[αβγδε]\./, "")
    .replace(/\s+/g, "")
    .trim();
}

export function sectionFor(categoryKey: string | null, category: string): BudgetSection {
  const blob = `${categoryKey || ""} ${category || ""}`;
  const n = normCat(blob);
  if (
    isAiConsultIncome(categoryKey) ||
    isAiConsultIncome(category) ||
    /^0\./.test(n) ||
    /給与|賞与|児童手当|税還付|臨時収入|キャッシュバック|返金/.test(blob)
  ) {
    return "income";
  }
  if (
    n.startsWith("19") ||
    /不動産|家賃|賃貸|マンション経営/.test(blob)
  ) {
    return "realestate";
  }
  if (
    /10\.[0-9]|こども|学資|教育|学費/.test(blob) ||
    n.startsWith("10.")
  ) {
    return "education";
  }
  return "household";
}

/** 計画行と実績行の対応。1つの実績行は1つの計画行にだけ付ける（二重に数えない）。 */
function assignActuals(
  planLines: BudgetLine[],
  yearRows: ActualYearCat[]
): Map<BudgetLine, ActualYearCat> {
  const out = new Map<BudgetLine, ActualYearCat>();
  const used = new Set<ActualYearCat>();
  const passes: ((line: BudgetLine, a: ActualYearCat) => boolean)[] = [
    (line, a) => normCat(line.categoryKey) === normCat(a.category),
    (line, a) => normCat(line.category) === normCat(a.category),
    // 表記ゆれ。計画は支出の表なので、収入だけの実績（会社費用の戻りなど）は当てない
    (line, a) =>
      yen(a.expense_jpy) !== 0 &&
      [normCat(line.categoryKey), normCat(line.category)].some(
        (n) => n && (normCat(a.category).includes(n) || n.includes(normCat(a.category)))
      ),
  ];
  for (const same of passes) {
    for (const line of planLines) {
      if (out.has(line)) continue;
      const hit = yearRows.find((a) => !used.has(a) && same(line, a));
      if (hit) {
        out.set(line, hit);
        used.add(hit);
      }
    }
  }
  return out;
}

function actualExpense(hit: ActualYearCat | null): number | null {
  if (!hit) return null;
  const exp = yen(hit.expense_jpy);
  // 戻りが多い費目はマイナスになる。0 に丸めると合計がずれる
  if (exp !== 0) return exp;
  return yen(hit.income_jpy) > 0 ? null : 0; // 収入専用は expense 側に載せない
}

function actualIncome(hit: ActualYearCat | null): number | null {
  if (!hit) return null;
  const inc = yen(hit.income_jpy);
  return inc > 0 ? inc : null;
}

function lineKey(category: string, categoryKey: string | null): string {
  return normCat(categoryKey) || normCat(category) || category;
}

/**
 * 計画行を軸にしつつ、計画に無い実績の費目（外国債・車売却・借換など）も1行ずつ足す。
 * 実績の行は、計画行に付くか、自分の行になるかのどちらか（黙って落とさない）。
 */
export function composeBudgetLines(
  rows: BudgetRow[],
  actuals: ActualYearCat[],
  planYear: number,
  lookbackYears: number[]
): BudgetLine[] {
  const cats = new Map<string, BudgetLine>();

  const ensure = (category: string, categoryKey: string | null): BudgetLine => {
    const k = lineKey(category, categoryKey);
    let line = cats.get(k);
    if (!line) {
      line = {
        category,
        categoryKey,
        section: sectionFor(categoryKey, category),
        months: Array(12).fill(0),
        planAnnual: {},
        actualAnnual: {},
        actualIncomeAnnual: {},
        fromPlan: true,
      };
      cats.set(k, line);
    }
    return line;
  };

  for (const r of rows) {
    const cat = (r.numbers_category || r.category_key || "").trim();
    if (!cat) continue;
    const line = ensure(cat, r.category_key);
    const amt = yen(r.amount_yen);
    if (r.plan_year === planYear && r.month >= 1 && r.month <= 12) {
      line.months[r.month - 1] += amt;
    }
    line.planAnnual[r.plan_year] = (line.planAnnual[r.plan_year] ?? 0) + amt;
  }

  const years = [...new Set([...lookbackYears, planYear])];
  const planLines = [...cats.values()];
  const hits = new Map<number, Map<BudgetLine, ActualYearCat>>();
  const rest = new Map<string, ActualYearCat[]>();
  for (const y of years) {
    const yearRows = actuals.filter(
      (a) => a.fiscal_year === y && a.category?.trim() && !a.category.trim().startsWith("合計")
    );
    const assigned = assignActuals(planLines, yearRows);
    hits.set(y, assigned);
    const used = new Set(assigned.values());
    for (const a of yearRows) {
      if (used.has(a)) continue;
      // 金額の無い費目は行にしない
      if (!yen(a.income_jpy) && !yen(a.expense_jpy)) continue;
      const k = normCat(a.category);
      rest.set(k, [...(rest.get(k) ?? []), a]);
    }
  }
  for (const rows of rest.values()) {
    const cat = rows[0].category.trim();
    const line: BudgetLine = {
      category: isAiConsultIncome(cat) ? AI_CONSULT_INCOME_LABEL : cat,
      categoryKey: cat,
      section: sectionFor(cat, cat),
      months: Array(12).fill(0),
      planAnnual: {},
      actualAnnual: {},
      actualIncomeAnnual: {},
      fromPlan: false,
    };
    // 収入しか無い費目（外国債の受取・車売却・借換の入金など）は、支出の合計に混ぜない
    if (line.section === "household" && rows.every((a) => !yen(a.expense_jpy))) {
      line.section = "income";
    }
    cats.set(`actual:${normCat(cat)}`, line);
    for (const a of rows) hits.get(a.fiscal_year)!.set(line, a);
  }

  for (const line of cats.values()) {
    for (const y of years) {
      const hit = hits.get(y)!.get(line) ?? null;
      const exp = actualExpense(hit);
      const inc = actualIncome(hit);
      line.actualIncomeAnnual![y] = inc;
      // 収入・不動産の行は、支出が無ければ収入の額を見せる。家計・教育は支出だけ（合計に収入を混ぜない）
      line.actualAnnual[y] =
        line.section === "income"
          ? inc ?? exp
          : line.section === "realestate"
            ? exp ?? inc
            : exp;
    }
  }

  return [...cats.values()].sort((a, b) => {
    const sa = SECTION_ORDER.indexOf(a.section);
    const sb = SECTION_ORDER.indexOf(b.section);
    if (sa !== sb) return sa - sb;
    // 収入は、計画のある行を先に（実績だけの行と混ざらないように）
    if (a.section === "income" && a.fromPlan !== b.fromPlan) return a.fromPlan ? -1 : 1;
    return (a.categoryKey || a.category).localeCompare(
      b.categoryKey || b.category,
      "ja"
    );
  });
}

export function groupBySection(lines: BudgetLine[]): {
  section: BudgetSection;
  label: string;
  lines: BudgetLine[];
}[] {
  return SECTION_ORDER.map((section) => ({
    section,
    label: SECTION_LABEL[section],
    lines: lines.filter((l) => l.section === section),
  })).filter((g) => g.lines.length > 0);
}

/** 棒グラフ用。家計＋教育の支出合計（不動産・収入は別枠なので混ぜない）。 */
export function yearTotals(lines: BudgetLine[], years: number[]) {
  return years.map((y) => {
    let plan = 0;
    let actual = 0;
    let hasActual = false;
    for (const line of lines) {
      if (line.section === "realestate" || line.section === "income") continue;
      plan += line.planAnnual[y] ?? 0;
      const a = line.actualAnnual[y];
      if (a != null) {
        actual += a;
        hasActual = true;
      }
    }
    return {
      year: y,
      plan,
      actual: hasActual ? actual : null,
    };
  });
}

export type PlanYearSummaryRow = { label: string; amount: number; total?: boolean };

/**
 * 計画年の支出と収入の一覧。不動産か収入の計画がある年だけ返す（無い年は null）。
 * 支出の合計＝家計＋教育＋不動産。収入は支出に足さない。
 */
export function planYearSummary(
  lines: BudgetLine[],
  planYear: number
): { expense: PlanYearSummaryRow[]; income: PlanYearSummaryRow[] } | null {
  const sum = (ls: BudgetLine[]) => ls.reduce((s, l) => s + (l.planAnnual[planYear] ?? 0), 0);
  const planned = lines.filter((l) => l.planAnnual[planYear] != null);
  const realestate = planned.filter((l) => l.section === "realestate");
  const income = planned.filter((l) => l.section === "income");
  if (!realestate.length && !income.length) return null;
  const household = planned.filter((l) => l.section === "household" || l.section === "education");
  const rows = (ls: BudgetLine[]) =>
    ls.map((l) => ({ label: l.category, amount: l.planAnnual[planYear] ?? 0 }));
  return {
    expense: [
      { label: "家計＋教育", amount: sum(household) },
      ...rows(realestate),
      { label: "支出の合計", amount: sum([...household, ...realestate]), total: true },
    ],
    income: income.length
      ? [...rows(income), { label: "収入の合計", amount: sum(income), total: true }]
      : [],
  };
}

/** 2026予算確認向け: 直近4年（例: 2022–2025）。 */
export function budgetLookbackYears(planYear: number): number[] {
  return [planYear - 4, planYear - 3, planYear - 2, planYear - 1];
}
