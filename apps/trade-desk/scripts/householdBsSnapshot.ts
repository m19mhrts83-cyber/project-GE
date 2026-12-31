#!/usr/bin/env npx tsx
/**
 * 家計B/S 月次スナップ保存（Phase C）
 *   cd apps/trade-desk && npx tsx scripts/householdBsSnapshot.ts [--year 2026] [--dry-run]
 */
import { withoutPaperSnapshots } from "../lib/paperSnapshots";
import { createClient } from "@supabase/supabase-js";
import { fetchedDayJst, loadLiquidityLatest, toBsInputs } from "../lib/liquidityLatest";
import { composeHouseholdBs } from "../lib/householdBsCompose";
import type { MqFactRow } from "../lib/mqAggregate";
import {
  computeJgbFloat10,
  livingMonthlyAverage,
  livingWindow,
  loadJgbFloat10Config,
  type JgbAccountBalance,
  type JgbFloat10Result,
  type LivingTxn,
} from "../lib/jgbFloat10";

function env(name: string): string {
  const v = process.env[name];
  if (!v) throw new Error(`${name} required`);
  return v;
}

async function main() {
  const args = process.argv.slice(2);
  const dryRun = args.includes("--dry-run");
  const yearArg = args.find((a) => /^\d{4}$/.test(a));
  const yearIdx = args.indexOf("--year");
  const year =
    yearArg ??
    (yearIdx >= 0 ? args[yearIdx + 1]?.slice(0, 4) : null) ??
    String(new Date().getFullYear());

  const sb = createClient(
    env("JARVIS_SUPABASE_URL"),
    env("JARVIS_SUPABASE_SERVICE_ROLE_KEY")
  );

  const [
    { data: portfolioSnaps },
    { data: securitiesSnaps },
    liqLatest,
    { data: mqRaw },
    { data: loans },
    { data: categoryYear },
    { data: debitMeta },
    { data: propertyUnits },
    { data: taxMetrics },
  ] = await Promise.all([
    sb.from("portfolio_snapshots").select("account_id, as_of, value_jpy, source").order("as_of", { ascending: false }).limit(200),
    sb.from("securities_holdings").select("account_id, as_of, value_jpy, source").order("as_of", { ascending: false }).limit(40),
    loadLiquidityLatest(sb),
    sb.from("kurashift_mq_period_facts").select("id,business_line,entity,period_month,scenario_kind,plan_variant_id,q,pq,vq,f,f_annual,cash_in,cash_out,cash_end,depreciation_jpy").eq("scenario_kind", "actual").eq("business_line", "realestate").gte("period_month", `${year}-01-01`).lte("period_month", `${year}-12-31`).order("period_month", { ascending: false }).limit(80),
    sb.from("kurashift_loan_tracker_loans").select("id, name, balance_jpy, monthly_payment_jpy, category_major, tags, payload"),
    sb.from("kurashift_finance_category_year").select("fiscal_year, category, income_jpy, expense_jpy").eq("fiscal_year", Number(year)).neq("category", "合計").limit(200),
    sb.from("sync_meta").select("value").eq("key", "card_debit_watch_summary").maybeSingle(),
    sb.from("property_units").select("property_id, property_name, room, status, rent, note, payload"),
    sb.from("kurashift_tax_year_metrics").select("scope,fiscal_year,filing_status,filed_on,taxable_income_jpy,income_tax_jpy,refund_or_pay,revenue_jpy,ordinary_income_jpy,corporate_tax_jpy,tax_payable_jpy,payload,note,source").order("fiscal_year", { ascending: false }).limit(24),
  ]);

  let cardDebitAmountJpy: number | null = null;
  let cardDebitDue: string | null = null;
  if (debitMeta?.value) {
    try {
      const brief = JSON.parse(debitMeta.value as string) as {
        olive_infinite?: { due_date?: string; amount_jpy?: number | null };
        top_alert?: { due_date?: string; amount_jpy?: number | null };
      };
      const top = brief.top_alert || {};
      const olive = brief.olive_infinite || {};
      cardDebitDue = String(top.due_date || olive.due_date || "") || null;
      const n = top.amount_jpy ?? olive.amount_jpy;
      if (typeof n === "number" && Number.isFinite(n)) cardDebitAmountJpy = n;
    } catch {
      /* ignore */
    }
  }

  const liq = toBsInputs(liqLatest.rows, liqLatest.fromView);
  const liqLabels = liq.liquidityLabels;

  // 変動10年に回せる額。設定が読めない時は null のまま保存し、画面は「未確認」と出す（0円にしない）
  const nowJst = new Date(Date.now() + 9 * 3600_000);
  const jgbMonth = `${nowJst.getUTCFullYear()}-${String(nowJst.getUTCMonth() + 1).padStart(2, "0")}`;
  let jgbFloat10: JgbFloat10Result | null = null;
  const jgbConfig = loadJgbFloat10Config();
  if (jgbConfig) {
    const ids = jgbConfig.deposit_account_ids;
    // 口座ごとの最新1行は view（liquidity_latest）から。取れた時刻があれば「その日」を基準日にする（古い残高を新しい日付にしない）。
    // view が無い間は従来の読み方（loadLiquidityLatest が切り替える）
    const latest = new Map<string, JgbAccountBalance>();
    if (liqLatest.fromView) {
      for (const r of liqLatest.rows) {
        if (!ids.includes(r.account_id)) continue;
        latest.set(r.account_id, {
          id: r.account_id,
          label: liqLabels.get(r.account_id) ?? r.account_id,
          balanceJpy: r.balance_jpy,
          asOf: fetchedDayJst(r.source_fetched_at) ?? r.as_of,
        });
      }
    } else {
      const { data: depSnaps, error: depErr } = await sb
        .from("liquidity_snapshots")
        .select("account_id, as_of, balance_jpy")
        .in("account_id", ids)
        .order("as_of", { ascending: false })
        .limit(400);
      if (depErr) throw new Error(`liquidity_snapshots: ${depErr.message}`);
      for (const r of depSnaps ?? []) {
        const id = r.account_id as string;
        if (latest.has(id)) continue;
        latest.set(id, {
          id,
          label: liqLabels.get(id) ?? id,
          balanceJpy: r.balance_jpy == null ? null : Number(r.balance_jpy),
          asOf: (r.as_of as string) ?? null,
        });
      }
    }
    const win = livingWindow(jgbMonth, 12);
    const txns: LivingTxn[] = [];
    for (let from = 0; from < 100_000; from += 1000) {
      const { data, error } = await sb
        .from("kurashift_finance_transactions")
        .select("txn_date, category, expense_jpy, method, aggregation")
        .eq("method", "payment")
        .eq("aggregation", "常に集計に含める")
        .gt("expense_jpy", 0)
        .gte("txn_date", `${win.from}-01`)
        .lt("txn_date", `${jgbMonth}-01`)
        .order("id", { ascending: true })
        .range(from, from + 999);
      if (error) throw new Error(`kurashift_finance_transactions: ${error.message}`);
      txns.push(...((data ?? []) as LivingTxn[]));
      if ((data ?? []).length < 1000) break;
    }
    jgbFloat10 = computeJgbFloat10({
      config: jgbConfig,
      balances: ids.map(
        (id) => latest.get(id) ?? { id, label: liqLabels.get(id) ?? id, balanceJpy: null, asOf: null }
      ),
      livingMonthlyJpy: livingMonthlyAverage(txns, jgbMonth, 12),
      asOfMonth: jgbMonth,
    });
  }

  const view = composeHouseholdBs({
    year,
    grain: "year",
    portfolioSnaps: withoutPaperSnapshots(portfolioSnaps),
    securitiesSnaps: securitiesSnaps ?? [],
    liquiditySnaps: liq.liquiditySnaps,
    liquidityLabels: liqLabels,
    mqFacts: (mqRaw ?? []) as MqFactRow[],
    loanTracker: loans ?? [],
    categoryYear: categoryYear ?? [],
    propertyUnits: (propertyUnits ?? []) as import("../lib/roiAssets").PropertyUnitRow[],
    taxMetrics: (taxMetrics ?? []) as import("../lib/taxInsights").TaxYearMetricRow[],
    cardDebitAmountJpy,
    cardDebitDue,
    jgbFloat10,
  });

  const now = new Date();
  const asOfMonth = `${now.getFullYear()}-${String(now.getMonth() + 1).padStart(2, "0")}`;
  const payload = {
    ...view,
    snapshotAsOf: asOfMonth,
    snapshotSource: "jarvis",
  };

  if (dryRun) {
    console.log(
      JSON.stringify({
        ok: true,
        dry_run: true,
        as_of_month: asOfMonth,
        fiscal_year: Number(year),
        asset_jpy: view.totals.assetJpy,
        liability_jpy: view.totals.liabilityJpy,
        rows: view.rows.length,
        jgb_float10_jpy: jgbFloat10 ? jgbFloat10.amountJpy : null,
        jgb_float10_unconfirmed: jgbFloat10 ? jgbFloat10.unconfirmed.length : null,
      })
    );
    return;
  }

  const { error } = await sb.from("kurashift_household_bs_snapshots").upsert(
    {
      as_of_month: asOfMonth,
      fiscal_year: Number(year),
      payload,
      source: "jarvis",
      note: "mq monthly runner",
      updated_at: new Date().toISOString(),
    },
    { onConflict: "as_of_month,fiscal_year" }
  );

  if (error) {
    console.error(JSON.stringify({ ok: false, error: error.message }));
    process.exit(1);
  }

  console.log(
    JSON.stringify({
      ok: true,
      as_of_month: asOfMonth,
      fiscal_year: Number(year),
      asset_jpy: view.totals.assetJpy,
      liability_jpy: view.totals.liabilityJpy,
      jgb_float10_jpy: jgbFloat10 ? jgbFloat10.amountJpy : null,
    })
  );
}

main().catch((e) => {
  console.error(e);
  process.exit(1);
});
