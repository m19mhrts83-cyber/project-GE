/**
 * 購入の返信を #物件購入 のスレッドへ出す（2026-12-29・アイテム740 PR3）。
 * 出し先を決めて投稿するのは Mac の係（scripts/jarvis_purchase_route.py）。ここは行き先を直すボタンの決まり。純粋関数だけ。
 */

/** scripts/jarvis_purchase_route.py の ROUTE_KEY と同じ。slack_ で始まる印は返信の再取込でも消えない */
export const PURCHASE_ROUTE_KEY = "slack_purchase_route";

/** back=#consult へ戻す / move=#物件購入 へ移す / this=この物件 / none=どれでもない */
export type PurchaseAction = "back" | "move" | "this" | "none";
export type PurchaseButton = { action: PurchaseAction; id: string; dealId?: string };

const TRIAGE_ID = "[a-zA-Z0-9_.:-]{6,80}";
const DEAL_ID = "[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}";

/** pr:back|move|none:{triage_id} / pr:this:{deal_id}:{triage_id} */
export function parsePurchaseButton(value: string): PurchaseButton | null {
  const v = String(value || "").trim();
  const pick = v.match(new RegExp(`^pr:this:(${DEAL_ID}):(${TRIAGE_ID})$`, "i"));
  if (pick) return { action: "this", dealId: pick[1].toLowerCase(), id: pick[2] };
  const m = v.match(new RegExp(`^pr:(back|move|none):(${TRIAGE_ID})$`));
  return m ? { action: m[1] as PurchaseAction, id: m[2] } : null;
}

function asRecord(v: unknown): Record<string, unknown> {
  return v && typeof v === "object" && !Array.isArray(v) ? { ...(v as Record<string, unknown>) } : {};
}

/** ボタンを押した後の payload。出した印を外すので、係か次の定時が出し直す。「どれでもない」は記録だけ。 */
export function purchaseRoutePayload(
  payload: Record<string, unknown> | null | undefined,
  b: PurchaseButton,
  at: string,
): Record<string, unknown> {
  const out = asRecord(payload);
  if (b.action === "none") {
    out[PURCHASE_ROUTE_KEY] = { ...asRecord(out[PURCHASE_ROUTE_KEY]), picked: "none", picked_at: at };
    return out;
  }
  out[PURCHASE_ROUTE_KEY] =
    b.action === "back"
      ? { status: "returned", at }
      : { status: "requested", at, ...(b.dealId ? { deal_id: b.dealId } : {}) };
  delete out.slack_vr_posted_at;
  delete out.slack_ma_posted_at;
  delete out.slack_ma_pending;
  return out;
}

export function purchaseMovedText(action: PurchaseAction): string {
  if (action === "back") return "↩️ *#consult へ戻します*（数分でカードが出ます。夜は朝8時以降）";
  if (action === "move") return "📁 *#物件購入 へ移します*（数分でスレッドに出ます。夜は朝8時以降）";
  return "📁 *この物件のスレッドへ移します*（数分で出ます。夜は朝8時以降）\n同じメールの続きは、次からもこの物件に出します";
}

/** 候補の札だけ外す（返信のボタンは残す）。係が付けた block_id の頭で見分ける。 */
export function withoutPickBlocks(blocks: unknown): Array<Record<string, unknown>> {
  return (Array.isArray(blocks) ? (blocks as Array<Record<string, unknown>>) : []).filter(
    (b) => !String(b?.block_id || "").startsWith("purchase_pick"),
  );
}
