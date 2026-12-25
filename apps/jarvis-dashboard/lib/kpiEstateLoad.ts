/**
 * KPI ボード 7枚目「大家業とお金」の読み込み（サーバー専用）。札の作り方は lib/kpiEstate.ts。
 * 読むのは件数と検算に使う数だけ（物件名・取引先名は読まない）。読めない時は null を返し、画面は「元なし」（未取得）の札にする。
 */
import type { SupabaseClient } from "@supabase/supabase-js";
import { ESTATE_STAGES, YIELD_FIELDS, yieldSummary, type EstateInput, type FieldRow } from "@/lib/kpiEstate";

/** 検算の行を読む上限。届いたら途中までしか読めていないので、数を出さない */
const FIELD_ROWS_MAX = 5000;
const ID_CHUNK = 100;

/** 段階ごとの件数（count=exact・head。行は読まない）と、段階が最後に動いた時刻 */
async function loadStages(sb: SupabaseClient): Promise<EstateInput["stages"]> {
  const [counts, last] = await Promise.all([
    Promise.all(
      ESTATE_STAGES.map(async (stage) => {
        const { count, error } = await sb.from("kurashift_re_deals").select("id", { count: "exact", head: true }).eq("stage", stage);
        return error ? null : (count ?? 0);
      }),
    ),
    sb.from("kurashift_re_deals").select("stage_updated_at").not("stage_updated_at", "is", null).order("stage_updated_at", { ascending: false }).limit(1),
  ]);
  if (counts.some((n) => n == null)) return null;
  return {
    counts: Object.fromEntries(ESTATE_STAGES.map((s, i) => [s, counts[i] as number])),
    lastMoved: last.error ? null : ((last.data?.[0]?.stage_updated_at as string | undefined) ?? null),
  };
}

/** 15%の検算。採らなかった値（status=rejected）と、見送った物件は数えない */
async function loadYields(sb: SupabaseClient): Promise<EstateInput["yields"]> {
  const { data, error } = await sb
    .from("kurashift_re_deal_field_values")
    .select("deal_id,field_id,value_text,value_number,updated_at")
    .in("field_id", YIELD_FIELDS)
    .neq("status", "rejected")
    .limit(FIELD_ROWS_MAX);
  if (error || !data || data.length >= FIELD_ROWS_MAX) return null;
  const rows = data as FieldRow[];
  const ids = [...new Set(rows.map((r) => r.deal_id))];
  const skip = new Set<string>();
  for (let i = 0; i < ids.length; i += ID_CHUNK) {
    const res = await sb.from("kurashift_re_deals").select("id,stage,status").in("id", ids.slice(i, i + ID_CHUNK));
    if (res.error) return null;
    for (const d of res.data ?? []) if (d.stage === "passed" || d.status === "passed") skip.add(String(d.id));
  }
  return yieldSummary(rows, skip);
}

export async function loadEstate(sb: SupabaseClient): Promise<Pick<EstateInput, "stages" | "yields">> {
  const [stages, yields] = await Promise.all([loadStages(sb).catch(() => null), loadYields(sb).catch(() => null)]);
  return { stages, yields };
}
