/**
 * #物件購入 のカードと、#consult の［#物件購入 へ移す］を受ける所（2026-12-29・アイテム740 PR3）。
 * 1通の行き先を書き換えるだけ。投稿し直すのは Mac の係（止まっていれば次の定時の #consult）。
 */
import { createServiceClient } from "@/lib/supabase/admin";
import {
  purchaseMovedText,
  purchaseRoutePayload,
  withoutPickBlocks,
  type PurchaseButton,
} from "@/lib/purchaseRoute";

export async function handlePurchaseAction(
  b: PurchaseButton,
  messageBlocks: unknown,
): Promise<{ kind: "replace" | "ephemeral"; text: string; blocks?: Array<Record<string, unknown>> }> {
  const no = (text: string) => ({ kind: "ephemeral" as const, text });
  const sb = createServiceClient();
  if (!sb) return no("❌ 記録先につながりません");
  const at = new Date().toISOString();
  try {
    const cur = await sb.from("triage_items").select("status,payload").eq("id", b.id).maybeSingle();
    if (cur.error) throw cur.error;
    if (!cur.data) return no("❌ 対象のメールが見つかりません");
    if (String(cur.data.status || "") !== "pending") return no("この件はもう返信・見送り済みです（移していません）");
    const up = await sb
      .from("triage_items")
      .update({ payload: purchaseRoutePayload(cur.data.payload, b, at), updated_at: at })
      .eq("id", b.id)
      .eq("status", "pending")
      .select("id");
    if (up.error) throw up.error;
    if (!up.data?.length) return no("この件はもう返信・見送り済みです（移していません）");
  } catch {
    return no("❌ 記録できませんでした。もう一度押してください");
  }
  if (b.action === "none") {
    const left = withoutPickBlocks(messageBlocks);
    if (!left.length) return no("記録しました。業者のスレッドに残します");
    return { kind: "replace", text: "業者のスレッドに残します", blocks: left };
  }
  const text = purchaseMovedText(b.action);
  return { kind: "replace", text, blocks: [{ type: "section", text: { type: "mrkdwn", text } }] };
}
