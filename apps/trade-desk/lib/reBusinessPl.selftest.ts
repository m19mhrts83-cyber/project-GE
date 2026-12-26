import assert from "node:assert/strict";
import {
  afterTax,
  balanceEquity,
  cashFlowBridge,
  debtPaybackYears,
  depreciationForYear,
  equityRatio,
  pretaxProfit,
  roiOnCapital,
  straightLineDepMan,
  taxOnPretax,
} from "./reBusinessPlMath";

// 手計算: 収入100 − 経費30 − 償却20 − 利息10 = 税前40 → 税8 → 税後32
// CF = 32 + 20 + 8 − 0 − 25 = 35
{
  const pretax = pretaxProfit(100, 30, 20, 10);
  assert.equal(pretax.man, 40);
  const tax = taxOnPretax(40, 0.2);
  assert.equal(tax.man, 8);
  const after = afterTax(40, 8);
  assert.equal(after.man, 32);
  const cf = cashFlowBridge({
    afterTax: 32,
    depreciation: 20,
    tax: 8,
    taxPaid: 0,
    principal: 25,
  });
  assert.equal(cf.man, 35);
}

// 赤字の税金は0
{
  assert.equal(taxOnPretax(-10, 0.2).man, 0);
}

// 定額償却
{
  // 4700万 / 47年 = 100万/年
  assert.equal(straightLineDepMan(47_000_000, 47), 100);
}

// 指標
{
  assert.equal(equityRatio(30, 100), 0.3);
  assert.equal(debtPaybackYears(200, 40), 5);
}

// 差額で利益剰余金を作らない
{
  const unknown = balanceEquity({ totalAssets: 100, totalLiab: 70, capital: 10, retained: null });
  assert.equal(unknown.retained.man, null);
  assert.equal(unknown.equity.man, 30);
  assert.equal(unknown.diffMan, null);
  const known = balanceEquity({ totalAssets: 100, totalLiab: 70, capital: 10, retained: 15 });
  assert.equal(known.diffMan, 5);
  assert.equal(known.balanced, false);
}

// ROI は資本金で割る
assert.equal(roiOnCapital(5, 50), 0.1);

// 償却は買った月から月割り。PL の合計だけ BS の簿価が減る
{
  const book = { bookYen: 12_000_000, annualYen: 1_200_000, base: "2025-10-15" };
  const y1 = depreciationForYear({ ...book, year: 2025 });
  const y2 = depreciationForYear({ ...book, year: 2026 });
  assert.equal(y1.depMan, 30);
  assert.equal(y1.netMan, 1170);
  assert.equal(y2.depMan, 120);
  assert.equal(y2.netMan, 1050);
  const net = depreciationForYear({ ...book, base: "2025-05-31", bookIsNet: true, year: 2025 });
  assert.equal(net.depMan, 70);
}

console.log("reBusinessPl.selftest: ok");
