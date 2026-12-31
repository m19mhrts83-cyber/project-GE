/**
 * 紙の売買の成績表を Markdown / JSON で書き出す（土曜の振り返りで読む）。売買の表は読み取りだけ。
 *
 *   cd ~/git-repos && set -a && source .env.jarvis_private && set +a
 *   cd apps/trade-desk && npx --yes tsx scripts/paperScorecard.ts [--from YYYY-MM-DD] [--out DIR] [--stdout] [--no-kpi]
 *
 * 出力: ~/.jarvis_reports/paper_scorecard/YYYYMMDD.md と .json（資金・金額は載せない）
 * 書き出しのあと、🟢の数と「すべて🟢が続いた週」を KPI の設定行（measurements.green_signals / green_weeks）へ書く。
 * 実売買の約定の件数（measurements.live_trades）も同じ更新で書く。
 * 続いた週は、上の出力フォルダにたまった毎週の .json から数える（--out の時も数える元は同じ）。
 * 成績表を読む前に、上の出力フォルダの振り返り（review_YYYYMMDD.md）を trade_reviews へ1週1行で残す
 * （「週の振り返り」の信号の元。実施の記録だけで本文は写さない。lib/paperReviewRecord.ts・アイテム589）。
 * --stdout・--from（期間を変えた試し）・--no-kpi の時は書かない（振り返りの記録も）。書けなくても成績表は残り、KPI は8日で🔴になる。
 * 必要な環境変数: JARVIS_SUPABASE_URL / JARVIS_SUPABASE_SERVICE_ROLE_KEY（値は出力しない）
 */
import { existsSync, mkdirSync, readdirSync, readFileSync, writeFileSync } from "node:fs";
import { homedir } from "node:os";
import { join } from "node:path";
import { createClient } from "@supabase/supabase-js";
import { loadLivePositions, loadScorecard, jstToday, type SbLike } from "../lib/paperScorecardLoad";
import { renderMarkdown } from "../lib/paperScorecard";
import { reviewRowsToAdd, REVIEW_KIND } from "../lib/paperReviewRecord";
import { KPI_SOURCE, countGreenWeeks, countLiveTrades, recordGreenSignals, type SettingsStore, type WeekCard } from "../lib/paperScorecardKpi";

function arg(name: string): string | null {
  const i = process.argv.indexOf(name);
  return i >= 0 ? (process.argv[i + 1] ?? null) : null;
}

const HISTORY_DIR = join(homedir(), ".jarvis_reports", "paper_scorecard");

/** 毎週の成績表（YYYYMMDD.json）。1枚でも読めなければ投げる（途切れたと数え間違えない） */
function readHistory(): WeekCard[] {
  if (!existsSync(HISTORY_DIR)) return [];
  return readdirSync(HISTORY_DIR)
    .filter((f) => /^\d{8}\.json$/.test(f))
    .map((f) => {
      const c = JSON.parse(readFileSync(join(HISTORY_DIR, f), "utf8")) as WeekCard;
      if (!/^\d{4}-\d{2}-\d{2}$/.test(c.to) || !Number.isInteger(c.greenCount) || !Number.isInteger(c.total))
        throw new Error(`${f} の形が違う`);
      return c;
    });
}

/** 振り返りのファイル。読めないファイルがあれば投げる（その週を振り返っていないと数え間違えない） */
function readReviewFiles(): { name: string; text: string }[] {
  if (!existsSync(HISTORY_DIR)) return [];
  return readdirSync(HISTORY_DIR)
    .filter((f) => /^review_\d{8}\.md$/.test(f))
    .map((name) => ({ name, text: readFileSync(join(HISTORY_DIR, name), "utf8") }));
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
  const writes = !process.argv.includes("--stdout") && !arg("--from") && !process.argv.includes("--no-kpi");
  if (writes) {
    try {
      const { data, error } = await sb
        .from("trade_reviews")
        .select("week_start, payload")
        .eq("payload->>review_kind", REVIEW_KIND);
      if (error) throw new Error(`振り返りの記録を読めない（${error.code}）`);
      const rows = reviewRowsToAdd(readReviewFiles(), data ?? [], today);
      if (rows.length) {
        const { error: insErr } = await sb.from("trade_reviews").insert(rows);
        if (insErr) throw new Error(`振り返りの記録を足せない（${insErr.code}）`);
      }
      console.log(`振り返りの記録: ${rows.length}週を足した${rows.length ? `（${rows.map((r) => r.payload.reviewed_on).join("・")}）` : ""}`);
    } catch (e) {
      console.error(`振り返りの記録は足せず（成績表は続けて書き出す）: ${String((e as Error)?.message ?? e)}`);
    }
  }
  const sc = await loadScorecard(sb as unknown as SbLike, { today, from: arg("--from") });
  const md = renderMarkdown(sc);
  if (process.argv.includes("--stdout")) {
    console.log(md);
    return;
  }
  const dir = arg("--out") ?? HISTORY_DIR;
  mkdirSync(dir, { recursive: true });
  const stem = today.replaceAll("-", "");
  writeFileSync(join(dir, `${stem}.md`), md, "utf8");
  writeFileSync(join(dir, `${stem}.json`), JSON.stringify(sc, null, 2) + "\n", "utf8");
  console.log(`書き出し: ${join(dir, `${stem}.md`)}（${sc.greenCount}/${sc.total} 達成）`);
  if (arg("--from") || process.argv.includes("--no-kpi")) return;
  let weeks: number | null = null;
  try {
    weeks = countGreenWeeks(readHistory(), sc);
  } catch (e) {
    console.error(`KPI「すべて🟢が続いた週」は数えられず: ${String((e as Error)?.message ?? e)}`);
  }
  let live: number | null = null;
  try {
    live = countLiveTrades(await loadLivePositions(sb as unknown as SbLike));
  } catch (e) {
    console.error(`KPI「実売買の記録」は数えられず: ${String((e as Error)?.message ?? e)}`);
  }
  try {
    const n = await recordGreenSignals(store, sc, new Date().toISOString(), weeks, live);
    console.log(`KPI「成績表の🟢」へ記録: ${n}個${weeks == null ? "" : `・「すべて🟢が続いた週」: ${weeks}週`}${live == null ? "" : `・「実売買の記録」: ${live}件`}`);
  } catch (e) {
    console.error(`KPI へ記録できず（成績表は書き出し済み）: ${String((e as Error)?.message ?? e)}`);
  }
}

main().catch((e) => {
  console.error(String(e?.message ?? e));
  process.exit(1);
});
