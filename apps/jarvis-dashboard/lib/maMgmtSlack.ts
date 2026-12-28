/**
 * ［#consult へ戻す］［#管理会社 へ移す］を受ける所（2026-12-29・アイテム738）。
 * 差出人の決定を覚え、1通の出し先を書き換えるだけ。投稿し直すのは Mac の係（止まっていれば次の定時の #consult）。
 */
import { fetchMailActionTriage } from "@/lib/mailActionSlackAction";
import { createServiceClient } from "@/lib/supabase/admin";
import {
  MGMT_SENDERS_KEY,
  mgmtRouteBlocks,
  mgmtRoutePayload,
  mgmtSenderKey,
  withSenderChoice,
  type MaMgmtAction,
} from "@/lib/maMgmtRoute";

export async function handleMaMgmtAction(
  action: MaMgmtAction,
  triageId: string,
): Promise<{ kind: "replace" | "ephemeral"; text: string; blocks?: Array<Record<string, unknown>> }> {
  const no = (text: string) => ({ kind: "ephemeral" as const, text });
  const sb = createServiceClient();
  const row = await fetchMailActionTriage(triageId);
  if (!sb || !row) return no("❌ 対象のメール要対応が見つかりません");
  if (!["pending", "todoist"].includes(String(row.status || ""))) return no("この件はもう返信・見送り済みです（移していません）");
  const key = mgmtSenderKey(row);
  if (!key) return no("❌ 差出人が分からないので移せません");
  const at = new Date().toISOString();
  try {
    const cur = await sb.from("sync_meta").select("value").eq("key", MGMT_SENDERS_KEY).maybeSingle();
    if (cur.error) throw cur.error;
    const value = withSenderChoice(cur.data?.value, key, action === "mgmtmove" ? "mgmt" : "consult", at);
    const saved = await sb
      .from("sync_meta")
      .upsert({ key: MGMT_SENDERS_KEY, value, updated_at: at }, { onConflict: "key" });
    if (saved.error) throw saved.error;
    const up = await sb
      .from("triage_items")
      .update({ payload: mgmtRoutePayload(row.payload, action, at), updated_at: at })
      .eq("id", triageId);
    if (up.error) throw up.error;
  } catch {
    return no("❌ 記録できませんでした。もう一度押してください");
  }
  return {
    kind: "replace",
    text: action === "mgmtback" ? "#consult へ戻します" : "#管理会社 へ移します",
    blocks: mgmtRouteBlocks(action),
  };
}
