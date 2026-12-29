/**
 * householdReFiled.selftest.ts
 */
import fs from "fs";
import os from "os";
import path from "path";
import { householdFiledReFromMetrics, loadTaxYearMetricsFromCatalog } from "./householdReFiled";
import type { TaxYearMetricRow } from "./taxInsights";

function assert(cond: unknown, msg: string): asserts cond {
  if (!cond) throw new Error(msg);
}

const metrics: TaxYearMetricRow[] = [
  {
    scope: "personal",
    fiscal_year: 2024,
    filing_status: "filed",
    filed_on: null,
    note: null,
    source: "catalog",
    taxable_income_jpy: null,
    income_tax_jpy: null,
    refund_or_pay: null,
    revenue_jpy: null,
    ordinary_income_jpy: null,
    corporate_tax_jpy: null,
    tax_payable_jpy: null,
    payload: { re_revenue_jpy: 500_000, source_pdf: "2024年度/令和6年分収支内訳書（不動産所得用）.pdf" },
  },
  {
    scope: "personal",
    fiscal_year: 2026,
    filing_status: "draft",
    filed_on: null,
    note: null,
    source: null,
    taxable_income_jpy: null,
    income_tax_jpy: null,
    refund_or_pay: null,
    revenue_jpy: null,
    ordinary_income_jpy: null,
    corporate_tax_jpy: null,
    tax_payable_jpy: null,
    payload: {},
  },
];

const filed2024 = householdFiledReFromMetrics(metrics, 2024);
assert(filed2024.personalRevenueJpy === 500_000, "2024 revenue");
assert(filed2024.useFiledInTotals === true, "2024 filed");

const draft2026 = householdFiledReFromMetrics(metrics, 2026);
assert(draft2026.useFiledInTotals === false, "2026 not filed");
assert(draft2026.personalRevenueJpy === null, "2026 no revenue");

console.log("householdReFiled.selftest: ok");

// 本物のホーム・設定を読まない、ファイル選択と見本の隔離の回帰確認。
const originalHome = os.homedir;
const originalCwd = process.cwd();
const originalCatalog = process.env.KURASHIFT_TAX_CATALOG;
const originalWarn = console.warn;
const root = fs.mkdtempSync(path.join(os.tmpdir(), "tax-catalog-test-"));
try {
  os.homedir = () => root;
  process.chdir(root);
  delete process.env.KURASHIFT_TAX_CATALOG;
  const warnings: string[] = [];
  console.warn = (message: string) => { warnings.push(message); };
  const config = path.join(root, "config");
  fs.mkdirSync(config);
  const fixture = "personal:\n  - fiscal_year: 2025\n    filing_status: filed\n    payload:\n      re_revenue_jpy: 500000\n";
  const example = path.join(config, "kurashift_tax_year_metrics.example.yaml");
  fs.writeFileSync(example, fixture);
  const fallback = loadTaxYearMetricsFromCatalog();
  assert(fallback.length === 1 && fallback[0].source === "example", "fallback reads example");
  assert(warnings.length === 1, "fallback warns");
  assert(!householdFiledReFromMetrics(fallback, 2025).useFiledInTotals, "example never enters filed totals");
  const privatePath = path.join(root, "git-repos-private/project-GE-private/config/kurashift_tax_year_metrics.yaml");
  fs.mkdirSync(path.dirname(privatePath), { recursive: true });
  fs.writeFileSync(privatePath, fixture);
  assert(loadTaxYearMetricsFromCatalog()[0].source === "catalog", "private default");
  const explicit = path.join(config, "explicit.yaml");
  fs.writeFileSync(explicit, fixture.replace("2025", "2026"));
  process.env.KURASHIFT_TAX_CATALOG = "~/config/explicit.yaml";
  assert(loadTaxYearMetricsFromCatalog()[0].fiscal_year === 2026, "configured path wins and expands home");
  process.env.KURASHIFT_TAX_CATALOG = path.join(config, "missing.yaml");
  let rejected = false;
  try { loadTaxYearMetricsFromCatalog(); } catch { rejected = true; }
  assert(rejected, "missing configured path fails instead of silently using other data");
  fs.writeFileSync(explicit, "personal: [invalid");
  process.env.KURASHIFT_TAX_CATALOG = explicit;
  rejected = false;
  try { loadTaxYearMetricsFromCatalog(); } catch (error) {
    rejected = error instanceof Error && !error.message.includes("invalid");
  }
  assert(rejected, "malformed catalog error does not include content");
} finally {
  os.homedir = originalHome;
  process.chdir(originalCwd);
  console.warn = originalWarn;
  if (originalCatalog === undefined) delete process.env.KURASHIFT_TAX_CATALOG;
  else process.env.KURASHIFT_TAX_CATALOG = originalCatalog;
  fs.rmSync(root, { recursive: true, force: true });
}
console.log("tax catalog selection selftest: ok");
