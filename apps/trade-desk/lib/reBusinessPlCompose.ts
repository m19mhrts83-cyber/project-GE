/**
 * 不動産事業 BS・PL 合成（現行保有 × Zaim許可リスト × loan × master）
 */

import type { FinanceTxnLite } from "./mqZaimMap";
import {
  matchBusinessAllowlist,
} from "./mqCashflowBusinessAllowlist";
import {
  classifyExpenseTxnHeuristic,
  txnTextBlob,
} from "./mqCashflowClassify";
import {
  RE_PROPERTY_MASTER,
  loansForProperty,
  type RePropertyMaster,
} from "./rePropertyMaster";
import {
  balanceEquity,
  computeRatios,
  currentAssets,
  currentLiab,
  emptyPlColumn,
  finalizePlColumn,
  fixedAssetsSum,
  fixedLiab,
  depreciationForYear,
  sumPlColumns,
  totalAssets,
  totalLiab,
} from "./reBusinessPlMath";
import {
  DEFAULT_TAX_RATE,
  sourced,
  yenToMan,
  type ReBsColumn,
  type ReBusinessPlModel,
  type RePlColumn,
  type RePlEntity,
} from "./reBusinessPlTypes";
import { loanYearFigures } from "./mqLoanSchedule";
import type { MonthlyBsColumn } from "./mqMonthlyBs";

export type RePlLoanLite = {
  id: string;
  name: string | null;
  principal_jpy?: number | string | null;
  start_date?: string | null;
  balance_jpy?: number | string | null;
  monthly_payment_jpy?: number | string | null;
  rate_pct?: number | string | null;
  category_major?: string | null;
  tags?: string[] | null;
  payload?: Record<string, unknown> | null;
};

export type RePlEntityOverride = {
  cashMan?: number | null;
  receivablesMan?: number | null;
  payablesMan?: number | null;
  depositsMan?: number | null;
  investmentsMan?: number | null;
  capitalMan?: number | null;
  retainedMan?: number | null;
};

export type RePlOverrides = {
  taxRate?: number;
  entity?: Partial<Record<"personal" | "corporate", RePlEntityOverride>>;
};

export type RePlMqBsCash = {
  personal: number | null;
  corporate: number | null;
};

const UNALLOCATED = "_unallocated";

function includesCI(hay: string, needle: string): boolean {
  return hay.toLowerCase().includes(needle.toLowerCase());
}

function resolveTxnEntity(
  txn: FinanceTxnLite
): "personal" | "corporate" | null {
  if (txn.entity === "personal" || txn.entity === "corporate") {
    return txn.entity;
  }
  const hit = matchBusinessAllowlist(txn);
  return hit?.defaultEntity ?? null;
}

function matchPropertyId(
  txn: FinanceTxnLite,
  props: RePropertyMaster[]
): string | null {
  const blob = txnTextBlob(txn);
  for (const p of props) {
    for (const h of p.matchHints) {
      if (h.length >= 2 && includesCI(blob, h)) return p.id;
    }
  }
  // 名義だけ分かれば個人物件は合算側に寄せず unallocated
  return null;
}

function expenseBucketToPl(
  bucket: string | null
): "management" | "taxPublic" | "repair" | "other" {
  if (bucket === "management") return "management";
  if (bucket === "annualTax" || bucket === "taxAccountant") return "taxPublic";
  if (bucket === "repair") return "repair";
  return "other";
}

type Acc = {
  rent: number;
  management: number;
  taxPublic: number;
  repair: number;
  other: number;
  /** 払った法人税等。F（経費）に入れない */
  taxPaid: number;
};

function emptyAcc(): Acc {
  return { rent: 0, management: 0, taxPublic: 0, repair: 0, other: 0, taxPaid: 0 };
}

/** 返済表から、その年の利息・元金・年末残高・翌年に返す元金 */
function loanNumbers(loans: RePlLoanLite[], year: number) {
  if (loans.length === 0) {
    return { interestMan: null, principalMan: null, balanceMan: null, stMan: null };
  }
  const rows = loans.map((l) => loanYearFigures(l, year));
  const sum = (k: "interest" | "principal" | "endBalance" | "dueNextYear") =>
    yenToMan(rows.reduce((s, r) => s + r[k], 0));
  return {
    interestMan: sum("interest"),
    principalMan: sum("principal"),
    balanceMan: sum("endBalance"),
    stMan: sum("dueNextYear"),
  };
}

/** 建物・付属設備それぞれの、その年の償却と年末簿価 */
function propertyBook(prop: RePropertyMaster | null, year: number, filedAnnualYen?: number | null) {
  const b = prop?.book;
  const none = { depMan: null, netMan: null };
  if (!prop || !b) return { building: none, equipment: none };
  const one = (
    bookYen: number | null | undefined,
    annual: number | null | undefined,
    years: number | null | undefined
  ) =>
    depreciationForYear({
      bookYen,
      annualYen: annual ?? (bookYen != null && years ? Math.round(bookYen / years) : null),
      base: prop.bookAsOf ?? prop.acquired,
      bookIsNet: prop.bookAsOf != null,
      year,
    });
  return {
    building: one(b.buildingJpy, filedAnnualYen ?? b.annualDepBuildingJpy, b.buildingYears),
    equipment: one(b.equipmentJpy, b.annualDepEquipmentJpy, b.equipmentYears),
  };
}

function buildPlForProperty(
  prop: RePropertyMaster | null,
  propertyId: string,
  label: string,
  entity: "personal" | "corporate" | null,
  year: number,
  acc: Acc,
  loans: RePlLoanLite[],
  taxRate: number,
  filedAnnualYen?: number | null
): RePlColumn {
  const loanNums = loanNumbers(loans, year);
  const book = propertyBook(prop, year, filedAnnualYen);
  const depB = book.building.depMan;
  const depE = book.equipment.depMan;

  const col = emptyPlColumn(propertyId, label, entity);
  col.rentIncome = sourced(
    acc.rent > 0 ? yenToMan(acc.rent) : null,
    acc.rent > 0 ? "zaim" : null
  );
  col.expenseManagement = sourced(
    acc.management > 0 ? yenToMan(acc.management) : null,
    acc.management > 0 ? "zaim" : null
  );
  col.expenseTaxPublic = sourced(
    acc.taxPublic > 0 ? yenToMan(acc.taxPublic) : null,
    acc.taxPublic > 0 ? "zaim" : null
  );
  col.expenseRepair = sourced(
    acc.repair > 0 ? yenToMan(acc.repair) : null,
    acc.repair > 0 ? "zaim" : null
  );
  col.expenseOther = sourced(
    acc.other > 0 ? yenToMan(acc.other) : null,
    acc.other > 0 ? "zaim" : null
  );
  col.depreciationBuilding = sourced(
    depB,
    depB == null
      ? null
      : prop?.book?.annualDepBuildingJpy != null
        ? "tax_return"
        : "master"
  );
  col.depreciationEquipment = sourced(
    depE,
    depE == null
      ? null
      : prop?.book?.annualDepEquipmentJpy != null
        ? "tax_return"
        : "master"
  );
  col.interest = sourced(
    loanNums.interestMan,
    loanNums.interestMan == null ? null : "loan_tracker",
    "返済表（残高×金利÷12）"
  );
  col.principalRepay = sourced(
    loanNums.principalMan,
    loanNums.principalMan == null ? null : "loan_tracker",
    "返済表（返済−利息）"
  );
  if (acc.taxPaid > 0) col.taxPaid = sourced(yenToMan(acc.taxPaid), "zaim");
  return finalizePlColumn(col, taxRate);
}

function buildBsForProperty(
  prop: RePropertyMaster | null,
  propertyId: string,
  label: string,
  entity: "personal" | "corporate" | null,
  year: number,
  loans: RePlLoanLite[],
  cashMan: number | null,
  /** その年の税（払うまでは未払金） */
  taxMan: number | null,
  ov?: RePlEntityOverride | null,
  filedAnnualYen?: number | null
): ReBsColumn {
  const loanNums = loanNumbers(loans, year);
  const book = propertyBook(prop, year, filedAnnualYen);
  const building = book.building.netMan;
  const equipment = book.equipment.netMan;
  const land = prop?.book?.landJpy != null ? yenToMan(prop.book.landJpy) : null;

  const cash =
    cashMan != null
      ? sourced(cashMan, "mq_bs")
      : sourced(ov?.cashMan ?? null, ov?.cashMan != null ? "override" : null);
  const receivables = sourced(ov?.receivablesMan ?? 0, "override");
  const ca = currentAssets(cash.man, receivables.man);
  const investments = sourced(ov?.investmentsMan ?? 0, "override");
  const fa = fixedAssetsSum(building, equipment, land, investments.man);
  const ta = totalAssets(ca.man, fa.man);

  const st = sourced(
    loanNums.stMan,
    loanNums.stMan == null ? null : "loan_tracker"
  );
  const payables = sourced((ov?.payablesMan ?? 0) + (taxMan ?? 0), "derived", "今年の税（翌年に払う）");
  const cl = currentLiab(st.man, payables.man);
  const bal = loanNums.balanceMan;
  const ltMan =
    bal != null && st.man != null
      ? Math.max(0, bal - st.man)
      : bal;
  const lt = sourced(ltMan, ltMan == null ? null : "loan_tracker");
  const deposits = sourced(ov?.depositsMan ?? 0, "override");
  const fl = fixedLiab(lt.man, deposits.man);
  const tl = totalLiab(cl.man, fl.man);

  const eq = balanceEquity({
    totalAssets: ta.man,
    totalLiab: tl.man,
    capital: ov?.capitalMan ?? null,
    retained: ov?.retainedMan ?? null,
  });

  return {
    propertyId,
    label,
    entity,
    cash,
    receivables,
    currentAssets: ca,
    building: sourced(
      building,
      building == null
        ? null
        : prop?.book?.allocation === "tax_return"
          ? "tax_return"
          : "master",
      prop?.book?.allocation === "estimated"
        ? "按分概算"
        : prop?.book?.allocation === "tax_return"
          ? "申告・決算"
          : undefined
    ),
    equipment: sourced(
      equipment,
      equipment == null
        ? null
        : prop?.book?.allocation === "tax_return"
          ? "tax_return"
          : "master"
    ),
    land: sourced(
      land,
      land == null
        ? null
        : prop?.book?.allocation === "tax_return"
          ? "tax_return"
          : "master"
    ),
    investments,
    fixedAssets: fa,
    totalAssets: ta,
    stLoan: st,
    payables,
    currentLiab: cl,
    ltLoan: lt,
    deposits,
    officerLoan: sourced(null, null),
    fixedLiab: fl,
    totalLiab: tl,
    capital: eq.capital,
    retained: eq.retained,
    equity: eq.equity,
    totalLiabEquity: eq.totalLiabEquity,
    diffMan: eq.diffMan,
    balanced: eq.balanced,
  };
}

function sumBsColumns(cols: ReBsColumn[], label = "合計"): ReBsColumn {
  const pick = (fn: (c: ReBsColumn) => number | null) => {
    const mans = cols.map(fn);
    if (mans.every((m) => m == null)) return sourced(null, null);
    return sourced(
      mans.reduce<number>((s, m) => s + (m ?? 0), 0),
      "derived"
    );
  };
  const ta = pick((c) => c.totalAssets.man);
  const tl = pick((c) => c.totalLiab.man);
  const eq = balanceEquity({
    totalAssets: ta.man,
    totalLiab: tl.man,
    capital: cols.every((c) => c.capital.man != null) ? pick((c) => c.capital.man).man : null,
    retained: cols.every((c) => c.retained.man != null) ? pick((c) => c.retained.man).man : null,
  });
  return {
    propertyId: "_total",
    label,
    entity: null,
    cash: pick((c) => c.cash.man),
    receivables: pick((c) => c.receivables.man),
    currentAssets: pick((c) => c.currentAssets.man),
    building: pick((c) => c.building.man),
    equipment: pick((c) => c.equipment.man),
    land: pick((c) => c.land.man),
    investments: pick((c) => c.investments.man),
    fixedAssets: pick((c) => c.fixedAssets.man),
    totalAssets: ta,
    stLoan: pick((c) => c.stLoan.man),
    payables: pick((c) => c.payables.man),
    currentLiab: pick((c) => c.currentLiab.man),
    ltLoan: pick((c) => c.ltLoan.man),
    deposits: pick((c) => c.deposits.man),
    officerLoan: pick((c) => c.officerLoan.man),
    fixedLiab: pick((c) => c.fixedLiab.man),
    totalLiab: tl,
    capital: eq.capital,
    retained: eq.retained,
    equity: eq.equity,
    totalLiabEquity: eq.totalLiabEquity,
    diffMan: eq.diffMan,
    balanced: eq.balanced,
  };
}

/** 合計の列は、月次 BS の締めがある年はそれを使う（資本・役員借入・差まで分かる） */
function totalFromMonthly(m: MonthlyBsColumn): ReBsColumn {
  const l = m.lines;
  const est = new Set(m.estimated);
  const one = (yenValue: number, ...keys: (typeof m.estimated)[number][]) =>
    sourced(yenToMan(yenValue), keys.some((k) => est.has(k)) ? "estimated" : "derived");
  const st = l.stLoan;
  const fixedL = l.ltLoan + l.deposits + l.officerLoan;
  const equity = m.totalEquity;
  return {
    propertyId: "_total",
    label: `合計（${m.asOf}）`,
    entity: null,
    cash: one(l.cash, "cash"),
    receivables: one(l.receivables, "receivables"),
    currentAssets: one(l.cash + l.receivables),
    building: one(l.building, "building"),
    equipment: sourced(null, null, "建物に含む"),
    land: one(l.land, "land"),
    investments: one(l.lendToCorp, "lendToCorp"),
    fixedAssets: one(l.building + l.land + l.lendToCorp),
    totalAssets: one(m.totalAssets),
    stLoan: one(st, "stLoan"),
    payables: one(l.taxPayable, "taxPayable"),
    currentLiab: one(st + l.taxPayable),
    ltLoan: one(l.ltLoan, "ltLoan"),
    deposits: one(l.deposits, "deposits"),
    officerLoan: one(l.officerLoan, "officerLoan"),
    fixedLiab: one(fixedL),
    totalLiab: one(m.totalLiabilities),
    capital: one(l.capital + l.ownerMoves, "capital", "ownerMoves"),
    retained: one(l.retained + l.currentProfit, "retained", "currentProfit"),
    equity: one(equity),
    totalLiabEquity: one(m.totalLiabilities + equity),
    diffMan: m.diff / 10_000,
    balanced: m.diff === 0,
  };
}

/** 既定オーバーライド（YAML 写し） */
export const DEFAULT_RE_PL_OVERRIDES: RePlOverrides = {
  taxRate: DEFAULT_TAX_RATE,
  entity: {
    corporate: {
      cashMan: null,
      receivablesMan: 0,
      payablesMan: 0,
      depositsMan: 0,
      investmentsMan: 0,
      capitalMan: null,
      retainedMan: null,
    },
    personal: {
      cashMan: null,
      receivablesMan: 0,
      payablesMan: 0,
      depositsMan: 0,
      investmentsMan: 0,
      capitalMan: null,
      retainedMan: null,
    },
  },
};

export function composeReBusinessPl(args: {
  year: number;
  entity: RePlEntity;
  txns: FinanceTxnLite[];
  loans: RePlLoanLite[];
  mqBsCash?: RePlMqBsCash;
  overrides?: RePlOverrides;
  /** 月次 BS の、その年の最後の列 */
  monthly?: MonthlyBsColumn | null;
  /** 元帳にある法人の償却（年・円）。台帳の耐用年数より優先 */
  corporateAnnualDepYen?: number | null;
}): ReBusinessPlModel {
  const {
    year,
    entity,
    txns,
    loans,
    mqBsCash = { personal: null, corporate: null },
    overrides = DEFAULT_RE_PL_OVERRIDES,
  } = args;
  const taxRate = overrides.taxRate ?? DEFAULT_TAX_RATE;
  const notes: string[] = [
    "ゼミExcel準拠の事業BS・PL。MQ要素法・家計BSとは別ものさしです。",
    "利息・元金は返済表、償却は買った月からの月割りです。土地・建物按分は概算を含みます。確定申告・決算の代替ではありません。",
  ];

  const props = RE_PROPERTY_MASTER.filter((p) => {
    if (Number(p.acquired.slice(0, 4)) > year) return false;
    if (entity === "combined") return true;
    return p.entity === entity;
  });

  const accByProp = new Map<string, Acc>();
  for (const p of props) accByProp.set(p.id, emptyAcc());
  accByProp.set(UNALLOCATED, emptyAcc());

  for (const t of txns) {
    const hit = matchBusinessAllowlist(t);
    if (!hit) continue;
    const te = resolveTxnEntity(t);
    if (entity !== "combined" && te && te !== entity) continue;
    // 物件フィルタ: 名義が合う物件のみ
    let pid = matchPropertyId(t, props);
    if (pid) {
      const prop = props.find((p) => p.id === pid);
      if (prop && entity !== "combined" && prop.entity !== entity) {
        pid = null;
      }
    }
    const key = pid || UNALLOCATED;
    if (!accByProp.has(key)) accByProp.set(key, emptyAcc());
    const acc = accByProp.get(key)!;
    const inc = Number(t.income_jpy) || 0;
    const exp = Number(t.expense_jpy) || 0;
    if (hit.side === "income" && inc > 0) {
      acc.rent += inc;
      continue;
    }
    if (hit.side === "expense" && exp > 0) {
      if (hit.expenseMode === "expense_flat") {
        acc.other += exp;
        continue;
      }
      const h = classifyExpenseTxnHeuristic(t);
      if (h.isLoan) continue; // 元本は loan tracker
      if (String(t.subcategory ?? "").includes("法人税")) {
        acc.taxPaid += exp; // G の下。経費に入れない
        continue;
      }
      const b = expenseBucketToPl(h.bucket);
      acc[b] += exp;
    }
  }

  const plCols: RePlColumn[] = [];
  const bsCols: ReBsColumn[] = [];

  for (const prop of props) {
    const acc = accByProp.get(prop.id) || emptyAcc();
    const propLoans = loansForProperty(prop.id, loans);
    const filedDep = prop.entity === "corporate" ? args.corporateAnnualDepYen : null;
    plCols.push(
      buildPlForProperty(
        prop,
        prop.id,
        prop.name,
        prop.entity,
        year,
        acc,
        propLoans,
        taxRate,
        filedDep
      )
    );

    // 現預金は名義単位で1回だけ載せる（先頭物件に寄せる）
    const sameEntityProps = props.filter((p) => p.entity === prop.entity);
    const isFirstOfEntity = sameEntityProps[0]?.id === prop.id;
    const cashForProp = isFirstOfEntity
      ? prop.entity === "corporate"
        ? mqBsCash.corporate
        : mqBsCash.personal
      : null;
    const entOv = overrides.entity?.[prop.entity];
    bsCols.push(
      buildBsForProperty(
        prop,
        prop.id,
        prop.name,
        prop.entity,
        year,
        propLoans,
        cashForProp,
        plCols[plCols.length - 1]!.tax.man,
        isFirstOfEntity
          ? entOv
          : { ...(entOv || {}), cashMan: null, capitalMan: null },
        filedDep
      )
    );
  }

  const unAcc = accByProp.get(UNALLOCATED) || emptyAcc();
  const hasUn =
    unAcc.rent > 0 ||
    unAcc.management > 0 ||
    unAcc.taxPublic > 0 ||
    unAcc.repair > 0 ||
    unAcc.other > 0;
  if (hasUn) {
    notes.push(
      "物件に紐づかない事業取引は「未配分」列に集約しています（口座・摘要で紐づけ強化可）。"
    );
    plCols.push(
      buildPlForProperty(
        null,
        UNALLOCATED,
        "未配分",
        entity === "combined" ? null : entity,
        year,
        unAcc,
        [],
        taxRate
      )
    );
  }

  const totalPl = sumPlColumns(plCols, "合計", taxRate);
  const totalBs = args.monthly ? totalFromMonthly(args.monthly) : sumBsColumns(bsCols);
  notes.push(
    args.monthly
      ? "BS の合計は「月次BS」の締めです。物件ごとの列は簿価と借入だけで、資本と利益剰余金は出しません（差額で埋めない）。"
      : "この年は期首の残高が無いので、純資産は「資産−負債」だけを出し、資本と利益剰余金は空のままです。"
  );
  const ratios = computeRatios(totalBs, totalPl.cashFlow.man);

  if (props.some((p) => p.book?.allocation === "estimated")) {
    notes.push("固定資産の土地・建物按分は概算です。税務上の取得価額に差し替えてください。");
  }
  if (props.some((p) => p.book?.allocation === "tax_return")) {
    notes.push(
      "固定資産は確定申告（収支内訳）または第1期BS提出用サマリーの数値です。法人Ⅰの償却明細は画像PDFのため未OCR。"
    );
  }

  return {
    year,
    entity,
    taxRate,
    columns: plCols,
    totalPl,
    bsColumns: bsCols,
    totalBs,
    ratios,
    notes,
  };
}
