/**
 * 家計B/Sの確定申告ベース家賃収入。
 * 正本: config/kurashift_tax_year_metrics.yaml → kurashift_tax_year_metrics
 * 詳細: docs/KURASHIFT_家計BS_不動産フロー.md
 */
import fs from "fs";
import path from "path";
import os from "os";
import { yen, type TaxYearMetricRow } from "@/lib/taxInsights";

export type HouseholdFiledRe = {
  personalRevenueJpy: number | null;
  personalSource: string | null;
  corporateRevenueJpy: number | null;
  corporateSource: string | null;
  useFiledInTotals: boolean;
};

export function householdFiledReFromMetrics(
  metrics: TaxYearMetricRow[] | undefined,
  year: number
): HouseholdFiledRe {
  const rows = metrics ?? [];
  const personal = rows.find(
    (m) => m.scope === "personal" && Number(m.fiscal_year) === year
  );
  const corporate = rows.find(
    (m) => m.scope === "corporate" && Number(m.fiscal_year) === year
  );
  const personalRev =
    personal && (personal.filing_status || "").toLowerCase() === "filed"
      ? yen(personal.payload?.re_revenue_jpy)
      : null;
  const corpRev =
    corporate && (corporate.filing_status || "").toLowerCase() === "filed"
      ? yen(corporate.revenue_jpy)
      : null;
  const personalSource =
    typeof personal?.payload?.source_pdf === "string"
      ? personal.payload.source_pdf
      : null;
  const corporateSource =
    typeof corporate?.payload?.source_pdf === "string"
      ? corporate.payload.source_pdf
      : corporate?.note ?? null;

  return {
    personalRevenueJpy: personalRev,
    personalSource,
    corporateRevenueJpy: corpRev,
    corporateSource,
    useFiledInTotals: personalRev != null && personalRev > 0,
  };
}

export function loadTaxYearMetricsFromCatalog(): TaxYearMetricRow[] {
  const expandHome = (p: string) => p.startsWith("~/") ? path.join(os.homedir(), p.slice(2)) : p;
  const configured = process.env.KURASHIFT_TAX_CATALOG?.trim();
  const roots = [path.resolve(process.cwd(), "../.."), process.cwd()];
  const privateCandidates = configured ? [expandHome(configured)] : [
    path.join(os.homedir(), "git-repos-private/project-GE-private/config/kurashift_tax_year_metrics.yaml"),
    ...roots.map((root) => path.join(root, "config/kurashift_tax_year_metrics.yaml")),
  ];
  if (configured && !fs.existsSync(privateCandidates[0])) {
    throw new Error("KURASHIFT_TAX_CATALOG のファイルがありません");
  }
  const privatePath = privateCandidates.find((p) => fs.existsSync(p));
  const examplePath = roots.map((root) => path.join(root, "config/kurashift_tax_year_metrics.example.yaml"))
    .find((p) => fs.existsSync(p));
  const p = privatePath ?? examplePath;
  const isExample = !privatePath || path.basename(p ?? "").endsWith(".example.yaml");
  if (isExample) console.warn("非公開の申告カタログがありません。架空の見本を読みます（確定値の集計には使いません）。");
  if (!p) return [];
  try {
    const { parse } = require("yaml") as typeof import("yaml");
    const data = parse(fs.readFileSync(p, "utf8")) as {
      personal?: Record<string, unknown>[];
      corporate?: Record<string, unknown>[];
    };
    const out: TaxYearMetricRow[] = [];
    for (const item of data.personal ?? []) {
      out.push({
        scope: "personal",
        fiscal_year: Number(item.fiscal_year),
        filing_status: isExample ? "unknown" : String(item.filing_status ?? "filed"),
        filed_on: (item.filed_on as string) ?? null,
        note: (item.note as string) ?? null,
        source: isExample ? "example" : "catalog",
        taxable_income_jpy: (item.taxable_income_jpy as number) ?? null,
        income_tax_jpy: (item.income_tax_jpy as number) ?? null,
        refund_or_pay: (item.refund_or_pay as string) ?? null,
        revenue_jpy: null,
        ordinary_income_jpy: null,
        corporate_tax_jpy: null,
        tax_payable_jpy: null,
        payload: (item.payload as TaxYearMetricRow["payload"]) ?? null,
      });
    }
    for (const item of data.corporate ?? []) {
      out.push({
        scope: "corporate",
        fiscal_year: Number(item.fiscal_year),
        filing_status: isExample ? "unknown" : String(item.filing_status ?? "filed"),
        filed_on: (item.filed_on as string) ?? null,
        note: (item.note as string) ?? null,
        source: isExample ? "example" : "catalog",
        taxable_income_jpy: null,
        income_tax_jpy: null,
        refund_or_pay: null,
        revenue_jpy: (item.revenue_jpy as number) ?? null,
        ordinary_income_jpy: (item.ordinary_income_jpy as number) ?? null,
        corporate_tax_jpy: (item.corporate_tax_jpy as number) ?? null,
        tax_payable_jpy: (item.tax_payable_jpy as number) ?? null,
        payload: (item.payload as TaxYearMetricRow["payload"]) ?? null,
      });
    }
    return out;
  } catch {
    // YAML の例外本文には実値が入るため出さない。
    throw new Error("申告カタログを読み取れません。非公開ファイルの形式を確認してください");
  }
}
