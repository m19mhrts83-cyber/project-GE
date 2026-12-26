import type { SupabaseClient } from "@supabase/supabase-js";

/**
 * 物件の段階を「見送り（passed）」にする（依頼デッキ 第2弾）。履歴 kurashift_re_deal_stage_events が正本。
 * 失敗しても本来の処理を止めない（呼び出し側は await するだけ。例外は出さずログ1行）。
 * 規則は scripts/jarvis_deal_stage.py と同じ（見送りへはいつでも可・同じ段階は何もしない）。
 */
export async function markDealStagePassed(
  sb: SupabaseClient,
  dealId: string,
  actor: string,
  note: string
): Promise<void> {
  try {
    const got = await sb.from("kurashift_re_deals").select("stage").eq("id", dealId).maybeSingle();
    if (got.error) throw new Error(got.error.message);
    const from = (got.data as { stage?: string | null } | null)?.stage ?? null;
    if (from === "passed") return;
    const ev = await sb.from("kurashift_re_deal_stage_events").insert({
      deal_id: dealId,
      from_stage: from,
      to_stage: "passed",
      actor,
      note,
    });
    if (ev.error) throw new Error(ev.error.message);
    const up = await sb
      .from("kurashift_re_deals")
      .update({ stage: "passed", stage_updated_at: new Date().toISOString() })
      .eq("id", dealId);
    if (up.error) throw new Error(up.error.message);
  } catch (e) {
    console.warn(`deal stage soft-fail: ${e instanceof Error ? e.message : String(e)}`);
  }
}
