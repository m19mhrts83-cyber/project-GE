/** 月次BS保存の試験。数字はすべて架空 */
import assert from "node:assert/strict";
import { linesHash, planInserts, snapshotRowsFromModel } from "./mqMonthlyBsSave";
import type { MonthlyBsModel } from "./mqMonthlyBs";

const lines = { cash: 100, receivables: 0, building: 500 } as never;
const col = (month: string, cash: number, extra: Record<string, unknown> = {}) => ({
  month,
  asOf: `${month}-28`,
  partial: false,
  lines: { ...(lines as object), cash },
  totalAssets: cash + 500,
  totalLiabilities: 400,
  totalEquity: 100 + cash,
  diff: 0,
  pl: {},
  principalPaid: 0,
  estimated: ["cash"],
  notes: [{ fields: ["cash"], why: "推定", need: "通帳" }],
  ...extra,
});
const unit = (u: string, cols: unknown[]) => ({ unit: u, label: u, opening: {}, columns: cols, landReference: {} });
const model = (cashJan: number, through = "2026-12-20"): MonthlyBsModel =>
  ({
    dataThrough: through,
    corporateAnnualDepYen: null,
    units: {
      corporate: unit("corporate", [col("2026-01", cashJan), col("2026-02", 200)]),
      personal_re: unit("personal_re", [col("2026-01", 50)]),
      personal_ai: unit("personal_ai", [col("2026-01", 0)]),
    },
  }) as unknown as MonthlyBsModel;

const rows1 = snapshotRowsFromModel(model(100));
assert.equal(rows1.length, 4);
assert.ok(rows1.every((r) => r.data_through === "2026-12-20" && r.lines_hash.length === 32));

// 初回は全部が版1
const first = planInserts(rows1, []);
assert.equal(first.inserts.length, 4);
assert.ok(first.inserts.every((r) => r.revision === 1));

// 同じ中身なら入れない。取込の基準日が変わっただけでも入れない
const saved = first.inserts.map((r) => ({ unit: r.unit, as_of_month: r.as_of_month, revision: r.revision, lines_hash: r.lines_hash }));
const same = planInserts(snapshotRowsFromModel(model(100, "2027-01-10")), saved);
assert.equal(same.inserts.length, 0);
assert.equal(same.unchanged, 4);

// 1か所だけ変わったら、その月だけ次の版
const changed = planInserts(snapshotRowsFromModel(model(150)), saved);
assert.equal(changed.inserts.length, 1);
assert.equal(changed.inserts[0]!.unit, "corporate");
assert.equal(changed.inserts[0]!.as_of_month, "2026-01");
assert.equal(changed.inserts[0]!.revision, 2);

// 推定の理由が変わっても新しい版（理由も保存の中身）
const a = linesHash({ lines: { cash: 1 }, total_assets: 1, total_liabilities: 0, total_equity: 1, diff_jpy: 0, estimated_fields: [], notes: [], partial: false });
const b = linesHash({ lines: { cash: 1 }, total_assets: 1, total_liabilities: 0, total_equity: 1, diff_jpy: 0, estimated_fields: [], notes: [{ fields: [], why: "x", need: "y" }], partial: false });
assert.notEqual(a, b);
// キーの順が違っても同じ指紋
const c = linesHash({ lines: { b: 2, a: 1 }, total_assets: 1, total_liabilities: 0, total_equity: 1, diff_jpy: 0, estimated_fields: ["y", "x"], notes: [], partial: false });
const d = linesHash({ lines: { a: 1, b: 2 }, total_assets: 1, total_liabilities: 0, total_equity: 1, diff_jpy: 0, estimated_fields: ["x", "y"], notes: [], partial: false });
assert.equal(c, d);

console.log("mqMonthlyBsSave.selftest: ok");
