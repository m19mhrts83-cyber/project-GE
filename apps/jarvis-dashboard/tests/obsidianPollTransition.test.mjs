import assert from "node:assert/strict";
import test from "node:test";
import { pollTransition } from "../lib/obsidianPollTransition.ts";

test("no change records nothing", () => {
  assert.deepEqual(pollTransition("online", "online"), { action: "none" });
  assert.deepEqual(pollTransition("offline", "offline"), { action: "none" });
});

test("first online observation only initialises state", () => {
  assert.deepEqual(pollTransition("unknown", "online"), { action: "init" });
});

test("online/offline flips are recorded, never announced", () => {
  assert.deepEqual(pollTransition("online", "offline"), { action: "record", next: "offline" });
  assert.deepEqual(pollTransition("offline", "online"), { action: "record", next: "online" });
  assert.deepEqual(pollTransition("unknown", "offline"), { action: "record", next: "offline" });
  for (const r of [pollTransition("online", "offline"), pollTransition("offline", "online")]) {
    assert.equal("message" in r, false);
  }
});

test("monitor route no longer posts poll up/down messages", async () => {
  const { readFileSync } = await import("node:fs");
  const src = readFileSync(new URL("../app/api/obsidian-review/monitor/route.ts", import.meta.url), "utf8");
  assert.equal(src.includes("【障害】"), false);
  assert.equal(src.includes("【復旧】"), false);
  assert.equal(src.includes("【要確認】"), true); // Obsidian 固有の知らせは残る
});
