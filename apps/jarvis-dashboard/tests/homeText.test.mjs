import test from "node:test";
import assert from "node:assert/strict";
import { humanizeWatchSummary } from "../lib/homeText.ts";

test("none は出さず、ready などは日本語にする", () => {
  assert.equal(
    humanizeWatchSummary("開催 2026-12-26 / 期限 2026-12-28 / 残り7日 / 活動=ready / 成果=none"),
    "開催 2026-12-26 / 期限 2026-12-28 / 残り7日 / 活動報告は準備済",
  );
  assert.equal(
    humanizeWatchSummary("残り3日 / 活動=none / 成果=none"),
    "残り3日",
  );
  assert.equal(
    humanizeWatchSummary("残り3日 / 活動=posted / 成果=draft"),
    "残り3日 / 活動報告は投稿済 / 成果報告は下書き中",
  );
});

test("知らない値と空は触らない", () => {
  assert.equal(humanizeWatchSummary("活動=foo"), "活動=foo");
  assert.equal(humanizeWatchSummary(null), "");
  assert.equal(humanizeWatchSummary("ふつうの文"), "ふつうの文");
});
