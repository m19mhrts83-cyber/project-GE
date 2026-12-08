import { test } from "node:test";
import assert from "node:assert/strict";
import { VOICE_VERDICT, isVoiceVerdict, orderForReview, sourceLabel } from "../lib/voiceCorrections.ts";

test("verdicts map to contract actions and statuses", () => {
  assert.deepEqual([VOICE_VERDICT.yes.action, VOICE_VERDICT.yes.status], ["accept", "confirmed"]);
  assert.deepEqual([VOICE_VERDICT.no.action, VOICE_VERDICT.no.status], ["reject", "rejected"]);
  assert.deepEqual([VOICE_VERDICT.later.action, VOICE_VERDICT.later.status], ["snoozed", null]);
  assert.equal(isVoiceVerdict("yes"), true);
  assert.equal(isVoiceVerdict("delete"), false);
});

test("review order: hits desc, then oldest first", () => {
  const rows = [
    { id: 1, wrong_text: "a", correct_text: "b", kind: "tool", status: "proposed", hits: 0, first_seen: "2026-11-01" },
    { id: 2, wrong_text: "c", correct_text: "d", kind: "tool", status: "proposed", hits: 3, first_seen: "2026-12-01" },
    { id: 3, wrong_text: "e", correct_text: "f", kind: "tool", status: "proposed", hits: 0, first_seen: "2026-10-01" },
  ];
  assert.deepEqual(orderForReview(rows).map((r) => r.id), [2, 3, 1]);
});

test("source label hides session ids and paths", () => {
  assert.equal(sourceLabel("session:abcd1234"), "会話からの推定");
  assert.equal(sourceLabel("bot001/MEMORY.md (2026-12-04)"), "ボットの記憶");
  assert.equal(sourceLabel(null), "—");
});
