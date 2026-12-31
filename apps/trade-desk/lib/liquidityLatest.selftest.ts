/** 口座ごとの最新の残高（liquidity_latest）の読み方の試験。口座・額はすべて架空 */
import assert from "node:assert/strict";
import {
  asOfLabel,
  freshnessNote,
  legacyLatest,
  liquidityStamp,
  loadLiquidityLatest,
  normalizeViewRow,
  summarizeLiquidity,
  summaryNote,
  type LiquidityLatestRow,
} from "./liquidityLatest";

const row = (over: Partial<LiquidityLatestRow>): LiquidityLatestRow => ({
  account_id: "a", name: "架空A", kind: "bank", sort_order: 10, count_in_assets: true,
  as_of: "2026-12-31", balance_jpy: 1000, source: "zaim", source_fetched_at: "2026-12-30T10:00:00+09:00",
  freshness: "fresh", ...over,
});

// 「◯/◯ 時点」: 取れた時刻があればその日（日本時間）、無ければ記録の日
assert.equal(asOfLabel(row({})), "12/30 時点");
assert.equal(asOfLabel(row({ source_fetched_at: null })), "12/31 時点");
assert.equal(asOfLabel(row({ source_fetched_at: "2026-12-29T16:00:00Z" })), "12/30 時点"); // UTC 16:00 = 日本の翌日1:00
assert.equal(asOfLabel(row({ source_fetched_at: null, as_of: null })), null);

// 古さ・未決の添え書き
assert.equal(freshnessNote(row({ freshness: "stale" })), "古い");
assert.equal(freshnessNote(row({ freshness: "unknown" })), "取れた時刻不明");
assert.equal(freshnessNote(row({ count_in_assets: null })), "未決・合計の外");
assert.equal(freshnessNote(row({ freshness: "stale", count_in_assets: false })), "古い・合計の外");
assert.equal(freshnessNote(row({ freshness: "stale" }), false), null); // view が無い間は今までの見え方
assert.equal(liquidityStamp(row({ freshness: "stale", source_fetched_at: "2026-12-09T10:00:00+09:00" })), "12/9 時点（古い）");
assert.equal(liquidityStamp(row({ freshness: "legacy", source_fetched_at: null }), false), "12/31 時点");

// 合計は count_in_assets が true だけ。未決は別に数える
const rows = [
  row({ account_id: "a", balance_jpy: 1000 }),
  row({ account_id: "b", balance_jpy: 500, freshness: "stale" }),
  row({ account_id: "c", balance_jpy: 700, freshness: "unknown" }),
  row({ account_id: "d", balance_jpy: 9999, count_in_assets: false }),
  row({ account_id: "e", balance_jpy: 8888, count_in_assets: null }),
  row({ account_id: "f", balance_jpy: null, freshness: "none" }),
];
const s = summarizeLiquidity(rows);
assert.deepEqual(s, { totalJpy: 2200, countedN: 3, staleN: 1, unknownTimeN: 1, undecidedN: 1 });
assert.equal(summaryNote(s), "うち古い・時刻不明の残高 2 口座／未決 1 口座（合計の外）");
assert.equal(summaryNote(summarizeLiquidity([row({})])), null);
assert.equal(summaryNote(s, false), null);

// view の行の整え方（数値が文字で来ても読む・壊れた行は捨てる）
const n = normalizeViewRow({ account_id: "x", name: "架空X", balance_jpy: "1234.5", count_in_assets: null, freshness: "stale" as never });
assert.equal(n?.balance_jpy, 1234.5);
assert.equal(n?.count_in_assets, null);
assert.equal(normalizeViewRow({ name: "id なし" }), null);
assert.equal(normalizeViewRow({ account_id: "y", freshness: "変な値" as never })?.freshness, "unknown");

// 従来の形への切り替え: 口座ごとに最新1行・行が無い口座は none・合計に入れる(true)
const legacy = legacyLatest(
  [{ id: "a", name: "架空A", kind: "bank", sort_order: 1 }, { id: "b", name: "架空B", kind: "bank", sort_order: 2 }],
  [{ account_id: "a", as_of: "2026-12-31", balance_jpy: 100 }, { account_id: "a", as_of: "2026-12-01", balance_jpy: 1 }]
);
assert.deepEqual(legacy.map((r) => [r.account_id, r.balance_jpy, r.freshness, r.count_in_assets]), [["a", 100, "legacy", true], ["b", null, "none", true]]);

// view があれば view、無い・エラーなら従来
type Res = { data: unknown; error: { message: string } | null };
const fake = (view: Res) => ({
  from(t: string) {
    const chain = {
      select: () => chain, eq: () => chain, order: () => chain, limit: () => chain,
      then: (ok: (v: Res) => unknown) =>
        ok(t === "liquidity_latest" ? view
          : t === "liquidity_accounts" ? { data: [{ id: "a", name: "架空A", kind: "bank", sort_order: 1 }], error: null }
          : { data: [{ account_id: "a", as_of: "2026-12-31", balance_jpy: 100, source: "zaim" }], error: null }),
    };
    return chain;
  },
});
(async () => {
  const ok = await loadLiquidityLatest(fake({ data: [{ account_id: "a", name: "架空A", kind: "bank", sort_order: 1, count_in_assets: true, as_of: "2026-12-31", balance_jpy: 5, freshness: "fresh" }], error: null }));
  assert.equal(ok.fromView, true);
  assert.equal(ok.rows[0].balance_jpy, 5);
  const missing = await loadLiquidityLatest(fake({ data: null, error: { message: 'relation "liquidity_latest" does not exist' } }));
  assert.equal(missing.fromView, false);
  assert.equal(missing.rows[0].freshness, "legacy");
  const empty = await loadLiquidityLatest(fake({ data: [], error: null }));
  assert.equal(empty.fromView, false); // 空の view は信じない（従来の読み方に戻す）
  console.log("liquidityLatest.selftest OK");
})();
