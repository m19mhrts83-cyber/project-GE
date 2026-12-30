import assert from "node:assert/strict";
import test from "node:test";
import { validateReadRequest } from "../lib/obsidianReviewAgent.ts";

const source_path = "01_Journaling/★Journal/2099-12/2099-12-31.md";

test("excerpt request passes the paging offset and defaults to the start", () => {
  const first = validateReadRequest({ type: "excerpt", source_path, heading: "生ログ" });
  assert.deepEqual(first.ok && first.payload, { source_path, heading: "生ログ", offset: 0 });
  const next = validateReadRequest({ type: "excerpt", source_path, offset: 8000 });
  assert.equal(next.ok && next.payload.offset, 8000);
});

test("excerpt request rejects a bad offset or a path outside the allowlist", () => {
  for (const offset of [-1, 1.5, "abc", 3_000_000]) {
    assert.equal(validateReadRequest({ type: "excerpt", source_path, offset }).ok, false);
  }
  assert.equal(validateReadRequest({ type: "excerpt", source_path: "02_Clippings/a.md" }).ok, false);
});
