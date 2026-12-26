/**
 * Run: npx tsx lib/reManualInquirySubmit.selftest.ts
 */
import { manualInquiryUpdate, recordManualInquiryEvent, MANUAL_INQUIRY_EVENT } from "./reManualInquirySubmit";

function assert(cond: unknown, msg: string): asserts cond {
  if (!cond) throw new Error(msg);
}

const NOW = "2026-12-26T03:00:00.000Z";

// 神大家フォーム: 送信日を列と summary_json の両方に入れる
const k = manualInquiryUpdate("kamiooya_form", { keep: 1 }, NOW, "sample-user");
assert(k.inquiry_sent_at === NOW && k.inquiry_status === "awaiting_reply", "kamiooya column");
assert(k.summary_json.inquiry_sent_at === NOW, "kamiooya sj sent_at");
assert(k.summary_json.kamiooya_form_submitted_at === NOW && k.summary_json.kamiooya_form_submitted_by === "sample-user", "kamiooya submitted");
assert(k.summary_json.keep === 1 && !("listing_web_submitted_at" in k.summary_json), "kamiooya keeps sj");

// 掲載ページ: 送信日と経路・URL
const l = manualInquiryUpdate("listing_web", {}, NOW, "sample-user", { listing_web_url: "https://example.invalid/p/1" });
assert(l.inquiry_sent_at === NOW && l.summary_json.inquiry_sent_at === NOW, "listing sent_at");
assert(l.summary_json.inquiry_channel === "listing_web" && l.summary_json.listing_web_submitted_at === NOW, "listing submitted");
assert(l.summary_json.listing_web_url === "https://example.invalid/p/1", "listing url");

// イベント: 種類ごとの event_type で1行入れる
function fake(result: { error: { message: string } | null } | Error) {
  const rows: Record<string, unknown>[] = [];
  return {
    rows,
    from(table: string) {
      assert(table === "kurashift_re_deal_events", "table");
      return {
        insert(row: Record<string, unknown>) {
          rows.push(row);
          return result instanceof Error ? Promise.reject(result) : Promise.resolve(result);
        },
      };
    },
  };
}

(async () => {
  const ok = fake({ error: null });
  const r1 = await recordManualInquiryEvent(ok, { dealId: "d1", kind: "listing_web", status: "viewing", summary: "s", payload: { a: 1 } });
  assert(r1 === null, "ok returns null");
  assert(ok.rows[0].event_type === "inquiry_listing_web" && ok.rows[0].deal_id === "d1", "listing event row");
  assert(ok.rows[0].from_status === "viewing" && ok.rows[0].to_status === "viewing", "status kept");
  assert(MANUAL_INQUIRY_EVENT.kamiooya_form === "inquiry_kamiooya_form", "kamiooya event type");

  // 失敗は黙らず、メッセージを返す（以前は捨てていた）
  const bad = fake({ error: { message: "violates check constraint kurashift_re_deal_events_event_type_check" } });
  const r2 = await recordManualInquiryEvent(bad, { dealId: "d1", kind: "kamiooya_form", status: "info", summary: "s", payload: {} });
  assert(r2 !== null && r2.includes("check constraint"), "error surfaced");

  const thrown = fake(new Error("network down"));
  const r3 = await recordManualInquiryEvent(thrown, { dealId: "d1", kind: "kamiooya_form", status: "info", summary: "s", payload: {} });
  assert(r3 === "network down", "thrown surfaced");

  console.log("reManualInquirySubmit.selftest OK");
})().catch((e) => {
  console.error(e);
  process.exit(1);
});
