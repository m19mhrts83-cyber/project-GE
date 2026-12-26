/**
 * 物件の「段階」（kurashift_re_deals.stage）。依頼デッキ 第2弾（アイテム492）。
 * 規則は scripts/jarvis_deal_stage.py と同じ（飛び級は note 必須・同じ段階は何もしない・passed へはいつでも可）。
 * 画面（松野さんが押す）から書く時だけここを通す。台本は Python 側の jarvis_deal_stage.py を使う。
 */
import type { SupabaseClient } from "@supabase/supabase-js";

export const DEAL_STAGES = [
  "candidate",
  "inquiry",
  "replied",
  "researching",
  "viewing",
  "offer",
  "loan",
  "closing",
  "passed",
] as const;
export type DealStage = (typeof DEAL_STAGES)[number];

export const DEAL_STAGE_LABEL: Record<DealStage, string> = {
  candidate: "候補",
  inquiry: "問い合わせ中",
  replied: "返事あり",
  researching: "調べ中",
  viewing: "内見",
  offer: "買付",
  loan: "融資",
  closing: "決済",
  passed: "見送り",
};

const FORWARD = DEAL_STAGES.slice(0, -1);

export function isDealStage(v: unknown): v is DealStage {
  return typeof v === "string" && (DEAL_STAGES as readonly string[]).includes(v);
}

/** 飛び級（順の2つ以上先へ）か。passed への移動・後戻り・初回は不要。 */
export function stageNeedsNote(from: string | null | undefined, to: DealStage): boolean {
  if (to === "passed" || !from || from === "passed") return false;
  const a = (FORWARD as readonly string[]).indexOf(from);
  const b = (FORWARD as readonly string[]).indexOf(to);
  if (a < 0 || b < 0) return false;
  return b - a >= 2;
}

export type StageResult =
  | { ok: true; changed: boolean; from: string | null; to: DealStage }
  | { ok: false; error: string };

export async function recordDealStage(
  supabase: SupabaseClient,
  dealId: string,
  to: DealStage,
  opts: { actor: string; note?: string | null; decisionId?: string | null; runId?: string | null }
): Promise<StageResult> {
  const { data: row, error: getErr } = await supabase
    .from("kurashift_re_deals")
    .select("id, stage")
    .eq("id", dealId)
    .maybeSingle();
  if (getErr || !row) return { ok: false, error: getErr?.message || "not found" };
  const from = (row.stage as string | null) ?? null;
  if (from === to) return { ok: true, changed: false, from, to };
  const note = (opts.note ?? "").trim();
  if (stageNeedsNote(from, to) && !note) {
    return { ok: false, error: `飛び級（${from}→${to}）はメモが必要です` };
  }
  const { error: evErr } = await supabase.from("kurashift_re_deal_stage_events").insert({
    deal_id: dealId,
    from_stage: from,
    to_stage: to,
    actor: opts.actor,
    run_id: opts.runId ?? null,
    decision_id: opts.decisionId ?? null,
    note: note || null,
  });
  if (evErr) return { ok: false, error: evErr.message };
  const { error: upErr } = await supabase
    .from("kurashift_re_deals")
    .update({ stage: to, stage_updated_at: new Date().toISOString() })
    .eq("id", dealId);
  if (upErr) return { ok: false, error: upErr.message };
  return { ok: true, changed: true, from, to };
}
