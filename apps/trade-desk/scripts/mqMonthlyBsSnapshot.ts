#!/usr/bin/env npx tsx
/**
 * 月次BS（法人・個人賃貸・個人AI の全月）を kurashift_mq_monthly_bs_snapshots に保存（アイテム699）
 *   cd apps/trade-desk && npx tsx scripts/mqMonthlyBsSnapshot.ts [--dry-run]
 *
 * 追記だけ。前の最新版と中身（指紋）が同じ月は入れない。表がまだ無い時は、何もせず skipped で終わる
 * （本番に表を作る SQL は大佐の了承後。作る前でも月次更新は止めない）。
 */
import { createClient } from "@supabase/supabase-js";
import { loadMonthlyBs } from "../lib/mqMonthlyBsLoad";
import {
  planInserts,
  snapshotRowsFromModel,
  type LatestSavedRow,
} from "../lib/mqMonthlyBsSave";

function env(name: string): string {
  const v = process.env[name];
  if (!v) throw new Error(`${name} required`);
  return v;
}

const TABLE = "kurashift_mq_monthly_bs_snapshots";

function tableMissing(err: { code?: string; message?: string }): boolean {
  const m = String(err.message ?? "");
  return (
    err.code === "42P01" ||
    err.code === "PGRST205" ||
    /does not exist|schema cache|Could not find the table/i.test(m)
  );
}

async function main() {
  const dryRun = process.argv.includes("--dry-run");
  const sb = createClient(env("JARVIS_SUPABASE_URL"), env("JARVIS_SUPABASE_SERVICE_ROLE_KEY"));

  const model = await loadMonthlyBs(sb);
  if (!model) {
    console.log(JSON.stringify({ ok: false, error: "monthly_bs_unavailable" }));
    process.exit(1);
  }
  const rows = snapshotRowsFromModel(model);

  const saved: LatestSavedRow[] = [];
  for (let from = 0; from < 50_000; from += 1000) {
    const { data, error } = await sb
      .from(TABLE)
      .select("unit, as_of_month, revision, lines_hash")
      .order("id", { ascending: true })
      .range(from, from + 999);
    if (error) {
      if (tableMissing(error)) {
        console.log(JSON.stringify({ ok: true, skipped: "table_missing", rows: rows.length }));
        return;
      }
      console.error(JSON.stringify({ ok: false, error: error.message }));
      process.exit(1);
    }
    saved.push(...((data ?? []) as LatestSavedRow[]));
    if ((data ?? []).length < 1000) break;
  }
  // 同じ（事業, 月）は版が最大のものが最新
  const latest = new Map<string, LatestSavedRow>();
  for (const r of saved) {
    const k = `${r.unit}|${r.as_of_month}`;
    const cur = latest.get(k);
    if (!cur || r.revision > cur.revision) latest.set(k, r);
  }
  const { inserts, unchanged } = planInserts(rows, [...latest.values()]);

  const runId = `mq-monthly-bs-${new Date().toISOString().slice(0, 19)}Z`;
  if (!dryRun && inserts.length > 0) {
    const { error } = await sb.from(TABLE).insert(
      inserts.map((r) => ({ ...r, source: "jarvis", run_id: runId }))
    );
    if (error) {
      console.error(JSON.stringify({ ok: false, error: error.message }));
      process.exit(1);
    }
  }
  console.log(
    JSON.stringify({
      ok: true,
      dry_run: dryRun,
      data_through: model.dataThrough,
      months: rows.length,
      inserted: dryRun ? 0 : inserts.length,
      would_insert: inserts.length,
      unchanged,
      run_id: runId,
    })
  );
}

main().catch((e) => {
  console.error(e);
  process.exit(1);
});
