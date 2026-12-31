import { createHash } from "crypto";

/** 日次レビューの保存確認。本文は扱わず、文字数・ハッシュ・時刻だけで状態を言う。 */

export type ReviewReceipt = { content_sha256: string; raw_chars: number; tactical_chars: number };

/** Mac 側（scripts/jarvis_obsidian_review_inbox.py の receipt_of）と同じ計算。文字数は文字単位（コードポイント）。 */
export function receiptOf(rawLog: string, tactical: string): ReviewReceipt {
  return {
    content_sha256: createHash("sha256").update(`${rawLog}\0${tactical}`, "utf8").digest("hex"),
    raw_chars: [...rawLog].length,
    tactical_chars: [...tactical].length,
  };
}

export type ReviewStatusRow = {
  review_id: string;
  review_date: string;
  status: string;
  created_at: string;
  content_sha256: string | null;
  raw_chars: number | null;
  tactical_chars: number | null;
  readback_ok: boolean | null;
  drive_status: string | null;
  save_error: string | null;
};

export const REVIEW_STATUS_COLUMNS =
  "review_id,review_date,status,created_at,content_sha256,raw_chars,tactical_chars,readback_ok,drive_status,save_error";

/** これを過ぎても終わらなければ「まだ」と言い切る。 */
export const SAVE_DEADLINE_MS = 2 * 60 * 1000;

const SAVE_ERRORS: Record<string, string> = {
  different_note_exists: "保存した後に中身が変わったか、同じ日のノートが多すぎます。Mac のノートを確認してください",
  drive_check_failed: "同じ日のノートが Drive にあるか確かめられず、保存を待っています",
  readback_mismatch: "保存したノートの中身が受付と違います",
  save_failed: "Mac での保存に失敗しています",
};

export type ReviewStatusView = {
  state: "saved" | "saving" | "not_saved" | "saved_drive_waiting" | "saved_unverified" | "not_received";
  /** そのまま読み上げてよい1行 */
  line: string;
  retry_after_seconds: number | null;
};

export function describeReviewStatus(row: ReviewStatusRow | null, now: number): ReviewStatusView {
  if (!row) {
    return { state: "not_received", line: "受付の記録がありません。まだ保存されていません", retry_after_seconds: null };
  }
  const [, month, day] = row.review_date.split("-").map(Number);
  const head = `${month}/${day} のレビュー: 受付 OK`;
  const late = now - Date.parse(row.created_at) >= SAVE_DEADLINE_MS;
  if (row.status !== "delivered") {
    const reason = row.save_error ? SAVE_ERRORS[row.save_error] || SAVE_ERRORS.save_failed : null;
    if (reason || late) {
      return {
        state: "not_saved",
        line: `${head} → まだ保存されていません（${reason || "Mac が受け取っていません"}）`,
        retry_after_seconds: null,
      };
    }
    return { state: "saving", line: `${head} → Mac の保存を待っています`, retry_after_seconds: 20 };
  }
  if (!row.content_sha256 || row.readback_ok !== true) {
    return {
      state: "saved_unverified",
      line: `${head} → Mac 保存 OK（読み戻しの記録はありません）`,
      retry_after_seconds: null,
    };
  }
  const readback = `読み戻し一致（生ログ${row.raw_chars}字・戦術${row.tactical_chars}字）`;
  if (row.drive_status !== "ok") {
    return {
      state: "saved_drive_waiting",
      line: `${head} → Mac 保存 OK → Drive は${late ? "まだ上がっていません" : "確認中"} → ${readback}`,
      retry_after_seconds: late ? null : 20,
    };
  }
  return { state: "saved", line: `${head} → Mac 保存 OK → Drive OK → ${readback}`, retry_after_seconds: null };
}

export const DRIVE_STUCK_MS = 60 * 60 * 1000;

/** 保存から1時間たっても Drive に上がらず、まだ知らせていない物。 */
export function driveStuckRows<T extends { delivered_at: string | null; drive_alerted_at: string | null }>(
  rows: T[],
  now: number,
): T[] {
  return rows.filter((r) => r.delivered_at && !r.drive_alerted_at && now - Date.parse(r.delivered_at) >= DRIVE_STUCK_MS);
}
