/** サーバー側: 月次 BS の材料を Supabase から集めて計算する */

import {
  BS_START_MONTH,
  buildMonthlyBs,
  type BsGlLine,
  type BsSnapshot,
  type BsStatement,
  type BsTxn,
  type MonthlyBsModel,
} from "./mqMonthlyBs";
import { BS_CASH_ACCOUNTS, LAND_REFERENCES } from "./mqBsPrivate.generated";
import type { CashflowClassifyRuleRow, TxnOverrideRow } from "./mqCashflowClassify";
import type { ScheduleLoan } from "./mqLoanSchedule";
import { RE_PROPERTY_MASTER } from "./rePropertyMaster";

// eslint-disable-next-line @typescript-eslint/no-explicit-any
type Sb = any;

const PAGE = 1000;
const TXN_COLS =
  "id,method,category,subcategory,entity,kind,txn_date,income_jpy,expense_jpy,from_account,to_account,description,memo";

type Page<T> = { data: T[] | null; error: { message: string; code?: string } | null };

async function allPages<T>(query: (from: number, to: number) => PromiseLike<Page<T>>): Promise<T[]> {
  const out: T[] = [];
  for (let from = 0; from < 200_000; from += PAGE) {
    const { data, error } = await query(from, from + PAGE - 1);
    if (error) throw Object.assign(new Error(error.message), { code: error.code });
    out.push(...(data ?? []));
    if ((data ?? []).length < PAGE) break;
  }
  return out;
}

/** 振替の列がまだ無い DB でも動くように、無ければ列を外して読む */
async function loadTxns(sb: Sb): Promise<{ txns: BsTxn[]; hasTransferAmounts: boolean }> {
  const read = (cols: string) =>
    allPages<BsTxn>((from, to) =>
      sb
        .from("kurashift_finance_transactions")
        .select(cols)
        .gte("txn_date", `${BS_START_MONTH}-01`)
        .order("id", { ascending: true })
        .range(from, to)
    );
  try {
    const txns = await read(`${TXN_COLS},transfer_jpy,adjustment_jpy`);
    return { txns, hasTransferAmounts: txns.some((t) => Number(t.transfer_jpy) > 0) };
  } catch (e) {
    const code = (e as { code?: string }).code;
    if (code !== "42703" && code !== "PGRST204") throw e;
    return { txns: await read(TXN_COLS), hasTransferAmounts: false };
  }
}

function must<T>(res: Page<T>): T[] {
  if (res.error) throw new Error(res.error.message);
  return res.data ?? [];
}

function hasMonthlyBsAccounts(): boolean {
  return BS_CASH_ACCOUNTS.length > 0;
}

/** 事業の口座の対応が未登録なら null（家計の口座と区別が付かないので作らない） */
export async function loadMonthlyBs(sb: Sb): Promise<MonthlyBsModel | null> {
  if (!hasMonthlyBsAccounts()) return null;
  const [{ txns, hasTransferAmounts }, snapshots, loans, statements, glLines, overrides, rules] =
    await Promise.all([
      loadTxns(sb),
      allPages<BsSnapshot>((from, to) =>
        sb
          .from("liquidity_snapshots")
          .select("account_id,as_of,balance_jpy,source")
          .in("account_id", BS_CASH_ACCOUNTS.map((a) => a.id))
          .order("id", { ascending: true })
          .range(from, to)
      ),
      sb
        .from("kurashift_loan_tracker_loans")
        .select(
          "id,name,principal_jpy,balance_jpy,monthly_payment_jpy,rate_pct,start_date,category_major,tags,payload"
        )
        .then(must<ScheduleLoan>),
      sb
        .from("kurashift_re_statements")
        .select("period_end,tax_jpy,capital_jpy,officer_loan_jpy")
        .eq("entity", "corporate")
        .then(must<BsStatement>),
      allPages<BsGlLine>((from, to) =>
        sb
          .from("kurashift_re_gl_lines")
          .select("txn_date,account_name,debit_jpy,credit_jpy")
          .eq("entity", "corporate")
          .order("id", { ascending: true })
          .range(from, to)
      ),
      sb
        .from("kurashift_mq_cashflow_txn_overrides")
        .select("txn_id,business_line,cashflow_column,note")
        .then(must<TxnOverrideRow>),
      sb
        .from("kurashift_mq_cashflow_classify_rules")
        .select("*")
        .then(must<CashflowClassifyRuleRow>),
    ]);
  const dataThrough = txns.reduce(
    (m, t) => (String(t.txn_date ?? "") > m ? String(t.txn_date).slice(0, 10) : m),
    ""
  );
  if (!dataThrough) throw new Error("この期間の明細がありません");
  return buildMonthlyBs({
    endMonth: dataThrough.slice(0, 7),
    dataThrough,
    txns,
    hasTransferAmounts,
    snapshots,
    loans,
    properties: RE_PROPERTY_MASTER,
    statements,
    glLines,
    landReferences: LAND_REFERENCES,
    overrides,
    rules,
    accounts: BS_CASH_ACCOUNTS,
  });
}
