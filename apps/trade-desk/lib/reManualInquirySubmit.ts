/**
 * 手で送った問合せ（神大家紹介フォーム・掲載ページのフォーム）の記録。
 *
 * 2026-12-26: 2つのボタンが kamiooya_form_submitted_at / listing_web_submitted_at だけを書き、
 * inquiry_sent_at を書いていなかった（511 の催促で「日付不明」になり、返事待ちの日数も数えられない）。
 * 判断履歴のイベントも insert のエラーを見ておらず、許可されていない event_type で黙って落ちていた。
 */

export type ManualInquiryKind = "kamiooya_form" | "listing_web";

export const MANUAL_INQUIRY_EVENT: Record<ManualInquiryKind, string> = {
  kamiooya_form: "inquiry_kamiooya_form",
  listing_web: "inquiry_listing_web",
};

type Sj = Record<string, unknown>;

/** 物件の行に書く値（列と summary_json の両方に inquiry_sent_at を入れる）。 */
export function manualInquiryUpdate(
  kind: ManualInquiryKind,
  sj: Sj,
  now: string,
  actor: string,
  extra: Sj = {}
): { inquiry_status: "awaiting_reply"; inquiry_sent_at: string; summary_json: Sj; updated_at: string } {
  const submitted =
    kind === "kamiooya_form"
      ? { kamiooya_form_submitted_at: now, kamiooya_form_submitted_by: actor }
      : { inquiry_channel: "listing_web", listing_web_submitted_at: now, listing_web_submitted_by: actor };
  return {
    inquiry_status: "awaiting_reply",
    inquiry_sent_at: now,
    summary_json: { ...sj, inquiry_status: "awaiting_reply", inquiry_sent_at: now, ...submitted, ...extra },
    updated_at: now,
  };
}

type InsertResult = PromiseLike<{ error: { message: string } | null }>;
type EventsClient = {
  from(table: string): { insert(row: Record<string, unknown>): InsertResult };
};

/** 判断履歴に1行入れる。失敗したらメッセージを返す（null なら記録できた）。 */
export async function recordManualInquiryEvent(
  supabase: EventsClient,
  args: { dealId: string; kind: ManualInquiryKind; status: string; summary: string; payload: Sj }
): Promise<string | null> {
  try {
    const { error } = await supabase.from("kurashift_re_deal_events").insert({
      deal_id: args.dealId,
      event_type: MANUAL_INQUIRY_EVENT[args.kind],
      from_status: args.status,
      to_status: args.status,
      actor: "user",
      summary: args.summary,
      payload: args.payload,
    });
    return error ? error.message || "event insert failed" : null;
  } catch (e) {
    return e instanceof Error ? e.message : String(e);
  }
}
