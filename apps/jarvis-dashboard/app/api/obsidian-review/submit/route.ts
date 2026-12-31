import { NextResponse, type NextRequest } from "next/server";
import { createServiceClient } from "@/lib/supabase/admin";
import {
  enqueueDailyReview, logReviewRejected, rejectedKeyReason, REVIEW_ID_CONFLICT, REVIEW_ID_CONFLICT_TEXT,
  submitKeyMatches, validateDailyReview,
} from "@/lib/obsidianReviewInbox";

export const runtime = "nodejs";
export const maxDuration = 15;
const MAX_BODY_BYTES = 768 * 1024;

/** Bearer-authenticated endpoint for a ChatGPT Sites plugin or API Action. */
export async function POST(request: NextRequest) {
  const bearer = request.headers.get("authorization")?.replace(/^Bearer\s+/i, "") || "";
  if (!submitKeyMatches(bearer)) {
    logReviewRejected("submit", rejectedKeyReason(request.headers.get("authorization")));
    return NextResponse.json({ ok: false, error: "unauthorized" }, { status: 401 });
  }
  const raw = await request.text();
  if (Buffer.byteLength(raw, "utf8") > MAX_BODY_BYTES) {
    logReviewRejected("submit", "payload_too_large");
    return NextResponse.json({ ok: false, error: "payload_too_large" }, { status: 413 });
  }
  let body: Record<string, unknown>;
  try {
    body = JSON.parse(raw) as Record<string, unknown>;
  } catch {
    logReviewRejected("submit", "invalid_json");
    return NextResponse.json({ ok: false, error: "invalid_json" }, { status: 400 });
  }
  const validated = validateDailyReview(body);
  if (!validated.ok) {
    logReviewRejected("submit", validated.error);
    return NextResponse.json({ ok: false, error: validated.error }, { status: 400 });
  }
  const supabase = createServiceClient();
  if (!supabase) return NextResponse.json({ ok: false, error: "review_inbox_not_configured" }, { status: 503 });
  try {
    const result = await enqueueDailyReview(supabase, validated.value);
    return NextResponse.json(
      { ok: true, ...result, review_id: validated.value.review_id },
      { status: result.duplicate ? 200 : 202, headers: { "Cache-Control": "no-store" } },
    );
  } catch (error) {
    const code = error instanceof Error ? error.message : "db_error";
    if (code === REVIEW_ID_CONFLICT) {
      logReviewRejected("submit", code);
      return NextResponse.json({ ok: false, error: code, message: REVIEW_ID_CONFLICT_TEXT }, { status: 409 });
    }
    console.error("obsidian_review_submit_failed", code);
    return NextResponse.json({ ok: false, error: "review_could_not_be_queued" }, { status: 500 });
  }
}
