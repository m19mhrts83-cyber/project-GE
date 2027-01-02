/**
 * Run via: npx tsx lib/mqZaimMap.selftest.ts
 */
import {
  aggregateZaimToMq,
  resolveMap,
  resolveMapDetailed,
  type MqAccountMapRow,
} from "./mqZaimMap";

function assert(cond: boolean, msg: string) {
  if (!cond) throw new Error(msg);
}

const maps: MqAccountMapRow[] = [
  {
    business_line: "realestate",
    category_match: "19.1",
    subcategory_match: "",
    entity_match: "",
    mq_element: "pq",
    combine_treatment: "include",
    priority: 10,
    approved: true,
  },
  {
    business_line: "realestate",
    category_match: "賃貸",
    subcategory_match: "外注管理",
    entity_match: "",
    mq_element: "vq",
    combine_treatment: "include",
    priority: 20,
    approved: true,
  },
  {
    business_line: "realestate",
    category_match: "賃貸",
    subcategory_match: "ローン",
    entity_match: "",
    mq_element: "cash_out",
    combine_treatment: "include",
    priority: 5,
    approved: true,
  },
  {
    business_line: "realestate",
    category_match: "賃貸",
    subcategory_match: "固定資産",
    entity_match: "",
    mq_element: "f_annual",
    combine_treatment: "include",
    priority: 15,
    approved: true,
  },
];

const hit = resolveMap(maps, {
  category: "19.1 家賃収入(個人)",
  subcategory: "-",
  entity: "personal",
  kind: "rent_income",
  txn_date: "2026-03-15",
  income_jpy: 100000,
  expense_jpy: 0,
});
assert(hit?.mq_element === "pq", "rent pq");

const agg = aggregateZaimToMq(
  [
    {
      category: "19.1 家賃収入(個人)",
      subcategory: "-",
      entity: "personal",
      kind: "rent_income",
      txn_date: "2026-03-10",
      income_jpy: 200000,
      expense_jpy: 0,
    },
    {
      category: "δ.19F.賃貸経営(個人事業)",
      subcategory: "[不]外注管理費(個人事業)",
      entity: "personal",
      kind: "rental_expense",
      txn_date: "2026-03-12",
      income_jpy: 0,
      expense_jpy: 10000,
    },
    {
      category: "δ.19F.賃貸経営(個人事業)",
      subcategory: "ローン返済(個人事業)",
      entity: "personal",
      kind: "rental_expense",
      txn_date: "2026-03-20",
      income_jpy: 0,
      expense_jpy: 80000,
    },
    {
      category: "δ.19F.賃貸経営(個人事業)",
      subcategory: "[不]租税公課,固定資産税(個人事業)",
      entity: "personal",
      kind: "rental_expense",
      txn_date: "2026-03-05",
      income_jpy: 0,
      expense_jpy: 120000,
    },
  ],
  maps,
  { year: 2026 }
);

assert(agg.buckets.length === 1, "one bucket");
const b = agg.buckets[0];
assert(b.pq === 200000, `pq ${b.pq}`);
assert(b.vq === 10000, `vq ${b.vq}`);
assert(b.f_annual === 120000, `f_annual ${b.f_annual}`);
assert(b.f === 0, "loan not in f");
assert(b.cash_out === 10000 + 80000 + 120000, "cash out");
assert(agg.loanMixedWarn, "loan warn");

// AI 事業の売上: 名前で AI の PQ に入り、不動産には混ざらない。本番の割当は番号だけ（19.5）だが、番号が変わっても同じ
for (const aiName of ["19.5 事業収入(AIコンサル)", "21 事業収入(AIコンサル)"]) {
  const aiSales = {
    category: aiName,
    subcategory: "-",
    entity: "personal",
    kind: "other_income",
    txn_date: "2026-03-15",
    income_jpy: 1000,
    expense_jpy: 0,
  };
  const aiMap: MqAccountMapRow = {
    business_line: "ai",
    category_match: "19.5",
    subcategory_match: "",
    entity_match: "",
    mq_element: "pq",
    combine_treatment: "include",
    priority: 10,
    approved: true,
  };
  assert(resolveMap(maps, aiSales) === null, "ai sales are unmapped without the ai row");
  const r = aggregateZaimToMq([aiSales], [...maps, aiMap], { year: 2026 });
  assert(r.buckets.length === 1, "ai one bucket");
  assert(r.buckets[0].business_line === "ai", "ai line");
  assert(r.buckets[0].pq === 1000, "ai pq");
  for (const category of ["19.5_保険金収入", "19.6_保険金収入"]) {
    assert(resolveMap([...maps, aiMap], { ...aiSales, category }) === null, `${category} is not ai sales`);
    const both = aggregateZaimToMq([aiSales, { ...aiSales, category, income_jpy: 30 }], [...maps, aiMap], { year: 2026 });
    assert(both.buckets.length === 1 && both.buckets[0].pq === 1000, `${category} stays out of ai pq`);
  }
  const ai21F: MqAccountMapRow = { ...aiMap, category_match: "21F", mq_element: "f" };
  const spend = { ...aiSales, category: "δ.21F.AIコンサル", kind: "other_expense", income_jpy: 0, expense_jpy: 9 };
  assert(resolveMap([...maps, aiMap, ai21F], spend)?.mq_element === "f", "21F stays expense");
  assert(resolveMap([...maps, aiMap, ai21F], aiSales)?.mq_element === "pq", "ai sales are not 21F");
}

// ヒューリスティック: 口座+文言で不動産に寄せる
const heur = resolveMapDetailed([], {
  category: "その他",
  subcategory: "管理費",
  entity: "corporate",
  kind: "other_expense",
  txn_date: "2026-04-01",
  income_jpy: 0,
  expense_jpy: 5000,
  from_account: "★PayPay銀行",
  description: "賃貸管理",
});
assert(heur.reason === "heuristic_realestate", "heuristic reason");
assert(heur.map?.business_line === "realestate", "heuristic line");
assert(heur.map?.mq_element === "vq", "heuristic vq");

// 曖昧な家計は未分類
const vague = resolveMapDetailed([], {
  category: "食費",
  subcategory: "外食",
  entity: "personal",
  kind: "other_expense",
  txn_date: "2026-04-01",
  income_jpy: 0,
  expense_jpy: 1000,
  from_account: "★名古屋銀行",
});
assert(vague.map == null, "vague unmapped");

// 法人寄り口座だけでは不動産に寄せない
const paypayOnly = resolveMapDetailed([], {
  category: "その他",
  subcategory: "手数料",
  entity: "corporate",
  kind: "other_expense",
  txn_date: "2026-04-01",
  income_jpy: 0,
  expense_jpy: 500,
  from_account: "★PayPay銀行",
});
assert(paypayOnly.map == null, "paypay alone unmapped");

// アパート経営口座は単独でも不動産
const apt = resolveMapDetailed([], {
  category: "その他",
  subcategory: "手数料",
  entity: "corporate",
  kind: "other_expense",
  txn_date: "2026-04-01",
  income_jpy: 0,
  expense_jpy: 500,
  from_account: "★MUFG(アパート経営)",
});
assert(apt.reason === "heuristic_realestate", "apt account strong");

const agg2 = aggregateZaimToMq(
  [
    {
      category: "その他",
      subcategory: "管理費",
      entity: "corporate",
      kind: "other_expense",
      txn_date: "2026-04-01",
      income_jpy: 0,
      expense_jpy: 5000,
      from_account: "★PayPay銀行",
      description: "賃貸管理",
    },
  ],
  [],
  { year: 2026 }
);
assert(agg2.heuristicRealestateCount === 1, "reason heuristic count");
assert(agg2.reasonCounts.heuristic_realestate === 1, "reasonCounts");

// 立替の戻り（費目キャッシュバックの入金）は、不動産の口座に入っても売上に入れない
{
  const cashback = {
    category: "0.4キャッシュバック",
    subcategory: "-",
    entity: "personal",
    kind: "other_income",
    txn_date: "2026-04-10",
    income_jpy: 1000,
    expense_jpy: 0,
    to_account: "★MUFG(アパート経営)",
  };
  const r = resolveMapDetailed(maps, cashback);
  assert(r.reason === "reimbursement_exclude", "cashback reason");
  assert(r.map?.mq_element === "exclude", "cashback excluded");
  // 承認済みの割当が広く当たっていても、先に外れる
  const broad: MqAccountMapRow = {
    business_line: "realestate",
    category_match: "",
    subcategory_match: "",
    entity_match: "",
    mq_element: "pq",
    combine_treatment: "include",
    priority: 1,
    approved: true,
  };
  assert(
    resolveMapDetailed([broad], cashback).reason === "reimbursement_exclude",
    "cashback beats broad map"
  );
  const rent = {
    category: "19.1 家賃収入(個人)",
    subcategory: "-",
    entity: "personal",
    kind: "rent_income",
    txn_date: "2026-04-10",
    income_jpy: 5000,
    expense_jpy: 0,
    to_account: "★MUFG(アパート経営)",
  };
  const ag = aggregateZaimToMq([cashback, rent], maps, { year: 2026 });
  assert(ag.buckets.length === 1, "cashback leaves no bucket of its own");
  assert(ag.buckets[0].pq === 5000, `pq only rent ${ag.buckets[0].pq}`);
  assert(ag.buckets[0].cash_in === 5000, "cash_in only rent");
  assert(ag.reasonCounts.reimbursement_exclude === 1, "cashback counted");
  // 同じ費目でも出金（支出側）には効かない
  const outgo = { ...cashback, income_jpy: 0, expense_jpy: 300 };
  assert(
    resolveMapDetailed([], outgo).reason !== "reimbursement_exclude",
    "expense side not excluded"
  );
}

console.log("mqZaimMap.selftest: ok");
