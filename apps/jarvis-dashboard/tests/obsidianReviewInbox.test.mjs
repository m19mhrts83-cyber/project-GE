import assert from "node:assert/strict";
import test from "node:test";
import {
  enqueueDailyReview,
  submitKeyMatches,
  validateDailyReview,
  validSavedReviewPaths,
  logReviewRejected,
  rejectedKeyReason,
} from "../lib/obsidianReviewInbox.ts";
import { describeReviewStatus, driveStuckRows, receiptOf } from "../lib/obsidianReviewStatus.ts";

const valid = {
  review_id: "872d91d4-84c8-4d5d-9b9b-0e8ef76a2be3",
  date: "2026-11-10",
  raw_log: "レビュー記録",
  tactical_review: "次の一手",
};

test("daily review requires a real date, UUID, and both text bodies", () => {
  assert.equal(validateDailyReview(valid).ok, true);
  assert.equal(validateDailyReview({ ...valid, date: "2026-02-30" }).ok, false);
  assert.equal(validateDailyReview({ ...valid, review_id: "not-a-uuid" }).ok, false);
  assert.equal(validateDailyReview({ ...valid, raw_log: " " }).ok, false);
  assert.equal(validateDailyReview({ ...valid, tactical_review: "" }).ok, false);
});

test("submit key uses constant-time equal-length comparison", () => {
  const previous = process.env.TEST_REVIEW_SUBMIT_KEY;
  process.env.TEST_REVIEW_SUBMIT_KEY = "test-secret-value";
  try {
    assert.equal(submitKeyMatches("test-secret-value", "TEST_REVIEW_SUBMIT_KEY"), true);
    assert.equal(submitKeyMatches("wrong-secret", "TEST_REVIEW_SUBMIT_KEY"), false);
    assert.equal(submitKeyMatches("", "TEST_REVIEW_SUBMIT_KEY"), false);
  } finally {
    if (previous === undefined) delete process.env.TEST_REVIEW_SUBMIT_KEY;
    else process.env.TEST_REVIEW_SUBMIT_KEY = previous;
  }
});

test("queue insert is idempotent and does not overwrite a duplicate review id", async () => {
  let inserted;
  const client = {
    from(table) {
      assert.equal(table, "obsidian_review_inbox");
      return {
        insert(row) {
          inserted = row;
          return {
            select() { return this; },
            async maybeSingle() { return { data: { review_id: row.review_id }, error: null }; },
          };
        },
      };
    },
  };
  assert.deepEqual(await enqueueDailyReview(client, { ...valid, date: valid.date }), {
    accepted: true,
    duplicate: false,
  });
  assert.equal(inserted.review_date, valid.date);
  assert.equal(inserted.raw_log, valid.raw_log);
  assert.equal(inserted.raw_chars, 6);
  assert.match(inserted.content_sha256, /^[0-9a-f]{64}$/);

  let existing = { review_date: valid.date, content_sha256: receiptOf(valid.raw_log, valid.tactical_review).content_sha256 };
  client.from = () => ({
    insert: () => ({
      select() { return this; },
      async maybeSingle() { return { data: null, error: { code: "23505" } }; },
    }),
    select() { return this; },
    eq() { return this; },
    async maybeSingle() { return { data: existing, error: null }; },
  });
  const retry = { accepted: true, duplicate: true };
  assert.deepEqual(await enqueueDailyReview(client, valid), retry);
  // 同じ番号で中身か日付が違う物は、黙って捨てずに断る
  await assert.rejects(enqueueDailyReview(client, { ...valid, raw_log: "別の記録" }), /review_id_conflict/);
  await assert.rejects(enqueueDailyReview(client, { ...valid, date: "2026-11-11" }), /review_id_conflict/);
  // 列を足す前の行にはハッシュが無い
  existing = { review_date: valid.date, content_sha256: null };
  assert.deepEqual(await enqueueDailyReview(client, valid), retry);
});


test("save receipts accept monthly notes and reject traversal, month mismatch, and invalid dates", () => {
  const root = "01_Journaling/★Journal/";
  assert.equal(validSavedReviewPaths(valid.review_id, [`${root}2026-11/2026-11-12.md`]), true);
  assert.equal(validSavedReviewPaths(valid.review_id, [`${root}2026-12/2026-12-01.md`]), true);
  for (const path of ["2026-11/2026-12-01.md", "2026-02/2026-02-30.md", "2026-11/../2026-11-12.md"]) {
    assert.equal(validSavedReviewPaths(valid.review_id, [root + path]), false);
  }
  const old = `${root}日次レビュー/2026-11-10_${valid.review_id.slice(0,8)}`;
  assert.equal(validSavedReviewPaths(valid.review_id, [`${old}_生ログ.md`, `${old}_戦術レビュー.md`]), true);
  assert.equal(validSavedReviewPaths(valid.review_id, ["../elsewhere", `${old}_戦術レビュー.md`]), false);
});

test("stuck pending alert fires once per newly stuck review and clears silently", async () => {
  const { stuckPendingAlert } = await import("../lib/obsidianReviewInbox.ts");
  const now = Date.parse("2026-11-30T12:00:00Z");
  const rows = [
    { review_id: "b6c5e342-0000-4000-8000-000000000000", created_at: "2026-11-24T10:23:35Z" },
    { review_id: "a35d74c8-0000-4000-8000-000000000000", created_at: "2026-11-19T10:50:35Z" },
    { review_id: "ffffffff-0000-4000-8000-000000000000", created_at: "2026-11-30T11:30:00Z" },
  ];
  const first = stuckPendingAlert(rows, null, now);
  assert.equal(first.notify, true);
  assert.equal(first.count, 2);
  assert.equal(first.ids, "a35d74c80000,b6c5e3420000");
  assert.equal(first.oldest, "2026-11-19T10:50:35Z");
  assert.equal(stuckPendingAlert(rows, first.ids, now).notify, false);
  const cleared = stuckPendingAlert([], first.ids, now);
  assert.equal(cleared.notify, false);
  assert.equal(cleared.ids, "");
});

test("saved path receipt accepts an owner-approved second note for the same day", () => {
  const id = "9b6a6b45-0000-4000-8000-000000000000";
  assert.equal(validSavedReviewPaths(id, ["01_Journaling/★Journal/2026-11/2026-11-19_2.md"]), true);
  assert.equal(validSavedReviewPaths(id, ["01_Journaling/★Journal/2026-11/2026-11-19_x.md"]), false);
});

test("receipt hash is the one the Mac computes, counted in characters", () => {
  // scripts/tests/test_obsidian_review_receipt.py と同じ値
  assert.deepEqual(receiptOf("生ログ😀\n", "戦術"), {
    content_sha256: "6c46bdbe3f5c4a50ab50cba64de779fafa7f09189f52183f370d490c736321f2",
    raw_chars: 5,
    tactical_chars: 2,
  });
  assert.notEqual(receiptOf("ab", "c").content_sha256, receiptOf("a", "bc").content_sha256);
});

test("status line never claims a save that is not confirmed", () => {
  const t0 = Date.parse("2099-12-31T00:00:00Z");
  const row = {
    review_id: valid.review_id, review_date: "2099-12-31", status: "pending", created_at: "2099-12-31T00:00:00Z",
    content_sha256: "a".repeat(64), raw_chars: 526, tactical_chars: 327, readback_ok: null, drive_status: null, save_error: null,
  };
  const at = (patch, seconds) => describeReviewStatus({ ...row, ...patch }, t0 + seconds * 1000);
  assert.equal(describeReviewStatus(null, t0).state, "not_received");
  assert.equal(at({}, 30).state, "saving");
  assert.equal(at({}, 30).retry_after_seconds, 20);
  assert.equal(at({}, 120).state, "not_saved");
  assert.match(at({}, 120).line, /まだ保存されていません/);
  assert.match(at({ save_error: "different_note_exists" }, 30).line, /まだ保存されていません（保存した後に/);
  const saved = { status: "delivered", readback_ok: true, drive_status: "pending" };
  assert.equal(at(saved, 30).state, "saved_drive_waiting");
  assert.match(at(saved, 300).line, /Mac 保存 OK → Drive はまだ上がっていません/);
  assert.deepEqual(at({ ...saved, drive_status: "ok" }, 30), {
    state: "saved",
    line: "12/31 のレビュー: 受付 OK → Mac 保存 OK → Drive OK → 読み戻し一致（生ログ526字・戦術327字）",
    retry_after_seconds: null,
  });
  assert.equal(at({ status: "delivered", content_sha256: null }, 300).state, "saved_unverified");
});

test("Drive alert waits one hour and fires once", () => {
  const now = Date.parse("2099-12-31T02:00:00Z");
  const rows = [
    { id: 1, delivered_at: "2099-12-31T00:59:00Z", drive_alerted_at: null },
    { id: 2, delivered_at: "2099-12-31T01:30:00Z", drive_alerted_at: null },
    { id: 3, delivered_at: "2099-12-31T00:00:00Z", drive_alerted_at: "2099-12-31T01:00:00Z" },
  ];
  assert.deepEqual(driveStuckRows(rows, now).map((r) => r.id), [1]);
});

test("a refused submission leaves the reason only", () => {
  const lines = [];
  const original = console.error;
  console.error = (...args) => lines.push(args.join(" "));
  try {
    logReviewRejected("mcp", rejectedKeyReason("Bearer secret-value"));
    logReviewRejected("mcp", rejectedKeyReason("Bearer "));
    logReviewRejected("submit", rejectedKeyReason(null));
  } finally {
    console.error = original;
  }
  assert.deepEqual(lines, [
    'obsidian_review_rejected {"via":"mcp","reason":"key_mismatch"}',
    'obsidian_review_rejected {"via":"mcp","reason":"key_missing"}',
    'obsidian_review_rejected {"via":"submit","reason":"key_missing"}',
  ]);
});
