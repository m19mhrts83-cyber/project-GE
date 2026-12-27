/** 変動10年に回せる額の試験。口座・額はすべて架空 */
import assert from "node:assert/strict";
import {
  categoryCode,
  computeJgbFloat10,
  isLivingExpense,
  jgbFloat10Row,
  livingMonthlyAverage,
  livingWindow,
  type JgbFloat10Config,
} from "./jgbFloat10";

const now = new Date("2026-12-27T03:00:00Z");
const cfg = (over: Partial<JgbFloat10Config> = {}): JgbFloat10Config => ({
  deposit_account_ids: ["a", "b"],
  living_months: 6,
  horizon_months: 12,
  stale_days: 45,
  planned_outflows_status: "complete",
  planned_outflows: [],
  ...over,
});
const bal = (id: string, balanceJpy: number | null, asOf: string | null = "2026-12-21") => ({
  id,
  label: `口座${id}`,
  balanceJpy,
  asOf,
});

// ---- 科目の仕分け（事業 19・AI 21・A/B/H/J/E/G は生活に入れない）
assert.equal(categoryCode("β.19F.賃貸経営(個人事業)"), "19F");
assert.equal(categoryCode("α.B.C.投資"), "B");
assert.equal(categoryCode("β.2C.食費"), "2C");
const tx = (category: string, expense_jpy: number, txn_date = "2026-05-10", extra = {}) => ({
  txn_date,
  category,
  expense_jpy,
  method: "payment",
  aggregation: "常に集計に含める",
  ...extra,
});
assert.equal(isLivingExpense(tx("β.2C.食費", 1000)), true);
assert.equal(isLivingExpense(tx("δ.19F.賃貸経営", 1000)), false);
assert.equal(isLivingExpense(tx("δ.21F.AIリスキリング", 1000)), false);
assert.equal(isLivingExpense(tx("α.B.C.投資", 1000)), false);
assert.equal(isLivingExpense(tx("β.A.C.会社費用", 1000)), false);
assert.equal(isLivingExpense(tx("β.2C.食費", 1000, "2026-05-10", { aggregation: "集計に含めない" })), false);
assert.equal(isLivingExpense(tx("β.2C.食費", 1000, "2026-05-10", { method: "transfer" })), false);
assert.equal(isLivingExpense(tx("β.2C.食費", 0)), false);

// ---- 生活費の月平均（基準月の前月から12か月）
assert.deepEqual(livingWindow("2026-12", 12), { from: "2025-12", to: "2026-11" });
const txns = [
  tx("β.2C.食費", 120_000, "2025-12-01"),
  tx("β.2C.食費", 240_000, "2026-11-30"),
  tx("β.2C.食費", 999_999, "2026-12-01"), // 基準月は入れない
  tx("β.2C.食費", 999_999, "2025-11-30"), // 窓の外
  tx("δ.19F.賃貸経営", 500_000, "2026-03-01"),
];
assert.equal(livingMonthlyAverage(txns, "2026-12", 12), 30_000);
assert.equal(livingMonthlyAverage([], "2026-12", 12), null);

// ---- 式: 預金 − 生活費6か月 − 12か月の支払い。0 以下は 0
{
  const r = computeJgbFloat10({
    config: cfg({ planned_outflows: [{ month: "2027-04", label: "x", kind: "頭金", status: "確定", amount_jpy: 100_000 }] }),
    balances: [bal("a", 1_000_000), bal("b", 500_000)],
    livingMonthlyJpy: 100_000,
    asOfMonth: "2026-12",
    now,
  });
  assert.equal(r.depositJpy, 1_500_000);
  assert.equal(r.livingJpy, 600_000);
  assert.equal(r.plannedJpy, 100_000);
  assert.equal(r.rawJpy, 800_000);
  assert.equal(r.amountJpy, 800_000);
  assert.equal(r.complete, true);
  assert.equal(r.upperBound, false);
}
// 12か月より先・過去の月の支払いは引かない
{
  const r = computeJgbFloat10({
    config: cfg({
      planned_outflows: [
        { month: "2026-11", label: "過去", kind: "返済", status: "確定", amount_jpy: 1_000_000 },
        { month: "2027-11", label: "12か月目", kind: "返済", status: "確定", amount_jpy: 10_000 },
        { month: "2027-12", label: "13か月目", kind: "返済", status: "確定", amount_jpy: 1_000_000 },
      ],
    }),
    balances: [bal("a", 1_000_000), bal("b", 0)],
    livingMonthlyJpy: 100_000,
    asOfMonth: "2026-12",
    now,
  });
  assert.equal(r.plannedJpy, 10_000);
  assert.equal(r.plannedCount, 1);
}
// 式が負なら 0 円。支払い予定が未入力の間は「未確認の項目あり」
{
  const r = computeJgbFloat10({
    config: cfg({ planned_outflows_status: "unconfirmed" }),
    balances: [bal("a", 100_000), bal("b", 100_000)],
    livingMonthlyJpy: 100_000,
    asOfMonth: "2026-12",
    now,
  });
  assert.equal(r.rawJpy, -400_000);
  assert.equal(r.amountJpy, 0);
  assert.equal(r.complete, false);
  assert.equal(r.upperBound, false);
  assert.ok(r.unconfirmed.some((u) => /未入力/.test(u)));
  const row = jgbFloat10Row(r);
  assert.equal(row.amountJpy, 0);
  assert.equal(row.countsTowardTotal, false);
  assert.match(row.hint ?? "", /未確認の項目あり/);
}
// 式が正で未確認が残る時は「最大」（上限）
{
  const r = computeJgbFloat10({
    config: cfg({ planned_outflows_status: "unconfirmed" }),
    balances: [bal("a", 5_000_000), bal("b", 0)],
    livingMonthlyJpy: 100_000,
    asOfMonth: "2026-12",
    now,
  });
  assert.equal(r.amountJpy, 4_400_000);
  assert.equal(r.upperBound, true);
  assert.match(jgbFloat10Row(r).hint ?? "", /最大/);
}
// 古い残高・取れていない口座は未確認。取れていない口座があれば額は出さない（null）
{
  const stale = computeJgbFloat10({
    config: cfg(),
    balances: [bal("a", 1_000_000, "2026-10-26"), bal("b", 0)],
    livingMonthlyJpy: 10_000,
    asOfMonth: "2026-12",
    now,
  });
  assert.equal(stale.accounts[0]!.stale, true);
  assert.ok(stale.unconfirmed.some((u) => /古い/.test(u)));
  assert.ok(stale.amountJpy != null);
  const missing = computeJgbFloat10({
    config: cfg(),
    balances: [bal("a", 1_000_000)],
    livingMonthlyJpy: 10_000,
    asOfMonth: "2026-12",
    now,
  });
  assert.equal(missing.amountJpy, null);
  assert.ok(missing.unconfirmed.some((u) => /取れていない/.test(u)));
}
// 生活費が出せない時も 0 にしない
{
  const r = computeJgbFloat10({
    config: cfg(),
    balances: [bal("a", 1_000_000), bal("b", 0)],
    livingMonthlyJpy: null,
    asOfMonth: "2026-12",
    now,
  });
  assert.equal(r.amountJpy, null);
}
// 設定が読めない時は「未確認」の行（0円ではない）
{
  const row = jgbFloat10Row(null);
  assert.equal(row.amountJpy, null);
  assert.match(row.hint ?? "", /未確認/);
  assert.match(row.hint ?? "", /0円ではありません/);
}

console.log("jgbFloat10.selftest: ok");
