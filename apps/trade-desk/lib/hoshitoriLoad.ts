/**
 * 星取表の材料を読むだけ（書かない）。画面（app/realestate/hoshitori・物件ページ・/api/re/summary）と判定の出力（scripts/hoshitori_judge.mts）が同じ物を使う。
 * 物件の行は1万件を超えるので、動きの記録がある物件の id を先に集めてから、その行だけを読む。
 */
import type { SupabaseClient } from "@supabase/supabase-js";
import type { DealRow, EventRow, HoshitoriInput, LoanRow, MessageRow } from "./hoshitori";

const DEAL_COLS =
  "id,title,status,stage,stage_updated_at,inquiry_status,inquiry_sent_at,owner_handed_on,price_man,area,property_fingerprint,summary_json,created_at,updated_at";

export const HOSHITORI_EVENT_TYPES = [
  "inquiry_sent",
  "inquiry_reply",
  "inquiry_kamiooya_form",
  "inquiry_listing_web",
  "ops_consult_form_submitted",
  "note",
  "unei_consult_sent",
  "unei_reply",
  "viewing_done",
  "offer_made",
  "owner_said",
];

type Page = PromiseLike<{ data: unknown[] | null; error: { message: string } | null }>;

/** PostgREST の1回の上限（1000件）を超えても全部読む。失敗は投げる（「0件」と見せない）。 */
async function all<T>(query: (from: number, to: number) => Page): Promise<T[]> {
  const out: T[] = [];
  for (let from = 0; ; from += 1000) {
    const { data, error } = await query(from, from + 999);
    if (error) throw new Error(error.message);
    out.push(...((data || []) as T[]));
    if (!data || data.length < 1000) return out;
  }
}

export async function loadHoshitori(sb: SupabaseClient): Promise<HoshitoriInput> {
  const events = await all<EventRow>((a, b) =>
    sb
      .from("kurashift_re_deal_events")
      .select("id,deal_id,event_type,actor,summary,payload,occurred_at")
      .in("event_type", HOSHITORI_EVENT_TYPES)
      .order("id")
      .range(a, b)
  );
  const messages = await all<MessageRow>((a, b) =>
    sb.from("kurashift_re_deal_messages").select("deal_id,direction,kind,occurred_at,subject").order("id").range(a, b)
  );
  const loans = await all<LoanRow>((a, b) =>
    sb
      .from("kurashift_re_loan_consults")
      .select("deal_id,status,consulted_on,updated_at,next_action,next_action_due,created_by")
      .order("id")
      .range(a, b)
  );
  // 行だけに記録がある物（返事待ち・返事あり・送信日・フォーム送信・進める）
  const flagged = await all<DealRow>((a, b) =>
    sb
      .from("kurashift_re_deals")
      .select(DEAL_COLS)
      .or(
        [
          "inquiry_status.in.(awaiting_reply,has_reply)",
          "and(inquiry_sent_at.not.is.null,inquiry_status.neq.awaiting_grok)",
          "owner_handed_on.not.is.null",
          // 星取表に載るかは buildBoard が決める。この2つは /deals の「動いている物件」（reDealMoving.ts）が使う
          "status.in.(offer,loan)",
          "summary_json->slack_deal_active->>ts.not.is.null",
          "summary_json->>pursue.eq.true",
          "summary_json->>kamiooya_form_submitted_at.not.is.null",
          "summary_json->>listing_web_submitted_at.not.is.null",
          "summary_json->>ops_consult_submitted_at.not.is.null",
        ].join(",")
      )
      .order("id")
      .range(a, b)
  );

  const deals = new Map(flagged.map((d) => [d.id, d]));
  const fetchByIds = async (ids: string[]) => {
    const want = [...new Set(ids)].filter((id) => id && !deals.has(id));
    for (let i = 0; i < want.length; i += 100) {
      const rows = await all<DealRow>((a, b) =>
        sb.from("kurashift_re_deals").select(DEAL_COLS).in("id", want.slice(i, i + 100)).order("id").range(a, b)
      );
      for (const d of rows) deals.set(d.id, d);
    }
  };
  await fetchByIds([
    ...events.map((e) => e.deal_id),
    ...messages.map((m) => m.deal_id),
    ...loans.map((l) => l.deal_id || ""),
  ]);
  // 重複の寄せ先も読む（同じ物件を1行にするため）
  await fetchByIds([...deals.values()].map((d) => String((d.summary_json || {}).duplicate_of || "")));

  const cities = await all<HoshitoriInput["cities"][number]>((a, b) =>
    sb.from("jp_municipalities").select("pref_name,city_name").is("ward_name", null).order("muni_code").range(a, b)
  );

  return { deals: [...deals.values()], events, messages, loans, cities };
}

/**
 * 1物件の星取の材料（物件ページの1行用）。その行と、重複の印でつながる行だけを読む。
 * 題名と価格でまとまる別の行は読まない（全物件の画面 /realestate/hoshitori で見る）。
 */
const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

export async function loadHoshitoriForDeal(sb: SupabaseClient, dealId: string): Promise<HoshitoriInput> {
  if (!UUID.test(dealId)) return { deals: [], events: [], messages: [], loans: [], cities: [] };
  const { data: self, error } = await sb.from("kurashift_re_deals").select(DEAL_COLS).eq("id", dealId).maybeSingle();
  if (error) throw new Error(error.message);
  if (!self) return { deals: [], events: [], messages: [], loans: [], cities: [] };
  const dup = String(((self as DealRow).summary_json || {}).duplicate_of || "");
  const root = UUID.test(dup) ? dup : dealId;
  const { data: linked, error: e2 } = await sb
    .from("kurashift_re_deals")
    .select(DEAL_COLS)
    .or(`id.eq.${root},summary_json->>duplicate_of.eq.${root}`);
  if (e2) throw new Error(e2.message);
  const deals = new Map<string, DealRow>([[dealId, self as DealRow]]);
  for (const d of (linked || []) as DealRow[]) deals.set(d.id, d);
  const ids = [...deals.keys()];
  const [events, messages, loans, cities] = await Promise.all([
    all<EventRow>((a, b) =>
      sb
        .from("kurashift_re_deal_events")
        .select("id,deal_id,event_type,actor,summary,payload,occurred_at")
        .in("deal_id", ids)
        .in("event_type", HOSHITORI_EVENT_TYPES)
        .order("id")
        .range(a, b)
    ),
    all<MessageRow>((a, b) =>
      sb.from("kurashift_re_deal_messages").select("deal_id,direction,kind,occurred_at,subject").in("deal_id", ids).order("id").range(a, b)
    ),
    all<LoanRow>((a, b) =>
      sb
        .from("kurashift_re_loan_consults")
        .select("deal_id,status,consulted_on,updated_at,next_action,next_action_due,created_by")
        .in("deal_id", ids)
        .order("id")
        .range(a, b)
    ),
    all<HoshitoriInput["cities"][number]>((a, b) =>
      sb.from("jp_municipalities").select("pref_name,city_name").is("ward_name", null).order("muni_code").range(a, b)
    ),
  ]);
  return { deals: [...deals.values()], events, messages, loans, cities };
}
