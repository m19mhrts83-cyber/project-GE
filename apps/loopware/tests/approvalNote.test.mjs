import { test } from "node:test";
import assert from "node:assert/strict";
import { approvalNote } from "../lib/approvalNote.ts";

test("返信欄: 「まだ送っていません」と言うのは承認待ちの時だけ。ほかは送るボタンも止める", () => {
  assert.deepEqual(approvalNote({ version: 2, state: "waiting" }), { text: "v2（承認待ち）。まだ送っていません。", locked: false });
  for (const state of ["pressed", "sending", "unknown", "知らない状態", ""]) {
    const n = approvalNote({ version: 2, state });
    assert.equal(n.locked, true, state);
    assert.doesNotMatch(n.text, /まだ送っていません/);
    assert.match(n.text, /送らないで|送り直さないで/);
  }
  assert.match(approvalNote({ version: 0, state: "unknown" }).text, /^この返信 は、送れたか確かめられていません/);
});
