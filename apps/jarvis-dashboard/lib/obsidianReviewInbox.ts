import { timingSafeEqual } from "crypto";
import type { SupabaseClient } from "@supabase/supabase-js";
import { receiptOf } from "./obsidianReviewStatus.ts";

export type DailyReview = {
  review_id: string;
  date: string;
  raw_log: string;
  tactical_review: string;
};

export type ReviewValidation = { ok: true; value: DailyReview } | { ok: false; error: string };

export function validateDailyReview(input: Record<string, unknown>): ReviewValidation {
  const reviewId = typeof input.review_id === "string" ? input.review_id.trim() : "";
  const reviewDate = typeof input.date === "string" ? input.date.trim() : "";
  const rawLog = typeof input.raw_log === "string" ? input.raw_log : "";
  const tactical = typeof input.tactical_review === "string" ? input.tactical_review : "";
  if (!/^[0-9a-f]{8}-[0-9a-f]{4}-[1-8][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/i.test(reviewId)) {
    return { ok: false, error: "review_id must be a UUID" };
  }
  const parsedDate = /^\d{4}-\d{2}-\d{2}$/.test(reviewDate) ? new Date(`${reviewDate}T00:00:00Z`) : null;
  if (!parsedDate || Number.isNaN(parsedDate.getTime()) || parsedDate.toISOString().slice(0, 10) !== reviewDate) {
    return { ok: false, error: "date must be YYYY-MM-DD" };
  }
  if (!rawLog.trim() || !tactical.trim() || rawLog.length > 180_000 || tactical.length > 60_000) {
    return { ok: false, error: "review content is empty or too long" };
  }
  return {
    ok: true,
    value: { review_id: reviewId, date: reviewDate, raw_log: rawLog, tactical_review: tactical },
  };
}

export function submitKeyMatches(supplied: string, envName = "OBSIDIAN_REVIEW_SUBMIT_KEY"): boolean {
  const expected = (process.env[envName] || "").trim();
  const otherKeys = [
    "OBSIDIAN_REVIEW_POLL_KEY",
    "OBSIDIAN_REVIEW_READ_KEY",
    "OBSIDIAN_VAULT_POLL_KEY",
    "OBSIDIAN_REVIEW_MONITOR_KEY",
  ];
  if (!expected || otherKeys.some((name) => expected === (process.env[name] || "").trim())) return false;
  const a = Buffer.from(expected);
  const b = Buffer.from(supplied.trim());
  return a.length === b.length && timingSafeEqual(a, b);
}

/**
 * 入口で断った送信の跡を残す（理由だけ。本文・鍵・番号は書かない）。
 * 断った物は受付の表に残らないので、これが無いと「送ったのに届かない」を後から調べられない。
 */
export function logReviewRejected(via: "mcp" | "submit", reason: string): void {
  console.error("obsidian_review_rejected", JSON.stringify({ via, reason }));
}

export function rejectedKeyReason(authorization: string | null): "key_missing" | "key_mismatch" {
  return (authorization || "").replace(/^Bearer\s*/i, "").trim() ? "key_mismatch" : "key_missing";
}

export const REVIEW_ID_CONFLICT = "review_id_conflict";
export const REVIEW_ID_CONFLICT_TEXT =
  "この review_id は、中身か日付の違うレビューで使用済みです。今回の内容は受け付けていません。新しい review_id で送り直してください";

/** Same id + same content is a safe retry. Same id + different content is refused, never silently dropped. */
export async function enqueueDailyReview(
  supabase: SupabaseClient,
  review: DailyReview,
): Promise<{ accepted: boolean; duplicate: boolean }> {
  const receipt = receiptOf(review.raw_log, review.tactical_review);
  const { data, error } = await supabase
    .from("obsidian_review_inbox")
    .insert({
      review_id: review.review_id,
      review_date: review.date,
      raw_log: review.raw_log,
      tactical_review: review.tactical_review,
      ...receipt,
    })
    .select("review_id")
    .maybeSingle();
  if (error?.code === "23505") {
    const existing = await supabase
      .from("obsidian_review_inbox")
      .select("review_date,content_sha256")
      .eq("review_id", review.review_id)
      .maybeSingle();
    if (existing.error || !existing.data) throw new Error(existing.error?.code || "db_error");
    // Rows received before the receipt columns existed have no hash; only the date can be compared.
    const { review_date: savedDate, content_sha256: savedHash } = existing.data;
    if (savedDate !== review.date || (savedHash && savedHash !== receipt.content_sha256)) {
      throw new Error(REVIEW_ID_CONFLICT);
    }
    return { accepted: true, duplicate: true };
  }
  if (error) throw new Error(error.code || "db_error");
  return { accepted: Boolean(data), duplicate: false };
}

/** Accept one monthly daily note, plus legacy two-file receipts during rollout. */
export function validSavedReviewPaths(reviewId: string, paths: unknown[]): boolean {
  if (paths.length === 1 && typeof paths[0] === "string") {
    // A second review for the same day (owner decision) is saved as YYYY-MM-DD_2.md.
    const m = /^01_Journaling\/★Journal\/(\d{4}-\d{2})\/(\d{4}-\d{2}-\d{2})(?:_[2-9])?\.md$/.exec(paths[0]);
    if (!m || m[1] !== m[2].slice(0, 7)) return false;
    const date = new Date(`${m[2]}T00:00:00Z`);
    return !Number.isNaN(date.getTime()) && date.toISOString().slice(0, 10) === m[2];
  }
  if (paths.length !== 2 || paths.some((p) => typeof p !== "string")) return false;
  const suffix = reviewId.slice(0, 8);
  const first = paths[0] as string;
  const prefix = "01_Journaling/★Journal/日次レビュー/";
  const match = /^(\d{4}-\d{2}-\d{2})_/.exec(first.slice(prefix.length));
  if (!match) return false;
  const stem = `${prefix}${match[1]}_${suffix}`;
  return paths[0] === `${stem}_生ログ.md` && paths[1] === `${stem}_戦術レビュー.md`;
}

export const STUCK_PENDING_MS = 2 * 60 * 60 * 1000;

/**
 * Decide whether pending reviews that the Mac has not saved for 2h+ need a new #ops line.
 * Notifies once per newly stuck review_id; an empty stuck set clears the memory silently.
 */
export function stuckPendingAlert(
  pending: { review_id: string; created_at: string }[],
  alreadyNotified: string | null,
  now: number,
): { ids: string; notify: boolean; count: number; oldest: string | null } {
  const stuck = pending
    .filter((row) => now - Date.parse(row.created_at) >= STUCK_PENDING_MS)
    .sort((a, b) => Date.parse(a.created_at) - Date.parse(b.created_at));
  // 続けて作られた id は先頭8文字が同じことがあるので、末尾4文字も使う
  const ids = stuck.map((row) => `${row.review_id.slice(0, 8)}${row.review_id.slice(-4)}`);
  const previous = new Set((alreadyNotified || "").split(",").filter(Boolean));
  return {
    ids: ids.join(","),
    notify: ids.some((id) => !previous.has(id)),
    count: ids.length,
    oldest: stuck[0]?.created_at ?? null,
  };
}
