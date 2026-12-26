/**
 * KPI ボード 9枚目「トークン」の読み込み（サーバー専用・この枚を開いた時だけ）。
 * 表は1000行で黙って切れるので、表側で束ねたビュー（週×契約×モデル×持ち場／成果物1件の上位）だけを読む。
 * どれか1つでも読めない・上限に届いた時は null（画面は「元なし」。0 と偽らない）。
 * 確認用: 本番以外で KPI_TOKENS_FIXTURE にファイルの場所があれば、それを読む（画面の写しを撮る時だけ。本番では効かない）。
 */
import { readFile } from "node:fs/promises";
import type { SupabaseClient } from "@supabase/supabase-js";
import { pctByContract, type TokenMeta, type TokenProvider, type TokensInput, type TokenUnitRow, type TokenWeekRow } from "@/lib/kpiTokens";

const WEEK_COLS = "week_start,provider,contract,model,lane,requests,sub_requests,input_new,cache_write,cache_read,output,days,weight";
const UNIT_COLS = "contract,provider,unit_kind,unit_id,unit_label,bot,lane,top_model,models,requests,sub_requests,input_new,cache_write,cache_read,output,weight";
const WEEK_MAX = 1000;
const TOP_N = 10;
export async function loadTokens(sb: SupabaseClient | null, now: number): Promise<TokensInput | null> {
  const fx = process.env.NODE_ENV !== "production" ? process.env.KPI_TOKENS_FIXTURE : undefined;
  if (fx) return JSON.parse(await readFile(fx, "utf8")) as TokensInput;
  if (!sb) return null;
  const top = (p: TokenProvider) => sb.from("ai_token_unit_total").select(UNIT_COLS).eq("provider", p).order("weight", { ascending: false }).limit(TOP_N);
  const [weekly, topC, topX, meta, grok] = await Promise.all([
    sb.from("ai_token_weekly").select(WEEK_COLS).order("week_start", { ascending: true }).limit(WEEK_MAX),
    top("claude_code"),
    top("codex"),
    sb.from("sync_meta").select("key,value").in("key", ["ai_token_kpi", "ai_usage_now"]),
    sb.from("metrics").select("value,recorded_at").eq("metric", "ai_usage_now_pct").eq("entity", "grok_bot").order("recorded_at", { ascending: false }).limit(1),
  ]);
  if (weekly.error || topC.error || topX.error || meta.error || weekly.data.length >= WEEK_MAX) return null;
  const rows = weekly.data as unknown as TokenWeekRow[];
  const last = rows.at(-1)?.week_start;
  const weekTop = (p: TokenProvider) =>
    last ? sb.from("ai_token_unit_weekly").select(UNIT_COLS).eq("week_start", last).eq("provider", p).order("weight", { ascending: false }).limit(TOP_N) : null;
  const [wC, wX] = await Promise.all([weekTop("claude_code"), weekTop("codex")]);
  if (wC?.error || wX?.error) return null;
  const m = new Map((meta.data ?? []).map((r) => [String(r.key), r.value as string | null]));
  let tm: TokenMeta | null = null;
  try {
    tm = m.get("ai_token_kpi") ? (JSON.parse(String(m.get("ai_token_kpi"))) as TokenMeta) : null;
  } catch {
    tm = null;
  }
  const g = grok.error ? null : ((grok.data?.[0] as { value: number; recorded_at: string } | undefined) ?? null);
  return {
    weekly: rows,
    top: { claude_code: topC.data as unknown as TokenUnitRow[], codex: topX.data as unknown as TokenUnitRow[] },
    topWeek: { claude_code: (wC?.data ?? []) as unknown as TokenUnitRow[], codex: (wX?.data ?? []) as unknown as TokenUnitRow[] },
    meta: tm,
    pct: pctByContract(m.get("ai_usage_now"), now, g),
  };
}
