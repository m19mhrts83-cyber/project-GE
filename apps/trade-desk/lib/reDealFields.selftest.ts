/**
 * Run: npx tsx lib/reDealFields.selftest.ts
 */
import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import {
  LOAN_CLAUSE_FIELDS,
  PIPELINE_FIELDS,
  PRE_OFFER_FIELDS,
  fieldLabel,
  isCheckPending,
  CLOSING_COST_PARTS,
  closingCosts,
  loanClauseState,
  missingLoanClause,
  parseFieldPatch,
  pendingChecksByDue,
  yieldAfterRepairCheck,
  type FieldValueRow,
} from "./reDealFields";

function assert(cond: unknown, msg: string): asserts cond {
  if (!cond) throw new Error(msg);
}

// --- 一覧: 重複なし・表示名あり・YAML 正本と一致 ---
const ids = PIPELINE_FIELDS.map((f) => f.id);
assert(new Set(ids).size === ids.length, "field_id の重複");
assert(PIPELINE_FIELDS.every((f) => f.label && /^[a-z][a-z0-9_]*$/.test(f.id)), "id 形式・表示名");
assert(!ids.some((id) => id.endsWith("__check")), "__check 行は使わない");

const yamlPath = resolve(__dirname, "../../../config/kurashift_re_research_fields.yaml");
const yaml = readFileSync(yamlPath, "utf-8");
const yamlGrouped = new Map<string, string>();
for (const block of yaml.split(/\n\s*- id: /).slice(1)) {
  const id = block.split("\n")[0].trim();
  const g = block.match(/\n    group: ([A-D])\s*(?:\n|$)/);
  if (g) yamlGrouped.set(id, g[1]);
}
for (const f of PIPELINE_FIELDS) {
  assert(yamlGrouped.get(f.id) === f.group, `YAML に ${f.id}（group ${f.group}）がない`);
}
assert(yamlGrouped.size === PIPELINE_FIELDS.length, "YAML の group 付きの行が TS の一覧と数が違う");

// 手付解除は文言と確かめた日を分ける。ローン特約は4つ
assert(PIPELINE_FIELDS.find((f) => f.id === "deposit_release_terms")?.valueType === "text", "手付解除は文言");
assert(PIPELINE_FIELDS.find((f) => f.id === "deposit_release_checked_on")?.valueType === "date", "確かめた日");
assert(LOAN_CLAUSE_FIELDS.length === 4 && LOAN_CLAUSE_FIELDS.every((id) => ids.includes(id)), "ローン特約4つ");
assert(
  JSON.stringify(PRE_OFFER_FIELDS) ===
    JSON.stringify([
      "rent_basis_man",
      "offer_plan_man",
      "offer_cap_man",
      "repair_quote_nego_man",
      "repair_cost_real_man",
      "yield_after_repair_pct",
    ]),
  "⑥前の4つ"
);
assert(fieldLabel("sewer").includes("下水") && fieldLabel("unknown_x") === "unknown_x", "表示名");

// --- 確認待ちと check_due の近い順 ---
const row = (o: Partial<FieldValueRow> & { field_id: string }): FieldValueRow => ({
  value_text: null,
  value_number: null,
  ...o,
});
const rows = [
  row({ field_id: "road_access", check_owner: "担当A", check_due: "2030-01-20" }),
  row({ field_id: "sewer", check_owner: "担当B", check_due: "2030-01-10" }),
  row({ field_id: "exit_plan", check_owner: "担当C" }),
  row({ field_id: "buyer_entity", check_due: "2030-01-10" }),
  // 確かめ済みは担当・日が残っていても待ちに出ない
  row({ field_id: "funds_purchase_ok", value_text: "足りる", check_owner: "担当A", check_due: "2030-01-01", status: "verified", verified_at: "2030-01-02T00:00:00Z" }),
  row({ field_id: "go_nogo", value_text: "採る" }),
];
assert(!isCheckPending(rows[4]) && !isCheckPending(rows[5]), "確かめ済み・担当なしは待ちでない");
const order = pendingChecksByDue(rows).map((r) => r.field_id);
assert(
  JSON.stringify(order) === JSON.stringify(["sewer", "buyer_entity", "road_access", "exit_plan"]),
  `近い順: ${order.join(",")}`
);

// --- ローン特約の空 ---
assert(missingLoanClause([]).length === 4, "全部空");
assert(
  JSON.stringify(
    missingLoanClause([
      row({ field_id: "loan_clause_lender", value_text: "架空銀行" }),
      row({ field_id: "loan_clause_amount_man", value_number: 1000 }),
      row({ field_id: "loan_approval_deadline", value_text: "2030-02-01" }),
      row({ field_id: "loan_cancel_notice_deadline", value_text: " " }),
    ])
  ) === JSON.stringify(["loan_cancel_notice_deadline"]),
  "空白は空"
);

// --- ローン特約の表示の分け方 ---
const loan4 = [
  row({ field_id: "loan_clause_lender", value_text: "架空銀行" }),
  row({ field_id: "loan_clause_amount_man", value_number: 1000 }),
  row({ field_id: "loan_approval_deadline", value_text: "2030-02-01" }),
  row({ field_id: "loan_cancel_notice_deadline", value_text: "2030-02-05" }),
];
assert(loanClauseState([]).kind === "unknown", "4つとも空・融資を使うか未入力 → 未確認（🔴にしない）");
assert(loanClauseState([row({ field_id: "loan_use", value_text: "使わない（現金）" })]).kind === "cash", "現金");
assert(loanClauseState([row({ field_id: "loan_use", value_text: "現金" })]).kind === "cash", "現金の書き方");
const useEmpty = loanClauseState([row({ field_id: "loan_use", value_text: "使う" })]);
assert(useEmpty.kind === "missing" && useEmpty.missing.length === 4, "融資を使うのに4つとも空 → 🔴");
const partial = loanClauseState(loan4.slice(0, 2));
assert(partial.kind === "missing" && partial.missing.length === 2, "一部だけ → 🔴");
assert(loanClauseState(loan4).kind === "complete", "4つそろう");

// --- 諸費用: 内訳があれば内訳の合計、無ければ手入力、どちらも無ければ未入力 ---
assert(CLOSING_COST_PARTS.length === 6, "内訳6つ");
assert(closingCosts([]).source === "missing", "未入力は0にしない");
assert(closingCosts([row({ field_id: "closing_costs_man", value_text: " " })]).source === "missing", "空白も未入力");
const manual = closingCosts([row({ field_id: "closing_costs_man", value_number: 30 })]);
assert(manual.source === "manual" && manual.totalMan === 30, "手入力の合計");
const parts = closingCosts([
  row({ field_id: "closing_costs_man", value_number: 99 }),
  row({ field_id: "closing_cost_registration_man", value_number: 12.3 }),
  row({ field_id: "closing_cost_brokerage_man", value_text: "10" }),
  row({ field_id: "closing_cost_disposal_man", value_number: 0 }),
]);
assert(parts.source === "parts" && parts.totalMan === 22.3 && parts.parts.length === 3, `内訳の合計: ${JSON.stringify(parts)}`);

// --- 15%の検算と指値の上限（架空の数） ---
const base = [
  row({ field_id: "rent_basis_man", value_number: 5 }),
  row({ field_id: "offer_plan_man", value_text: "250" }),
  row({ field_id: "repair_cost_real_man", value_number: "100" }),
];
const noCost = yieldAfterRepairCheck(base);
assert(noCost.computedPct === null && noCost.capMan === null && noCost.meets15 === null, "諸費用が空なら計算しない");
assert(noCost.costs.source === "missing" && noCost.missing.includes("諸費用"), "諸費用は未入力と出す");
const y = yieldAfterRepairCheck([...base, row({ field_id: "closing_costs_man", value_number: 50 })]);
assert(y.computedPct === 15 && y.meets15 === true, `15%: ${y.computedPct}`);
assert(y.capMan === 250, `上限: ${y.capMan}`);
assert(y.missing.length === 0, "足りない項目なし");
const yParts = yieldAfterRepairCheck([
  ...base,
  row({ field_id: "closing_costs_man", value_number: 1 }),
  row({ field_id: "closing_cost_registration_man", value_number: 30 }),
  row({ field_id: "closing_cost_fire_insurance_man", value_number: 20 }),
]);
assert(yParts.computedPct === 15 && yParts.capMan === 250, "内訳の合計を使い、手入力の合計は使わない");
const yLow = yieldAfterRepairCheck([
  row({ field_id: "rent_basis_man", value_number: 4 }),
  row({ field_id: "offer_plan_man", value_number: 250 }),
  row({ field_id: "repair_cost_real_man", value_number: 100 }),
  row({ field_id: "closing_costs_man", value_number: 50 }),
]);
assert(yLow.meets15 === false && yLow.computedPct === 12, "15%未満");
const capOnly = yieldAfterRepairCheck([
  row({ field_id: "rent_basis_man", value_number: 5 }),
  row({ field_id: "repair_cost_real_man", value_number: 100 }),
  row({ field_id: "closing_costs_man", value_number: 50 }),
]);
assert(capOnly.capMan === 250 && capOnly.computedPct === null && capOnly.missing.join() === "指値の案", "上限は指値の案なしで出る");

// --- 書き込みの検め ---
const now = new Date("2030-01-15T00:00:00Z");
const v = parseFieldPatch({ field_id: "sewer", action: "verify" }, now);
assert(v.ok && v.values.verified_at === now.toISOString() && v.values.status === "verified", "verify");
assert(v.ok && !("check_owner" in v.values) && !("check_due" in v.values), "verify は担当・日を残す");

const c = parseFieldPatch({ field_id: "sewer", check_owner: " 担当B ", check_due: "2030-01-27" });
assert(c.ok && c.values.check_owner === "担当B" && c.values.check_due === "2030-01-27", "check 書き込み");
assert(c.ok && !("value_text" in c.values) && !("status" in c.values), "値を渡さなければ値は空のまま・status 不変");

const n = parseFieldPatch({ field_id: "offer_cap_man", value: "1,234.5" });
assert(n.ok && n.values.value_number === 1234.5 && n.values.status === "suggested" && n.values.verified_at === null, "数・確かめ直し");
const d = parseFieldPatch({ field_id: "settlement_date", value: "2030-03-31" });
assert(d.ok && d.values.value_text === "2030-03-31" && d.values.value_number === null, "日付");
const t = parseFieldPatch({ field_id: "deposit_release_terms", value: "架空の条文。相手方が履行に着手するまで" });
assert(t.ok && typeof t.values.value_text === "string" && t.values.value_number === null, "文言は文字のまま");
const clear = parseFieldPatch({ field_id: "exit_plan", check_due: "" });
assert(clear.ok && clear.values.check_due === null, "日を消す");

for (const bad of [
  null,
  [],
  {},
  { field_id: "sewer__check", check_owner: "x" },
  { field_id: "unknown", value: "x" },
  { field_id: "sewer" },
  { field_id: "sewer", action: "close" },
  { field_id: "offer_cap_man", value: "安め" },
  { field_id: "settlement_date", value: "3/31" },
  { field_id: "settlement_date", value: "2030-02-30" },
  { field_id: "sewer", check_due: "来週" },
  { field_id: "sewer", value: "公共", source_type: "chat" },
]) {
  assert(!parseFieldPatch(bad).ok, `rejected: ${JSON.stringify(bad)}`);
}

console.log("reDealFields selftest OK");
