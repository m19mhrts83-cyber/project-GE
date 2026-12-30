import { NextResponse, type NextRequest } from "next/server";
import { createServiceClient } from "@/lib/supabase/admin";
import { bearerMatches, recordMacPoll, secretMatches } from "@/lib/obsidianReviewAgent";
import { validSavedReviewPaths } from "@/lib/obsidianReviewInbox";

export const runtime = "nodejs";
export const maxDuration = 15;

function authorized(request: NextRequest): boolean {
  return bearerMatches(request, "OBSIDIAN_REVIEW_POLL_KEY", [
    "OBSIDIAN_REVIEW_SUBMIT_KEY", "OBSIDIAN_REVIEW_READ_KEY", "OBSIDIAN_VAULT_POLL_KEY", "OBSIDIAN_REVIEW_MONITOR_KEY",
  ]);
}

function unavailable() {
  return NextResponse.json({ ok: false, error: "review inbox is not configured" }, { status: 503 });
}

/** Mac-only pull endpoint. It never exposes pending reviews without the poll key. */
export async function GET(request: NextRequest) {
  if (!authorized(request)) return NextResponse.json({ ok: false, error: "unauthorized" }, { status: 401 });
  const limitRaw = Number(request.nextUrl.searchParams.get("limit") || "5");
  const limit = Number.isInteger(limitRaw) ? Math.max(1, Math.min(limitRaw, 10)) : 5;
  const supabase = createServiceClient();
  if (!supabase) return unavailable();
  if (await recordMacPoll(supabase)) {
    console.error("obsidian_review_heartbeat_failed");
    return NextResponse.json({ ok: false, error: "heartbeat_failed" }, { status: 503 });
  }
  const dryRun = request.nextUrl.searchParams.get("dryRun") === "1";
  let expiredCount = 0;
  if (!dryRun) {
    // Keep the remote queue as a short-lived handoff, not a second journal.
    const expiry = new Date(Date.now() - 30 * 24 * 60 * 60 * 1000).toISOString();
    const { data: expired, error: expiryError } = await supabase
      .from("obsidian_review_inbox")
      .delete()
      .eq("status", "pending")
      .lt("created_at", expiry)
      .select("review_id");
    if (expiryError) {
      console.error("obsidian_review_expiry_cleanup_failed", expiryError.code || "db_error");
      return NextResponse.json({ ok: false, error: "inbox_cleanup_failed" }, { status: 500 });
    }
    expiredCount = expired?.length || 0;
  }
  const { data, error } = await supabase
    .from("obsidian_review_inbox")
    .select("review_id,review_date,raw_log,tactical_review,created_at,save_error")
    .eq("status", "pending")
    .order("created_at", { ascending: true })
    .limit(limit);
  if (error) {
    console.error("obsidian_review_poll_failed", error.code || "db_error");
    return NextResponse.json({ ok: false, error: "inbox_read_failed" }, { status: 500 });
  }
  // Saved on the Mac, but the Drive copy (what iPhone pulls) is not confirmed yet.
  const { data: drivePending, error: driveError } = await supabase
    .from("obsidian_review_inbox")
    .select("review_id,saved_paths")
    .eq("status", "delivered")
    .eq("drive_status", "pending")
    .order("delivered_at", { ascending: false })
    .limit(10);
  if (driveError) console.error("obsidian_review_drive_pending_failed", driveError.code || "db_error");
  let vaultReadItems: Record<string, unknown>[] = [];
  const readPollAuthorized = secretMatches(request.headers.get("x-obsidian-vault-poll-key"), "OBSIDIAN_VAULT_POLL_KEY", [
    "OBSIDIAN_REVIEW_SUBMIT_KEY", "OBSIDIAN_REVIEW_POLL_KEY", "OBSIDIAN_REVIEW_READ_KEY", "OBSIDIAN_REVIEW_MONITOR_KEY",
  ]);
  if (!dryRun && readPollAuthorized) {
    const now = new Date();
    const nowIso = now.toISOString();
    const staleClaim = new Date(now.getTime() - 2 * 60 * 1000).toISOString();
    await supabase
      .from("obsidian_vault_read_requests")
      .update({ status: "pending", claimed_at: null })
      .eq("status", "processing")
      .lt("claimed_at", staleClaim)
      .gt("expires_at", nowIso);
    await supabase.from("obsidian_vault_read_requests").delete().lt("expires_at", nowIso);
    const { data: pendingRead, error: readError } = await supabase
      .from("obsidian_vault_read_requests")
      .select("id,request_type,request_payload,created_at,expires_at")
      .eq("status", "pending")
      .gt("expires_at", nowIso)
      .order("created_at", { ascending: true })
      .limit(5);
    if (readError) {
      console.error("obsidian_vault_poll_failed", readError.code || "db_error");
      return NextResponse.json({ ok: false, error: "read_queue_unavailable" }, { status: 500 });
    }
    for (const item of pendingRead || []) {
      const { data: claimed, error: claimError } = await supabase
        .from("obsidian_vault_read_requests")
        .update({ status: "processing", claimed_at: nowIso })
        .eq("id", item.id)
        .eq("status", "pending")
        .select("id,request_type,request_payload,created_at,expires_at")
        .maybeSingle();
      if (claimError) {
        console.error("obsidian_vault_claim_failed", claimError.code || "db_error");
        continue;
      }
      if (claimed) vaultReadItems.push(claimed as Record<string, unknown>);
    }
  }
  return NextResponse.json(
    {
      ok: true,
      items: data || [],
      drive_pending: drivePending || [],
      vault_read_items: vaultReadItems,
      expired_count: expiredCount,
    },
    { headers: { "Cache-Control": "no-store" } },
  );
}

/**
 * Mac reports, one kind per call:
 * - { review_id, saved_paths, readback_sha256 }: saved, with the hash of the note re-read from disk
 * - { review_id, drive_ok: true }: the Drive copy has the same md5 as the Mac note
 * - { review_id, save_error }: could not save yet (short code only)
 * None of them certifies the iPhone.
 */
export async function POST(request: NextRequest) {
  if (!authorized(request)) return NextResponse.json({ ok: false, error: "unauthorized" }, { status: 401 });
  let body: Record<string, unknown>;
  try {
    body = (await request.json()) as Record<string, unknown>;
  } catch {
    return NextResponse.json({ ok: false, error: "invalid_json" }, { status: 400 });
  }
  const reviewId = typeof body.review_id === "string" ? body.review_id.trim() : "";
  const paths = Array.isArray(body.saved_paths) ? body.saved_paths : [];
  if (!/^[0-9a-f]{8}-[0-9a-f]{4}-[1-8][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/i.test(reviewId)) {
    return NextResponse.json({ ok: false, error: "invalid_ack" }, { status: 400 });
  }
  if (body.drive_ok === true || body.save_error !== undefined) return reportProgress(reviewId, body);
  const readback = typeof body.readback_sha256 === "string" ? body.readback_sha256 : null;
  if (!validSavedReviewPaths(reviewId, paths) || (readback !== null && !/^[0-9a-f]{64}$/.test(readback))) {
    return NextResponse.json({ ok: false, error: "invalid_ack" }, { status: 400 });
  }
  const supabase = createServiceClient();
  if (!supabase) return unavailable();
  const now = new Date().toISOString();
  let checked: Record<string, unknown> = {};
  if (readback !== null) {
    const received = await supabase
      .from("obsidian_review_inbox").select("status,content_sha256").eq("review_id", reviewId).maybeSingle();
    if (received.error) {
      console.error("obsidian_review_ack_failed", received.error.code || "db_error");
      return NextResponse.json({ ok: false, error: "ack_failed" }, { status: 500 });
    }
    const expected = received.data?.content_sha256 as string | null | undefined;
    if (received.data?.status === "pending" && expected && expected !== readback) {
      // Keep the body in the queue: the saved note is not what was received.
      await supabase.from("obsidian_review_inbox")
        .update({ readback_ok: false, readback_at: now, save_error: "readback_mismatch" })
        .eq("review_id", reviewId).eq("status", "pending");
      console.error("obsidian_review_readback_mismatch", reviewId.slice(0, 8));
      return NextResponse.json({ ok: false, error: "readback_mismatch" }, { status: 409 });
    }
    checked = { readback_ok: expected ? true : null, readback_at: now, drive_status: "pending" };
  }
  const { data, error } = await supabase
    .from("obsidian_review_inbox")
    .update({
      status: "delivered",
      delivered_at: now,
      saved_paths: paths,
      save_error: null,
      ...checked,
      raw_log: null,
      tactical_review: null,
    })
    .eq("review_id", reviewId)
    .eq("status", "pending")
    .select("review_id")
    .maybeSingle();
  if (error) {
    console.error("obsidian_review_ack_failed", error.code || "db_error");
    return NextResponse.json({ ok: false, error: "ack_failed" }, { status: 500 });
  }
  if (!data) {
    const existing = await supabase.from("obsidian_review_inbox").select("status").eq("review_id", reviewId).maybeSingle();
    if (existing.data?.status === "delivered") return NextResponse.json({ ok: true, already_delivered: true });
    return NextResponse.json({ ok: false, error: "review_not_found" }, { status: 404 });
  }
  return NextResponse.json({ ok: true, review_id: reviewId });
}

async function reportProgress(reviewId: string, body: Record<string, unknown>) {
  const supabase = createServiceClient();
  if (!supabase) return unavailable();
  const table = supabase.from("obsidian_review_inbox");
  const { error } = body.drive_ok === true
    ? await table.update({ drive_status: "ok", drive_checked_at: new Date().toISOString() })
        .eq("review_id", reviewId).eq("status", "delivered")
    : await table.update({ save_error: /^[a-z_]{1,60}$/.test(String(body.save_error)) ? body.save_error : "save_failed" })
        .eq("review_id", reviewId).eq("status", "pending");
  if (error) {
    console.error("obsidian_review_progress_failed", error.code || "db_error");
    return NextResponse.json({ ok: false, error: "progress_failed" }, { status: 500 });
  }
  return NextResponse.json({ ok: true, review_id: reviewId });
}
