import { test } from "node:test";
import assert from "node:assert/strict";
import { applyPending, cleanupBreakdown, type CleanupCard, type CleanupSnapshot } from "../lib/cleanupBulk.ts";
import { readAllPages } from "../lib/pages.ts";

// すべて架空
const card = (id: string, origin?: CleanupCard["origin"]) => ({ id, origin, title: "架空のやること" }) as CleanupCard;

test("内訳は出すカードから数える。合計は全体と一致し、マイナスは出ない", () => {
  const cards = [card("a", "318"), card("b", "313"), card("c", "313"), card("d", "recheck"), card("e")];
  const b = cleanupBreakdown(cards);
  assert.equal(b.reduce((n, x) => n + x.n, 0), cards.length);
  assert.ok(b.every((x) => x.n > 0));
  // AI側を外したあと、スター起票が1件も残らない形（以前は引き算でマイナスになった）
  assert.deepEqual(cleanupBreakdown([card("a", "318")]), [{ label: "318の判断依頼", n: 1 }]);
  assert.deepEqual(cleanupBreakdown([]), []);
});

test("反映待ちの判断を重ねたあとの件数が、札と一覧の件数になる", () => {
  const snap = { total: 9, cards: [card("a"), card("b")], actions: [] } as unknown as CleanupSnapshot;
  const rows = [{ id: 1, action: "close", target_id: "a", payload: { bulk: true } }];
  assert.deepEqual(applyPending(snap, rows, new Set()).cards.map((c) => c.id), ["b"]);
  assert.equal(applyPending(snap, rows, new Set(["1"])).cards.length, 2);
});

test("ページを最後まで読む（20件や100件で打ち切らない）", async () => {
  for (const total of [0, 38, 100, 238]) {
    const all = Array.from({ length: total }, (_, i) => i);
    const got = await readAllPages(async (from, to) => all.slice(from, to + 1));
    assert.deepEqual(got, all);
  }
});
