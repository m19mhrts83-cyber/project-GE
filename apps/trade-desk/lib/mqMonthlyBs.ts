/**
 * 月次の BS（マネジメントゲームの仕訳・円）。
 *
 * - 分け方は 法人／個人の賃貸／個人の AI。家計は入れない（2026-12-27 松野さん。8/16 の「家計を含む」を上書き）
 * - 固定資産は簿価（買値 − 月割りの償却）。時価の参考は欄外で、合計に足さない
 * - 返済は利息（F）と元金（借入の減少）に分ける
 * - 資本を差額で置くのは期首の1回だけ。以後は合わない額を「差」として出す
 * - 法人と個人の間だけ貸し借り。個人の中（賃貸・AI・家計）は元手の出し入れ
 */

import type { FinanceTxnLite } from "./mqZaimMap";
import type {
  CashflowClassifyRuleRow,
  TxnOverrideRow,
} from "./mqCashflowClassify";
import { buildOverrideMap, resolveCashflowColumn } from "./mqCashflowClassify";
import {
  isDelta21FAiReskilling,
  matchBusinessAllowlist,
} from "./mqCashflowBusinessAllowlist";
import { CASHFLOW_COLUMN_BRIDGE } from "./mqCashflowBridge";
import type { RePropertyMaster } from "./rePropertyMaster";
import {
  addMonths,
  buildLoanSchedule,
  daysBetween,
  type LoanScheduleInfo,
  type ScheduleLoan,
} from "./mqLoanSchedule";
import type { MqBsFields } from "./mqBs";

export type BsUnit = "corporate" | "personal_re" | "personal_ai";
type Holder = BsUnit | "household";

export const BS_UNITS: BsUnit[] = ["corporate", "personal_re", "personal_ai"];
export const BS_UNIT_LABELS: Record<BsUnit, string> = {
  corporate: "法人",
  personal_re: "個人・賃貸",
  personal_ai: "個人・AI",
};

/**
 * どの口座をどの事業の現金とみなすか。実際の対応は非公開の設定（config/mq_bs.private.json）に置く。
 * 載っていない口座は家計（＝事業の BS に入らない）
 */
export type BsCashAccount = { id: string; unit: BsUnit; label: string; match: string };

export const BS_START_MONTH = "2026-01";
/** 個人の税の見込み・法人の決算前の見込みに使う率 */
export const BS_TAX_RATE = 0.2;
/** 期の始まりの月。法人は6月、個人は1月 */
const FISCAL_START: Record<BsUnit, number> = { corporate: 6, personal_re: 1, personal_ai: 1 };
/** 月末の記録とみなせる日数のずれ */
const SNAP_TOLERANCE_DAYS = 3;

export type BsTxn = FinanceTxnLite & {
  method?: string | null;
  transfer_jpy?: number | string | null;
  adjustment_jpy?: number | string | null;
};
export type BsSnapshot = {
  account_id: string;
  as_of: string;
  balance_jpy: number | string;
  source?: string | null;
};
export type BsStatement = {
  period_end: string;
  tax_jpy?: number | string | null;
  capital_jpy?: number | string | null;
  officer_loan_jpy?: number | string | null;
};
export type BsGlLine = {
  txn_date: string | null;
  account_name: string;
  debit_jpy?: number | string | null;
  credit_jpy?: number | string | null;
};
/** 路線価の積算（非公開の設定から） */
export type LandReference = {
  propertyId: string;
  rosenkaPerM2: number;
  landM2: number;
  year: string;
};

export type MonthlyBsInput = {
  startMonth?: string;
  /** 表示する最後の月 */
  endMonth: string;
  /** 明細がそろっている最後の日 */
  dataThrough: string;
  txns: BsTxn[];
  /** 振替・残高調整の金額が DB に入っているか */
  hasTransferAmounts: boolean;
  snapshots: BsSnapshot[];
  loans: ScheduleLoan[];
  properties: RePropertyMaster[];
  statements?: BsStatement[];
  glLines?: BsGlLine[];
  landReferences?: LandReference[];
  overrides?: TxnOverrideRow[];
  rules?: CashflowClassifyRuleRow[];
  accounts: BsCashAccount[];
};

export type BsLineKey =
  | "cash"
  | "receivables"
  | "building"
  | "land"
  | "lendToCorp"
  | "stLoan"
  | "taxPayable"
  | "ltLoan"
  | "deposits"
  | "officerLoan"
  | "capital"
  | "ownerMoves"
  | "retained"
  | "currentProfit";

export const BS_ASSET_LINES: BsLineKey[] = ["cash", "receivables", "building", "land", "lendToCorp"];
export const BS_LIAB_LINES: BsLineKey[] = [
  "stLoan",
  "taxPayable",
  "ltLoan",
  "deposits",
  "officerLoan",
];
export const BS_EQUITY_LINES: BsLineKey[] = ["capital", "ownerMoves", "retained", "currentProfit"];
export const BS_LINE_LABELS: Record<BsLineKey, string> = {
  cash: "現金・預金",
  receivables: "売掛・未収",
  building: "建物・設備（簿価）",
  land: "土地（買値）",
  lendToCorp: "法人への貸し",
  stLoan: "1年内に返す借入",
  taxPayable: "未払金（税など）",
  ltLoan: "長期借入",
  deposits: "預かり敷金",
  officerLoan: "役員借入",
  capital: "元手（資本金）",
  ownerMoves: "元手の出し入れ",
  retained: "繰越利益（前期まで）",
  currentProfit: "今期の利益（G − 税）",
};

export type MonthlyPl = {
  pq: number;
  vq: number;
  /** F のうち現金で払った分（返済に含まれる手数料を含む） */
  fCash: number;
  interest: number;
  depreciation: number;
  f: number;
  g: number;
  tax: number;
  afterTax: number;
};
export type EstimateNote = {
  fields: BsLineKey[];
  why: string;
  /** 何があれば実数になるか */
  need: string;
};
export type MonthlyBsColumn = {
  month: string;
  asOf: string;
  /** 月の途中（明細が月末までそろっていない） */
  partial: boolean;
  lines: Record<BsLineKey, number>;
  totalAssets: number;
  totalLiabilities: number;
  totalEquity: number;
  /** 資産 − 負債 − 資本。0 でなければ差として出す */
  diff: number;
  pl: MonthlyPl;
  principalPaid: number;
  estimated: BsLineKey[];
  notes: EstimateNote[];
};
export type LandReferenceView = {
  known: { label: string; yen: number; year: string }[];
  missing: string[];
  /** 登録が1件も無い時は null */
  totalYen: number | null;
};
export type UnitMonthlyBs = {
  unit: BsUnit;
  label: string;
  opening: { asOf: string; lines: Record<BsLineKey, number> };
  columns: MonthlyBsColumn[];
  landReference: LandReferenceView;
};
export type MonthlyBsModel = {
  dataThrough: string;
  /** 元帳にある法人の償却（年・円）。物件が1つの時だけ */
  corporateAnnualDepYen: number | null;
  units: Record<BsUnit, UnitMonthlyBs>;
};

const LINE_KEYS = Object.keys(BS_LINE_LABELS) as BsLineKey[];
function emptyLines(): Record<BsLineKey, number> {
  return Object.fromEntries(LINE_KEYS.map((k) => [k, 0])) as Record<BsLineKey, number>;
}
function emptyPl(): MonthlyPl {
  return { pq: 0, vq: 0, fCash: 0, interest: 0, depreciation: 0, f: 0, g: 0, tax: 0, afterTax: 0 };
}
function yen(v: unknown): number {
  const n = Number(v);
  return v == null || v === "" || !Number.isFinite(n) ? 0 : Math.round(n);
}
function sumLines(l: Record<BsLineKey, number>, keys: BsLineKey[]): number {
  return keys.reduce((s, k) => s + l[k], 0);
}
export function monthEnd(month: string): string {
  return addMonths(`${month}-01`, 0, 31);
}
export function listMonths(from: string, to: string): string[] {
  const out: string[] = [];
  for (let m = from; m <= to; m = addMonths(`${m}-01`, 1).slice(0, 7)) out.push(m);
  return out;
}
/** a の月から b の月まで何か月進んだか */
function monthsDiff(a: string, b: string): number {
  return (
    (Number(b.slice(0, 4)) - Number(a.slice(0, 4))) * 12 +
    Number(b.slice(5, 7)) -
    Number(a.slice(5, 7))
  );
}

type TxnMeaning = {
  owner: Holder;
  kind: "pq" | "vq" | "f" | "tax" | "loan" | "asset" | "stBorrow" | "stRepay" | "move";
};

/** 取引を「だれの・何の」お金か1つに決める。事業と読めない物は家計（move） */
export function classifyBsTxn(
  t: BsTxn,
  holder: Holder,
  opts: {
    overrides: ReturnType<typeof buildOverrideMap>;
    rules: CashflowClassifyRuleRow[];
  }
): TxnMeaning {
  const cat = String(t.category ?? "");
  const sub = String(t.subcategory ?? "");
  const income = yen(t.income_jpy) > 0;

  if (isDelta21FAiReskilling(cat) || /AIコンサル/.test(cat)) {
    return { owner: "personal_ai", kind: income ? "pq" : "f" };
  }
  const r = resolveCashflowColumn(t, {
    businessLine: "realestate",
    overrides: opts.overrides,
    rules: opts.rules,
  });
  if (r.column) {
    const byCat = cat.includes("法人") ? "corporate" : cat.includes("個人") ? "personal" : null;
    const ent = byCat ?? matchBusinessAllowlist(t)?.defaultEntity ?? t.entity;
    const owner: BsUnit = ent === "corporate" ? "corporate" : "personal_re";
    if (sub.includes("法人税") || r.column === "tax_payment") return { owner, kind: "tax" };
    if (r.isLoan) return { owner, kind: "loan" };
    const rule = CASHFLOW_COLUMN_BRIDGE[r.column];
    if (rule.bs === "fixed_assets") return { owner, kind: "asset" };
    if (rule.mq === "pq") return { owner, kind: "pq" };
    if (rule.mq === "vq") return { owner, kind: "vq" };
    if (rule.mq === "f" || rule.mq === "f_annual") return { owner, kind: "f" };
    if (r.column === "borrow_st" || r.column === "borrow_lt") return { owner, kind: "stBorrow" };
    return { owner: "household", kind: "move" };
  }
  // 事業の口座で起きた、事業の科目が付いていない動き
  if (holder !== "household" && r.reason === "excluded" && t.entity !== "skip") {
    if (income && /ローン借換|ローン.*新規/.test(cat)) return { owner: holder, kind: "stBorrow" };
    if (!income && /カードローン/.test(sub)) return { owner: holder, kind: "stRepay" };
    if (income && /利息/.test(cat)) return { owner: holder, kind: "pq" };
    if (!income && sub === "手数料") return { owner: holder, kind: "f" };
  }
  return { owner: "household", kind: "move" };
}

type Flow = { date: string; amount: number; adjustment: boolean };

function accountOf(name: unknown, accounts: BsCashAccount[]): BsCashAccount | null {
  const s = String(name ?? "");
  return accounts.find((a) => s.includes(a.match)) ?? null;
}

/** 口座の出入り。+ が入金 */
function accountFlows(txns: BsTxn[], accounts: BsCashAccount[]): Map<string, Flow[]> {
  const map = new Map<string, Flow[]>(accounts.map((a) => [a.id, []]));
  for (const t of txns) {
    const date = String(t.txn_date ?? "").slice(0, 10);
    if (!date) continue;
    const from = accountOf(t.from_account, accounts);
    const to = accountOf(t.to_account, accounts);
    const tr = yen(t.transfer_jpy);
    const adj = yen(t.adjustment_jpy);
    if (to) {
      const a = yen(t.income_jpy) + tr;
      if (a) map.get(to.id)!.push({ date, amount: a, adjustment: false });
      if (adj) map.get(to.id)!.push({ date, amount: adj, adjustment: true });
    }
    if (from) {
      const a = yen(t.expense_jpy) + tr;
      if (a) map.get(from.id)!.push({ date, amount: -a, adjustment: false });
      if (adj && !to) map.get(from.id)!.push({ date, amount: -adj, adjustment: true });
    }
  }
  return map;
}

/**
 * Zaim の自動連携のくせを、同じ日・同じ額の残高調整と突き合わせて直す。
 * Zaim は自分の口座間の1回の振替を、出た側と入った側の明細から別々に作り、余った側を残高調整で打ち消す。
 * 1. 口座の調整と、同じ口座・同じ日・同じ額で逆向きの振替がある → 実際には動いていないので、
 *    調整と「振替のその口座の側」を対で外す（片方だけは外さない。相手の口座の側は残す）
 * 2. 対の振替が無く、別の事業の口座から事業の外へ出た振替が1件ある → 振替先は調整の口座だったとみなす
 */
export function repairTransfers(
  txns: BsTxn[],
  accounts: BsCashAccount[]
): { txns: BsTxn[]; repaired: { date: string; accountIds: string[] }[] } {
  const out = txns.map((t) => ({ ...t }));
  const repaired: { date: string; accountIds: string[] }[] = [];
  const byDate = new Map<string, BsTxn[]>();
  for (const t of out) {
    const d = String(t.txn_date ?? "").slice(0, 10);
    if (yen(t.transfer_jpy) || yen(t.adjustment_jpy)) byDate.set(d, [...(byDate.get(d) ?? []), t]);
  }
  for (const [date, rows] of byDate) {
    const transfersOf = (amount: number) => rows.filter((t) => yen(t.transfer_jpy) === amount);
    for (const adj of rows) {
      const amount = yen(adj.adjustment_jpy);
      if (amount <= 0) continue;
      const into = accountOf(adj.to_account, accounts);
      const account = into ?? accountOf(adj.from_account, accounts);
      if (!account) continue;
      // 入れる調整は出た振替と、出す調整は入った振替と対になる
      const near = into ? "from_account" : "to_account";
      const far = into ? "to_account" : "from_account";
      const pairs = transfersOf(amount).filter((t) => accountOf(t[near], accounts)?.id === account.id);
      const pair = pairs.find((t) => !accountOf(t[far], accounts)) ?? pairs[0];
      if (!pair) continue;
      pair[near] = null;
      adj.adjustment_jpy = null;
      repaired.push({ date, accountIds: [account.id] });
    }
    for (const adj of rows) {
      const into = accountOf(adj.to_account, accounts);
      const amount = yen(adj.adjustment_jpy);
      if (!into || amount <= 0) continue;
      const astray = transfersOf(amount).filter((t) => {
        const from = accountOf(t.from_account, accounts);
        return from && from.id !== into.id && !accountOf(t.to_account, accounts);
      });
      if (astray.length === 1) {
        astray[0]!.to_account = adj.to_account;
        adj.adjustment_jpy = null;
        repaired.push({ date, accountIds: [accountOf(astray[0]!.from_account, accounts)!.id, into.id] });
      }
    }
  }
  return { txns: out, repaired };
}

/** 記録がこの数以上、明細を通して同じ残高を指した時だけ、それを基準にする */
const AGREE_MIN = 3;

/**
 * 連携の更新が遅れた日の残高は、日付だけ新しくて中身が古い。
 * 「残高 − その日までの明細の合計」が一番多くそろう記録だけを残す。そろわなければ全部を返す。
 * 途中で明細が抜けると後の記録はそろわなくなり、最後にそろった記録から遠い月は推定の印が付く。
 */
export function agreeingSnapshots(snaps: BsSnapshot[], flows: Flow[]): BsSnapshot[] {
  const groups = new Map<number, BsSnapshot[]>();
  for (const s of snaps) {
    if (s.source === "estimate") continue;
    const base =
      yen(s.balance_jpy) -
      flows.filter((f) => f.date <= s.as_of).reduce((sum, f) => sum + f.amount, 0);
    groups.set(base, [...(groups.get(base) ?? []), s]);
  }
  const [first, second] = [...groups.values()].sort((a, b) => b.length - a.length);
  if (!first || first.length < AGREE_MIN || first.length === second?.length) return snaps;
  return first;
}

type CashAt = { yen: number; estimated: boolean; why: string | null };

/** 明細とそろう記録のうち一番近いものから、出入りを足し引きしてその日の残高を出す */
export function cashAt(
  date: string,
  snaps: BsSnapshot[],
  flows: Flow[],
  hasTransferAmounts: boolean,
  openedOn: string | null
): CashAt {
  if (openedOn && date < openedOn) return { yen: 0, estimated: false, why: null };
  const near = agreeingSnapshots(snaps, flows).sort(
    (a, b) =>
      Math.abs(daysBetween(a.as_of, date)) - Math.abs(daysBetween(b.as_of, date)) ||
      b.as_of.localeCompare(a.as_of) // 同じ近さなら後の記録（反映の遅れが少ない）
  )[0];
  if (!near) return { yen: 0, estimated: true, why: "残高の記録が無い" };
  const lo = near.as_of < date ? near.as_of : date;
  const hi = near.as_of < date ? date : near.as_of;
  const moved = flows.filter((f) => f.date > lo && f.date <= hi).reduce((s, f) => s + f.amount, 0);
  const bal = yen(near.balance_jpy) + (near.as_of < date ? moved : -moved);
  const gap = Math.abs(daysBetween(near.as_of, date));
  const why =
    near.source === "estimate"
      ? "残高の記録が試算"
      : gap > SNAP_TOLERANCE_DAYS
        ? hasTransferAmounts
          ? `${near.as_of} の残高から逆算`
          : `${near.as_of} の残高から逆算（口座間の振替の金額が未取込）`
        : null;
  return { yen: bal, estimated: why != null, why };
}

function unitOfLoan(loan: ScheduleLoan): BsUnit | null {
  const tags = (loan.tags ?? []).map(String);
  if (loan.payload?.borrower === "法人" || tags.includes("法人")) return "corporate";
  const major = String(loan.category_major ?? "");
  return major === "不動産" || major === "不動産付随" ? "personal_re" : null;
}

type DepPlan = {
  landYen: number;
  /** 期首（opening 日）の建物の簿価 */
  openingNet: number;
  /** k 番目の月（1 始まり）の償却 */
  monthly: (k: number) => number;
};

/** 建物の簿価と月割りの償却 */
export function depreciationPlan(
  p: RePropertyMaster,
  opening: string,
  annualOverride?: number | null
): DepPlan | null {
  const b = p.book;
  if (!b) return null;
  const cost = yen(b.buildingJpy) + yen(b.equipmentJpy);
  const annual =
    annualOverride ??
    (yen(b.annualDepBuildingJpy) + yen(b.annualDepEquipmentJpy) ||
      (b.buildingYears ? Math.round(yen(b.buildingJpy) / b.buildingYears) : 0) +
        (b.equipmentYears ? Math.round(yen(b.equipmentJpy) / b.equipmentYears) : 0));
  // bookAsOf があれば、その日の簿価。無ければ取得価額で、買った月から数える
  const base = p.bookAsOf ?? `${p.acquired.slice(0, 7)}-01`;
  const offset = p.bookAsOf ? 0 : 1;
  const passed = Math.max(0, monthsDiff(base, opening) + offset);
  const acc = (m: number) => Math.min(Math.max(0, cost - 1), Math.round((annual * Math.max(0, m)) / 12));
  return {
    landYen: yen(b.landJpy),
    openingNet: cost - acc(passed),
    monthly: (k) => {
      const m = monthsDiff(base, opening) + offset + k;
      return acc(m) - acc(m - 1);
    },
  };
}

const GL_BS_ACCOUNTS =
  /預金|現金|未収|売掛|建物|土地|設備|構築物|備品|繰延|前払|仮払|仮受|借入金|未払|預り|資本金|剰余金|敷金|保証金/;

/** 期の途中が期首に当たる時、元帳から「今期ぶん」の利益を取り出す（年度末の償却・税は除く） */
export function glProfitBetween(lines: BsGlLine[], from: string, to: string): number | null {
  const hit = lines.filter(
    (l) =>
      l.txn_date != null &&
      l.txn_date >= from &&
      l.txn_date <= to &&
      !GL_BS_ACCOUNTS.test(l.account_name) &&
      !/減価償却|法人税/.test(l.account_name)
  );
  if (hit.length === 0) return null;
  return hit.reduce((s, l) => s + yen(l.credit_jpy) - yen(l.debit_jpy), 0);
}

/** 元帳の1か月分（決算の済んだ期間は、Zaim でなくこちらを使う） */
type GlMonth = {
  pq: number;
  vq: number;
  f: number;
  interest: number;
  principal: number;
  /** 本人の立替を含む役員借入の増減 */
  officer: number;
  receivables: number;
};
const GL_REVENUE = /賃貸料|家賃|売上|雑収入|受取利息/;
const GL_VQ = /外注費|管理費/;

export function glMonths(lines: BsGlLine[]): Map<string, GlMonth> {
  const out = new Map<string, GlMonth>();
  for (const l of lines) {
    if (!l.txn_date) continue;
    const m = String(l.txn_date).slice(0, 7);
    const row =
      out.get(m) ?? { pq: 0, vq: 0, f: 0, interest: 0, principal: 0, officer: 0, receivables: 0 };
    out.set(m, row);
    const debit = yen(l.debit_jpy) - yen(l.credit_jpy);
    const a = l.account_name;
    if (a === "支払利息") row.interest += debit;
    else if (a === "長期借入金") row.principal += debit;
    else if (/未収|売掛/.test(a)) row.receivables += debit;
    // 現金と未払金は期末に役員借入へ振り替わる＝本人が立て替えた分
    else if (/^(役員借入金|現金|未払金|預り金)$/.test(a)) row.officer -= debit;
    else if (GL_BS_ACCOUNTS.test(a) || /減価償却|法人税/.test(a)) continue;
    else if (GL_REVENUE.test(a)) row.pq -= debit;
    else if (GL_VQ.test(a)) row.vq += debit;
    else row.f += debit;
  }
  return out;
}

type Tally = {
  pq: number;
  vq: number;
  f: number;
  taxPaid: number;
  loanPaid: number;
  asset: number;
  stBorrow: number;
  stRepay: number;
  owner: number;
  officer: number;
  lendCorp: number;
};
function emptyTally(): Tally {
  return {
    pq: 0, vq: 0, f: 0, taxPaid: 0, loanPaid: 0, asset: 0,
    stBorrow: 0, stRepay: 0, owner: 0, officer: 0, lendCorp: 0,
  };
}

export function buildMonthlyBs(input: MonthlyBsInput): MonthlyBsModel {
  const accounts = input.accounts;
  const { txns, repaired } = repairTransfers(input.txns, accounts);
  const start = input.startMonth ?? BS_START_MONTH;
  const opening = addMonths(`${start}-01`, -1, 31);
  const months = listMonths(start, input.endMonth);
  const overrides = buildOverrideMap(input.overrides ?? [], "realestate");
  const rules = input.rules ?? [];
  const statements = [...(input.statements ?? [])].sort((a, b) =>
    a.period_end.localeCompare(b.period_end)
  );
  const gl = input.glLines ?? [];
  const inWindow = (d: string) => d > opening && d <= input.dataThrough;

  // ---- 取引を月 × 事業に積む
  const tallies = new Map<string, Record<BsUnit, Tally>>(
    months.map((m) => [
      m,
      { corporate: emptyTally(), personal_re: emptyTally(), personal_ai: emptyTally() },
    ])
  );
  /** from の持ち主が to の持ち主のために amount を出した */
  const settle = (row: Record<BsUnit, Tally>, from: Holder, to: Holder, amount: number) => {
    if (from === to || amount === 0) return;
    const cross = (from === "corporate") !== (to === "corporate");
    if (from !== "household") {
      const t = row[from];
      if (from === "corporate") t.officer -= amount;
      else if (cross) t.lendCorp += amount;
      else t.owner -= amount;
    }
    if (to !== "household") {
      const t = row[to];
      if (to === "corporate") t.officer += amount;
      else if (cross) t.lendCorp -= amount;
      else t.owner += amount;
    }
  };

  for (const t of txns) {
    const date = String(t.txn_date ?? "").slice(0, 10);
    if (!date || !inWindow(date)) continue;
    const row = tallies.get(date.slice(0, 7));
    if (!row) continue;
    const from = accountOf(t.from_account, accounts)?.unit ?? "household";
    const to = accountOf(t.to_account, accounts)?.unit ?? "household";
    const transfer = yen(t.transfer_jpy);
    if (transfer) settle(row, from, to, transfer);
    const inc = yen(t.income_jpy);
    const exp = yen(t.expense_jpy);
    if (inc <= 0 && exp <= 0) continue;
    const holder: Holder = inc > 0 ? to : from;
    const amount = inc > 0 ? inc : exp;
    const m = classifyBsTxn(t, holder, { overrides, rules });
    if (inc > 0) settle(row, m.owner, holder, amount);
    else settle(row, holder, m.owner, amount);
    if (m.owner === "household") continue;
    const u = row[m.owner];
    if (m.kind === "pq") u.pq += amount;
    else if (m.kind === "vq") u.vq += amount;
    else if (m.kind === "f") u.f += amount;
    else if (m.kind === "tax") u.taxPaid += amount;
    else if (m.kind === "loan") u.loanPaid += amount;
    else if (m.kind === "asset") u.asset += amount;
    else if (m.kind === "stBorrow") u.stBorrow += amount;
    else if (m.kind === "stRepay") u.stRepay += amount;
  }

  const flows = accountFlows(txns, accounts);
  const horizon = addMonths(`${input.endMonth}-01`, 13, 31);

  // 申告・元帳の償却があれば、物件1つの法人はそれを使う
  const glDep = gl
    .filter((l) => l.account_name === "減価償却費" && l.txn_date)
    .sort((a, b) => String(b.txn_date).localeCompare(String(a.txn_date)))[0];
  const corporateDep =
    glDep && input.properties.filter((p) => p.entity === "corporate").length === 1
      ? yen(glDep.debit_jpy)
      : null;

  const units = {} as Record<BsUnit, UnitMonthlyBs>;
  for (const unit of BS_UNITS) {
    const fiscalStart = FISCAL_START[unit];
    const accs = accounts.filter((a) => a.unit === unit);
    const loans = input.loans
      .filter((l) => unitOfLoan(l) === unit)
      .map((loan) => ({ loan, s: buildLoanSchedule(loan, horizon) }))
      .sort((a, b) => yen(b.loan.monthly_payment_jpy) - yen(a.loan.monthly_payment_jpy));
    const props = input.properties.filter((p) =>
      unit === "corporate" ? p.entity === "corporate" : unit === "personal_re" && p.entity === "personal"
    );
    const lastStatement = unit === "corporate" ? statements[statements.length - 1] : undefined;

    // 明細が1件も無い口座は、この期間に始まった借入の入金で開いた口座とみなす
    const openedOn = new Map<string, string>();
    for (const { loan, s } of loans) {
      const d = String(loan.start_date ?? "").slice(0, 10);
      if (!d || !inWindow(d)) continue;
      const acc = accs.find(
        (a) => !openedOn.has(a.id) && !flows.get(a.id)!.some((f) => !f.adjustment)
      );
      if (!acc) continue;
      openedOn.set(acc.id, d);
      if (s.balanceIsEstimate) {
        for (const p of s.payments) {
          if (p.date <= input.dataThrough)
            flows.get(acc.id)!.push({ date: p.date, amount: -p.payment, adjustment: false });
        }
      }
    }
    const cashOn = (date: string) =>
      accs.map((a) => ({
        account: a,
        at: cashAt(
          date,
          input.snapshots.filter((s) => s.account_id === a.id),
          openedOn.has(a.id)
            ? flows.get(a.id)!.filter((f) => !f.adjustment)
            : flows.get(a.id)!,
          input.hasTransferAmounts,
          openedOn.get(a.id) ?? null
        ),
      }));

    const deps = props
      .filter((p) => monthEnd(p.acquired.slice(0, 7)) <= opening)
      .map((p) =>
        depreciationPlan(
          p,
          opening,
          unit === "corporate" ? corporateDep : null
        )
      )
      .filter((d): d is DepPlan => d != null);
    const bought = props.filter(
      (p) => p.acquired.slice(0, 7) >= start && p.acquired.slice(0, 7) <= input.endMonth && p.book
    );

    const loanBal = new Map(loans.map(({ loan, s }) => [loan.id, s.principalAt(opening)]));
    const lines = emptyLines();
    lines.cash = cashOn(opening).reduce((s, x) => s + Math.max(0, x.at.yen), 0);
    lines.building = deps.reduce((s, d) => s + d.openingNet, 0);
    lines.land = deps.reduce((s, d) => s + d.landYen, 0);
    let overdraft = cashOn(opening).reduce((s, x) => s + Math.max(0, -x.at.yen), 0);

    // 元帳のある月（法人だけ）
    const glByMonth = unit === "corporate" ? glMonths(gl) : new Map<string, GlMonth>();
    const glThrough = [...glByMonth.keys()].sort().pop() ?? "";
    const glFor = (m: string): GlMonth | null =>
      m > glThrough
        ? null
        : (glByMonth.get(m) ?? { pq: 0, vq: 0, f: 0, interest: 0, principal: 0, officer: 0, receivables: 0 });
    if (glThrough >= opening.slice(0, 7)) {
      // 元帳に期首の未収は無いので、一番少ない月を0とみなす
      let run = 0;
      let low = 0;
      let atOpening = 0;
      for (const m of [...glByMonth.keys()].sort()) {
        run += glByMonth.get(m)!.receivables;
        low = Math.min(low, run);
        if (m <= opening.slice(0, 7)) atOpening = run;
      }
      lines.receivables = atOpening - low;
    }

    const officerDelta = (through: string) =>
      months
        .filter((m) => m <= through.slice(0, 7))
        .reduce((s, m) => s + (glFor(m)?.officer ?? tallies.get(m)![unit].officer), 0);
    const officerAnchor = [...statements]
      .reverse()
      .find((s) => s.officer_loan_jpy != null && s.period_end >= opening && s.period_end <= input.dataThrough);
    if (unit === "corporate") {
      lines.officerLoan = officerAnchor
        ? yen(officerAnchor.officer_loan_jpy) - officerDelta(officerAnchor.period_end)
        : yen(statements.find((s) => s.officer_loan_jpy != null)?.officer_loan_jpy);
    }

    const loanSplit = (at: string) => {
      // 1年内に返す元金。残高は実際に払った分だけ減らしているので、残高を超えない
      const due = loans.reduce((s, { loan, s: sch }) => {
        const until = addMonths(at, 12, 31);
        const next = sch.payments
          .filter((p) => p.date > at && p.date <= until)
          .reduce((a, p) => a + p.principal, 0);
        return s + Math.min(loanBal.get(loan.id) ?? 0, next);
      }, 0);
      const total = [...loanBal.values()].reduce((s, v) => s + v, 0);
      return { st: due + overdraft, lt: total - due };
    };
    const split0 = loanSplit(opening);
    lines.stLoan = split0.st;
    lines.ltLoan = split0.lt;

    // 期首の1回だけ、差額で資本を置く
    const plug = sumLines(lines, BS_ASSET_LINES) - sumLines(lines, BS_LIAB_LINES);
    let midYearNote: EstimateNote | null = null;
    if (unit === "corporate") {
      lines.capital = yen(lastStatement?.capital_jpy);
      const oy = Number(opening.slice(0, 4));
      const om = Number(opening.slice(5, 7));
      const fsYear = om >= fiscalStart ? oy : oy - 1;
      const fs = `${fsYear}-${String(fiscalStart).padStart(2, "0")}-01`;
      const passed = monthsDiff(fs, opening) + 1;
      if (passed % 12 !== 0) {
        const p = glProfitBetween(gl, fs, opening);
        if (p != null) {
          const dep = glDep ? Math.round((yen(glDep.debit_jpy) * passed) / 12) : 0;
          lines.currentProfit = p - dep;
        } else {
          midYearNote = {
            fields: ["retained", "currentProfit"],
            why: "期首より前の今期の利益が繰越に入っている",
            need: "今期の総勘定元帳",
          };
        }
      }
      lines.retained = plug - lines.capital - lines.currentProfit;
    } else {
      lines.capital = plug;
    }

    const openingLines = { ...lines };
    let fiscalG = unit === "corporate" ? lines.currentProfit : 0;
    let fiscalTax = 0;
    let stDebt = overdraft;
    overdraft = 0;
    const columns: MonthlyBsColumn[] = [];
    let lastDiff = 0;

    months.forEach((month, i) => {
      const t = tallies.get(month)![unit];
      const end = monthEnd(month);
      const partial = end > input.dataThrough;
      const asOf = partial ? input.dataThrough : end;
      const pl = emptyPl();
      const notes: EstimateNote[] = [];

      // 期が変わったら、前の期の利益を繰越へ
      if (Number(month.slice(5, 7)) === fiscalStart) {
        lines.retained += lines.currentProfit;
        lines.currentProfit = 0;
        fiscalG = 0;
        fiscalTax = 0;
      }

      // 借入の実行
      for (const { loan } of loans) {
        const d = String(loan.start_date ?? "").slice(0, 10);
        if (d.slice(0, 7) === month && inWindow(d)) {
          loanBal.set(loan.id, yen(loan.principal_jpy));
        }
      }
      // この期間に買った物件: 物件代は資産だけに載せる。借入との差は元手（法人は役員借入）
      for (const p of bought.filter((x) => x.acquired.slice(0, 7) === month)) {
        const plan = depreciationPlan(p, opening)!;
        const cost = yen(p.book!.buildingJpy) + yen(p.book!.equipmentJpy);
        lines.building += cost;
        lines.land += plan.landYen;
        const own = p.loanIds.reduce((s, id) => s + yen(loans.find((l) => l.loan.id === id)?.loan.principal_jpy), 0);
        const rest = cost + plan.landYen - own - t.asset;
        if (unit === "corporate") lines.officerLoan += rest;
        else lines.ownerMoves += rest;
        t.asset = 0;
        deps.push({ ...plan, openingNet: cost });
        notes.push({
          fields: ["building", "land", unit === "corporate" ? "officerLoan" : "ownerMoves"],
          why: "買った月の自己資金を買値と借入の差で置いた",
          need: "売買の決済明細",
        });
      }

      // 返済を利息と元金に分ける
      const g = glFor(month);
      let paid = g ? 0 : t.loanPaid;
      if (g) {
        // 元帳は借入を1本で持つので、返済の大きい順に減らす
        let rest = g.principal;
        for (const { loan } of loans) {
          const cut = Math.min(rest, loanBal.get(loan.id) ?? 0);
          loanBal.set(loan.id, (loanBal.get(loan.id) ?? 0) - cut);
          rest -= cut;
        }
        pl.interest += g.interest;
        lines.receivables += g.receivables;
      }
      stDebt += t.stBorrow;
      const stPay = Math.min(stDebt, t.stRepay);
      stDebt -= stPay;
      let fee = t.stRepay - stPay;
      let principalPaid = stPay + (g?.principal ?? 0);
      const pay = (loan: ScheduleLoan, s: LoanScheduleInfo, room: number): number => {
        const bal = loanBal.get(loan.id) ?? 0;
        if (bal <= 0) return 0;
        const due = s.payments.find((p) => p.date.slice(0, 7) === month);
        if (!due || due.payment > room + 1) return 0;
        const pr = Math.min(bal, due.principal);
        loanBal.set(loan.id, bal - pr);
        principalPaid += pr;
        pl.interest += due.interest;
        return pr + due.interest;
      };
      for (const { loan, s } of g ? [] : loans) {
        const used = pay(loan, s, paid);
        if (used > 0) {
          paid -= used;
          continue;
        }
        const due = s.payments.find((p) => p.date.slice(0, 7) === month);
        if (!due || due.date > input.dataThrough || (loanBal.get(loan.id) ?? 0) <= 0) continue;
        if (s.balanceIsEstimate) {
          // 口座の明細が取れない借入は、予定どおり払ったとみなす
          pay(loan, s, Number.MAX_SAFE_INTEGER);
          notes.push({
            fields: ["cash", "stLoan", "ltLoan"],
            why: `${loan.name ?? "借入"}の返済は予定で計算`,
            need: "引き落とし口座の明細",
          });
        } else {
          notes.push({
            fields: ["stLoan", "ltLoan"],
            why: `${loan.name ?? "借入"}の${Number(month.slice(5))}月の返済が明細に無い`,
            need: "返済の引き落としの明細",
          });
        }
      }
      const stFromPaid = Math.min(stDebt, Math.max(0, paid));
      stDebt -= stFromPaid;
      principalPaid += stFromPaid;
      fee += Math.max(0, paid - stFromPaid);

      // 償却
      const dep = deps.reduce((s, d) => s + d.monthly(i + 1), 0);
      lines.building += t.asset - dep;

      pl.pq = g ? g.pq : t.pq;
      pl.vq = g ? g.vq : t.vq;
      pl.fCash = g ? g.f : t.f + fee;
      pl.depreciation = dep;
      pl.f = pl.fCash + pl.interest + dep;
      pl.g = pl.pq - pl.vq - pl.f;

      // 税は G の下。払うまでは未払金
      fiscalG += pl.g;
      const st = statements.find((s) => s.period_end.slice(0, 7) === month);
      const taxFixed = unit === "corporate" && st?.tax_jpy != null;
      const target = taxFixed ? yen(st!.tax_jpy) : Math.max(0, Math.floor(fiscalG * BS_TAX_RATE));
      pl.tax = target - fiscalTax;
      fiscalTax = target;
      lines.taxPayable += pl.tax;
      const over = Math.max(0, t.taxPaid - lines.taxPayable);
      pl.tax += over;
      fiscalTax += over;
      lines.taxPayable += over - t.taxPaid;
      pl.afterTax = pl.g - pl.tax;
      lines.currentProfit += pl.afterTax;

      // 持ち主との出し入れ
      if (unit === "corporate") lines.officerLoan += g ? g.officer : t.officer;
      else {
        // 法人から受け取った分は、まず貸しの戻り。貸しを超える分は、家計にある貸しの戻りを
        // この事業に入れたとみなす（同じ本人なので借りにはしない）
        const net = lines.lendToCorp + t.lendCorp;
        lines.lendToCorp = Math.max(0, net);
        lines.ownerMoves += t.owner + Math.max(0, -net);
      }

      const cash = cashOn(asOf);
      lines.cash = cash.reduce((s, x) => s + Math.max(0, x.at.yen), 0);
      const neg = cash.reduce((s, x) => s + Math.max(0, -x.at.yen), 0);
      // 残高がマイナスの口座は借りとして出す（明細で借りた分に載っていればそちらを使う）
      overdraft = Math.max(stDebt, neg);
      const split = loanSplit(asOf);
      lines.stLoan = split.st;
      lines.ltLoan = split.lt;

      // ---- 推定の印と、足りない資料
      const byWhy = new Map<string, string[]>();
      for (const x of cash) {
        if (!x.at.estimated) continue;
        const list = byWhy.get(x.at.why!) ?? [];
        list.push(x.account.label);
        byWhy.set(x.at.why!, list);
      }
      for (const [why, labels] of byWhy) {
        notes.push({ fields: ["cash"], why, need: `${labels.join("・")}の月末残高（通帳か明細）` });
      }
      for (const { loan, s } of loans) {
        if ((loanBal.get(loan.id) ?? 0) <= 0 && s.principalAt(asOf) <= 0) continue;
        if (!s.anchored && !s.balanceIsEstimate) {
          notes.push({
            fields: ["stLoan", "ltLoan"],
            why: `${loan.name ?? "借入"}の残高は借入額と金利から計算`,
            need: "返済予定表か残高証明",
          });
        }
      }
      if (unit === "corporate") {
        if (!g) {
          notes.push({
            fields: ["officerLoan", "currentProfit"],
            why: "役員借入と経費は、決算の後の Zaim の出し入れで計算（科目の付いていない立替は入らない）",
            need: "今期の総勘定元帳",
          });
          if (lines.receivables !== 0) {
            notes.push({
              fields: ["receivables"],
              why: "未収は決算の月の額のまま",
              need: "管理会社の送金明細",
            });
          }
        }
        if (glDep && end > String(glDep.txn_date)) {
          notes.push({
            fields: ["building", "currentProfit"],
            why: "償却は前の期の額を月割り",
            need: "今期の償却の明細",
          });
        }
        if (midYearNote) notes.push(midYearNote);
      } else if (unit === "personal_re") {
        notes.push({
          fields: ["capital"],
          why: "元手は期首に1回だけ差額で置いた",
          need: "2025年12月末の口座残高と借入残高",
        });
      } else if (unit === "personal_ai") {
        // 個人・AI は専用の口座も請求の記録も無い。0 と出ても「無い」ではなく「分からない」。
        // 売上は Zaim の「事業収入(AIコンサル)」の入金だけを数える。ai_advisory_ledger は突き合わせ用で、ここには足さない。
        notes.push({
          fields: ["cash"],
          why: "専用口座なし（現金は0と表示。入金は個人の口座に入る）",
          need: "AI顧問の入金を受ける口座を決めるか、個人のどの口座かの確認",
        });
        notes.push({
          fields: ["receivables"],
          why: "請求の情報が未確認（未収は0と表示。未収が無いという意味ではない）",
          need: "AI顧問の請求書（請求日・額・入金予定日）",
        });
      }
      if (props.length > 0) {
        notes.push({
          fields: ["deposits"],
          why: "預かり敷金は0のまま",
          need: "賃貸借契約か管理会社の敷金の明細",
        });
      }
      if (!taxFixed && (lines.taxPayable !== 0 || pl.tax !== 0)) {
        notes.push({
          fields: ["taxPayable", "currentProfit"],
          why: `税は利益の${BS_TAX_RATE * 100}%で見込み`,
          need: "申告書",
        });
      }

      const totalAssets = sumLines(lines, BS_ASSET_LINES);
      const totalLiabilities = sumLines(lines, BS_LIAB_LINES);
      const totalEquity = sumLines(lines, BS_EQUITY_LINES);
      const diff = totalAssets - totalLiabilities - totalEquity;
      const fixed = repaired.filter(
        (x) => x.date.startsWith(month) && x.accountIds.some((id) => accs.some((a) => a.id === id))
      );
      if (fixed.length && !g) {
        notes.push({
          fields: [unit === "corporate" ? "officerLoan" : "ownerMoves"],
          why: `振替 ${fixed.length}件は、同じ日・同じ額の残高調整と突き合わせて打ち消すか振替先を直した`,
          need: "その日の通帳の明細",
        });
      }
      if (diff !== lastDiff) {
        const adj = accs
          .filter((a) => !openedOn.has(a.id))
          .flatMap((a) => flows.get(a.id)!.filter((f) => f.adjustment && f.date.startsWith(month)));
        const total = adj.reduce((s, f) => s + f.amount, 0);
        notes.push({
          fields: [],
          why: adj.length
            ? `この月に差が動いた（残高調整 ${adj.length}件・計 ${total.toLocaleString("ja-JP")}円の中身が分からない）`
            : "この月に差が動いた",
          need: input.hasTransferAmounts
            ? "残高調整になっている入出金の相手と用途"
            : "口座間の振替の金額（Zaim の取込）",
        });
      }
      lastDiff = diff;

      const estimated = LINE_KEYS.filter((k) => notes.some((n) => n.fields.includes(k)));
      columns.push({
        month,
        asOf,
        partial,
        lines: { ...lines },
        totalAssets,
        totalLiabilities,
        totalEquity,
        diff,
        pl,
        principalPaid,
        estimated,
        notes,
      });
    });

    const refs = input.landReferences ?? [];
    const known = props.flatMap((p) => {
      const r = refs.find((x) => x.propertyId === p.id);
      return r ? [{ label: p.name, yen: Math.round(r.rosenkaPerM2 * r.landM2), year: r.year }] : [];
    });
    units[unit] = {
      unit,
      label: BS_UNIT_LABELS[unit],
      opening: { asOf: opening, lines: openingLines },
      columns,
      landReference: {
        known,
        missing: props.filter((p) => !refs.some((x) => x.propertyId === p.id)).map((p) => p.name),
        totalYen: known.length ? known.reduce((s, k) => s + k.yen, 0) : null,
      },
    };
  }

  return {
    dataThrough: input.dataThrough,
    corporateAnnualDepYen: corporateDep,
    units,
  };
}

/** 画面の「事業線 × 主体」に当たる事業 */
export function unitsFor(line: string, entity: string): BsUnit[] {
  const out: BsUnit[] = [];
  if (line !== "ai" && entity !== "personal") out.push("corporate");
  if (line !== "ai" && entity !== "corporate") out.push("personal_re");
  if (line !== "realestate" && entity !== "corporate") out.push("personal_ai");
  return out;
}

/** 合算。法人と個人の間の貸し借りは消す */
export function combineUnits(model: MonthlyBsModel, units: BsUnit[]): UnitMonthlyBs | null {
  const list = units.map((u) => model.units[u]);
  if (list.length === 0) return null;
  if (list.length === 1) return list[0]!;
  const eliminate = (l: Record<BsLineKey, number>) => {
    if (!units.includes("corporate")) return l;
    l.officerLoan -= l.lendToCorp;
    l.lendToCorp = 0;
    return l;
  };
  const add = (rows: Record<BsLineKey, number>[]) =>
    eliminate(
      Object.fromEntries(LINE_KEYS.map((k) => [k, rows.reduce((s, r) => s + r[k], 0)])) as Record<BsLineKey, number>
    );
  const columns = list[0]!.columns.map((c, i) => {
    const cols = list.map((u) => u.columns[i]!);
    const lines = add(cols.map((x) => x.lines));
    const pl = emptyPl();
    for (const k of Object.keys(pl) as (keyof MonthlyPl)[]) pl[k] = cols.reduce((s, x) => s + x.pl[k], 0);
    const notes = list.flatMap((u) =>
      u.columns[i]!.notes.map((n) => ({ ...n, why: `${u.label}: ${n.why}` }))
    );
    return {
      month: c.month,
      asOf: c.asOf,
      partial: c.partial,
      lines,
      totalAssets: sumLines(lines, BS_ASSET_LINES),
      totalLiabilities: sumLines(lines, BS_LIAB_LINES),
      totalEquity: sumLines(lines, BS_EQUITY_LINES),
      diff: cols.reduce((s, x) => s + x.diff, 0),
      pl,
      principalPaid: cols.reduce((s, x) => s + x.principalPaid, 0),
      estimated: LINE_KEYS.filter((k) => cols.some((x) => x.estimated.includes(k))),
      notes,
    };
  });
  const known = list.flatMap((u) => u.landReference.known);
  return {
    unit: list[0]!.unit,
    label: list.map((u) => u.label).join(" ＋ "),
    opening: { asOf: list[0]!.opening.asOf, lines: add(list.map((u) => u.opening.lines)) },
    columns,
    landReference: {
      known,
      missing: list.flatMap((u) => u.landReference.missing),
      totalYen: known.length ? known.reduce((s, k) => s + k.yen, 0) : null,
    },
  };
}

const man = (v: number) => v / 10_000;

/** 軽量 BS の9項目（万円・円の端数を残す）。役員借入は長期の負債に含める */
export function toMqBsFields(l: Record<BsLineKey, number>): MqBsFields {
  return {
    cash: man(l.cash),
    receivables: man(l.receivables + l.lendToCorp),
    inventory: 0,
    fixed_assets: man(l.building + l.land),
    liabilities_st: man(l.stLoan + l.taxPayable),
    liabilities_lt: man(l.ltLoan + l.deposits + l.officerLoan),
    capital: man(l.capital + l.ownerMoves),
    retained_earnings: man(l.retained),
    current_profit: man(l.currentProfit),
  };
}

/** その年・月の最後の列 */
export function columnFor(bs: UnitMonthlyBs | null, period: string): MonthlyBsColumn | null {
  const hit = (bs?.columns ?? []).filter((c) => c.month.startsWith(period.slice(0, 7)));
  return hit[hit.length - 1] ?? null;
}

/** F に入る現金以外と利息（万円・期間の合計） */
export function nonCashFor(bs: UnitMonthlyBs | null, period: string) {
  const hit = (bs?.columns ?? []).filter((c) => c.month.startsWith(period.slice(0, 7)));
  if (hit.length === 0) return null;
  const sum = (k: keyof MonthlyPl) => man(hit.reduce((s, c) => s + c.pl[k], 0));
  return { interestMan: sum("interest"), depreciationMan: sum("depreciation"), taxMan: sum("tax") };
}

/** 資金繰りの投影に渡す、その年（または月）の締め。月次 BS に無い年は null */
export function closingFor(
  model: MonthlyBsModel | null,
  line: string,
  entity: string,
  period: string
): { asOf: string; bs: MqBsFields; interestMan: number; depreciationMan: number; taxMan: number } | null {
  const bs = model ? combineUnits(model, unitsFor(line, entity)) : null;
  const col = columnFor(bs, period);
  const non = nonCashFor(bs, period);
  return col && non ? { asOf: col.asOf, bs: toMqBsFields(col.lines), ...non } : null;
}
