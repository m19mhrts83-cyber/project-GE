import assert from "node:assert/strict";
import {
  adjustmentsToByMonth,
  mergeActionsIntoAdjustments,
} from "./mqCashflowManual";
import { bsDiffYen } from "./mqBs";
import { projectCashflowToMqBs } from "./mqCashflowProject";
import { buildMqCashflowMonthRows } from "./mqCashflow";
import type { MqCashflowMonthRow } from "./mqCashflow";

const months = Array.from({ length: 12 }, (_, i) => `2025-${String(i + 1).padStart(2, "0")}`);

const adj = adjustmentsToByMonth(
  [
    {
      business_line: "realestate",
      entity: "corporate",
      period_month: "2025-12-01",
      field_key: "tax_payment",
      amount_man: 30,
    },
    {
      business_line: "realestate",
      entity: "corporate",
      period_month: "2025-12-01",
      field_key: "interest_yearend",
      amount_man: 5,
    },
  ],
  "realestate",
  "corporate"
);
assert.equal(adj["2025-12"]?.tax_payment, 30);
assert.equal(adj["2025-12"]?.interest_yearend, 5);

const withAction = mergeActionsIntoAdjustments(
  adj,
  [
    {
      business_line: "realestate",
      entity: "corporate",
      period_month: "2025-08-01",
      action_kind: "officer",
      amount_man: 50,
      is_active: true,
    },
  ],
  "realestate",
  "corporate"
);
assert.equal(withAction["2025-08"]?.action_inflow, 50);

const rows = buildMqCashflowMonthRows({
  year: 2025,
  months,
  line: "realestate",
  entity: "corporate",
  cashBeginMan: 10,
  loanMonthlyPaymentMan: null,
  txns: [],
  maps: [],
  adjustmentsByMonth: withAction,
});

assert.equal(rows[0]?.cashBeginMan, 10);
assert.equal(rows[7]?.actionInflowMan, 50);
assert.equal(rows[11]?.taxPaymentMan, 30);
assert.equal(rows[11]?.interestYearendMan, 5);
assert(rows[7]!.cashEndMan! > rows[6]!.cashEndMan!, "action lifts later cash");
assert(rows[11]!.cashEndMan! < rows[10]!.cashEndMan!, "dec tax/interest reduce cash");

const project = projectCashflowToMqBs({
  year: 2025,
  rows,
  settings: {
    businessLine: "realestate",
    entity: "corporate",
    originMonth: "2025-01",
    initialCashMan: 10,
    taxAccrualMonth: "december",
    note: null,
  },
});
assert.equal(project.computed.equationOk, true);
assert.equal(project.annual.cash_in, 50);
assert.equal(project.loanExcludedFromG, true);
// 月次 BS の締めが無い年は、資本や利益を作らない
assert.equal(project.bs.capital, null);
assert.equal(project.bs.retained_earnings, null);
assert.equal(project.bs.current_profit, null);
assert.equal(project.nonCashIncluded, false);

// 締めがあれば、それをそのまま使い、F に利息と償却が入る（手入力の利息5は二重に入れない）
const closing = {
  asOf: "2025-12-31",
  bs: {
    cash: 25, receivables: 0, inventory: 0, fixed_assets: 100,
    liabilities_st: 5, liabilities_lt: 90, capital: 10,
    retained_earnings: 15, current_profit: 5,
  },
  interestMan: 6,
  depreciationMan: 4,
};
const closed = projectCashflowToMqBs({ year: 2025, rows, settings: null, monthly: closing });
assert.equal(closed.computed.f, project.computed.f - 5 + 6 + 4);
assert.equal(closed.bs.retained_earnings, 15);
assert.equal(closed.bs.current_profit, 5);
assert.equal(bsDiffYen(closed.bs), 0);

// ローン元本は F/G に入れない
const withLoan: MqCashflowMonthRow[] = rows.map((r, i) =>
  i === 0 ? { ...r, loanRepaymentMan: 20, netCashFlowMan: (r.netCashFlowMan ?? 0) - 20 } : r
);
const p2 = projectCashflowToMqBs({
  year: 2025,
  rows: withLoan,
  settings: null,
});
assert.equal(p2.loanRepaymentMan, 20);
assert.equal(p2.computed.g, project.computed.g);

console.log("mqCashflowProject.selftest: ok");
