/**
 * 紙の売買の成績表を Markdown / JSON で書き出す（土曜の振り返りで読む）。売買の表は読み取りだけ。
 *
 *   cd ~/git-repos && set -a && source .env.jarvis_private && set +a
 *   cd apps/trade-desk && npx --yes tsx scripts/paperScorecard.ts [--from YYYY-MM-DD] [--out DIR] [--stdout] [--no-kpi]
 *
 * 出力: ~/.jarvis_reports/paper_scorecard/YYYYMMDD.md と .json（資金・金額は載せない）
 * 書き出しのあと、🟢の数だけを KPI の設定行（measurements.green_signals）へ書く。
 * --stdout・--from（期間を変えた試し）・--no-kpi の時は書かない。書けなくても成績表は残り、KPI は8日で🔴になる。
 * 必要な環境変数: JARVIS_SUPABASE_URL / JARVIS_SUPABASE_SERVICE_ROLE_KEY（値は出力しない）
 */
import { mkdirSync, writeFileSync } from "node:fs";
import { homedir } from "node:os";
import { join } from "node:path";
import { createClient } from "@supabase/supabase-js";
import { loadScorecard, jstToday, type SbLike } from "../lib/paperScorecardLoad";
import { renderMarkdown } from "../lib/paperScorecard";
import { KPI_SOURCE, recordGreenSignals, type SettingsStore } from "../lib/paperScorecardKpi";

function arg(name: string): string | null {
  const i = process.argv.indexOf(name);
  return i >= 0 ? (process.argv[i + 1] ?? null) : null;
}

async function main() {
  const url = (process.env.JARVIS_SUPABASE_URL ?? "").trim();
  const key = (process.env.JARVIS_SUPABASE_SERVICE_ROLE_KEY ?? "").trim();
  if (!url || !key) {
    console.error("JARVIS_SUPABASE_URL / JARVIS_SUPABASE_SERVICE_ROLE_KEY が未設定です。");
    process.exit(2);
  }
  const sb = createClient(url, key, { auth: { persistSession: false } });
  const settings = () => sb.schema("earnings").from("source_policies");
  const store: SettingsStore = {
    read: async () => {
      const { data, error } = await settings().select("metadata").eq("source", KPI_SOURCE).maybeSingle();
      if (error) throw new Error(`KPI の設定行を読めない（${error.code}）`);
      return (data?.metadata as string | undefined) ?? null;
    },
    replace: async (before, after) => {
      const { data, error } = await settings()
        .update({ metadata: after })
        .eq("source", KPI_SOURCE)
        .eq("metadata", before)
        .select("source");
      if (error) throw new Error(`KPI の設定行へ書けない（${error.code}）`);
      return (data?.length ?? 0) > 0;
    },
  };
  const today = jstToday();
  const sc = await loadScorecard(sb as unknown as SbLike, { today, from: arg("--from") });
  const md = renderMarkdown(sc);
  if (process.argv.includes("--stdout")) {
    console.log(md);
    return;
  }
  const dir = arg("--out") ?? join(homedir(), ".jarvis_reports", "paper_scorecard");
  mkdirSync(dir, { recursive: true });
  const stem = today.replaceAll("-", "");
  writeFileSync(join(dir, `${stem}.md`), md, "utf8");
  writeFileSync(join(dir, `${stem}.json`), JSON.stringify(sc, null, 2) + "\n", "utf8");
  console.log(`書き出し: ${join(dir, `${stem}.md`)}（${sc.greenCount}/${sc.total} 達成）`);
  if (arg("--from") || process.argv.includes("--no-kpi")) return;
  try {
    const n = await recordGreenSignals(store, sc, new Date().toISOString());
    console.log(`KPI「成績表の🟢」へ記録: ${n}個`);
  } catch (e) {
    console.error(`KPI「成績表の🟢」へ記録できず（成績表は書き出し済み）: ${String((e as Error)?.message ?? e)}`);
  }
}

main().catch((e) => {
  console.error(String(e?.message ?? e));
  process.exit(1);
});
