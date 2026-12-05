/**
 * Run: npx tsx lib/reLoanConsults.selftest.ts
 */
import { isNextActionOverdue, parseLoanConsultInput } from "./reLoanConsults";

function assert(cond: unknown, msg: string): asserts cond {
  if (!cond) throw new Error(msg);
}

const r = parseLoanConsultInput({
  status: "条件提示",
  channel: "",
  consulted_on: "2030-01-15",
  ask_amount_jpy: "1234567",
  next_action: " 架空の次の一手 ",
  offered_terms_json: { fee: "架空", ltv: "" },
  id: "x",
  deal_id: "x",
  created_by: "x",
});
assert(r.ok, "valid input");
assert(r.values.ask_amount_jpy === 1234567 && r.values.channel === null, "number / blank enum");
assert(r.values.next_action === "架空の次の一手", "trim");
assert(JSON.stringify(r.values.offered_terms_json) === '{"fee":"架空"}', "blank terms dropped");
assert(!("id" in r.values) && !("deal_id" in r.values) && !("created_by" in r.values), "protected keys");
assert(!("reason" in r.values), "partial update keeps other columns");

for (const bad of [
  null,
  { status: "x" },
  { status: "" },
  { consulted_on: "1/15" },
  { response_on: "2030-02-30" },
  { ask_amount_jpy: -1 },
  { offered_term_months: 1.5 },
  { offered_terms_json: [] },
]) {
  assert(!parseLoanConsultInput(bad).ok, `rejected: ${JSON.stringify(bad)}`);
}

const today = "2030-01-15";
assert(isNextActionOverdue({ status: "打診中", next_action_due: "2030-01-14" }, today), "overdue");
assert(!isNextActionOverdue({ status: "打診中", next_action_due: today }, today), "due today");
assert(!isNextActionOverdue({ status: "取下げ", next_action_due: "2030-01-01" }, today), "withdrawn");
assert(!isNextActionOverdue({ status: "打診中", next_action_due: null }, today), "no due");

console.log("reLoanConsults selftest OK");
