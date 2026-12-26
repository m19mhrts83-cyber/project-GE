import { test } from "node:test";
import assert from "node:assert/strict";
import { VOICE_BATCH_MAX, VOICE_VERDICT, fillRest, isVoiceVerdict, orderForReview, parseBatch, picksSummary, sourceLabel } from "../lib/voiceCorrections.ts";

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

test("mark only: confirmed but flagged as a real word (never auto-replaced)", () => {
  assert.deepEqual([VOICE_VERDICT.mark.action, VOICE_VERDICT.mark.status, VOICE_VERDICT.mark.realWord], ["accept", "confirmed", true]);
  assert.equal(VOICE_VERDICT.yes.realWord, undefined);
});

test("batch picks: fill only the unanswered rows, then summarize", () => {
  const picks = fillRest({ 2: "no" }, [1, 2, 3], "yes");
  assert.deepEqual(picks, { 1: "yes", 2: "no", 3: "yes" });
  assert.deepEqual(picksSummary(picks), { n: 3, text: "3件を確定（そう 2・違う 1）" });
  assert.equal(picksSummary({}).n, 0);
  assert.equal(picksSummary({ 1: undefined }).n, 0);
});

test("batch input: reject the whole batch when any row is bad", () => {
  assert.deepEqual(parseBatch([{ id: 1, verdict: "yes" }, { id: 2, verdict: "mark" }]), [{ id: 1, verdict: "yes" }, { id: 2, verdict: "mark" }]);
  for (const bad of [null, [], [{ id: 0, verdict: "yes" }], [{ id: 1, verdict: "later" }], [{ id: 1, verdict: "delete" }], [{ id: 1, verdict: "yes" }, { id: 1, verdict: "no" }], [null], Array.from({ length: VOICE_BATCH_MAX + 1 }, (_, i) => ({ id: i + 1, verdict: "yes" }))])
    assert.equal(parseBatch(bad), null);
});
