import assert from "node:assert/strict";
import { isPaperSnapshot, withoutPaperSnapshots } from "./paperSnapshots";

const rows = [
  { account_id: "tachibana_trade", source: "trade_risk_state", value_jpy: 98771 },
  { account_id: "tachibana_trade", source: "tachibana_api", value_jpy: 5 },
  { account_id: "sbi_index", source: "trade_risk_state", value_jpy: 1 },
  { account_id: "sbi_index", source: "manual", value_jpy: 2 },
];
assert.equal(isPaperSnapshot(rows[0]), true);
assert.deepEqual(withoutPaperSnapshots(rows).map((r) => r.value_jpy), [5, 1, 2]);
assert.deepEqual(withoutPaperSnapshots(null), []);
console.log("paperSnapshots.selftest OK");
