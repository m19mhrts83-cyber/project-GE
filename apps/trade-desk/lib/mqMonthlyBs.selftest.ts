/** 月次 BS の試験。数字・口座・物件はすべて架空 */
import assert from "node:assert/strict";
import { buildLoanSchedule, loanYearFigures } from "./mqLoanSchedule";
import {
  agreeingSnapshots,
  buildMonthlyBs,
  cashAt,
  classifyBsTxn,
  closingFor,
  columnFor,
  combineUnits,
  glMonths,
  repairTransfers,
  toMqBsFields,
  unitsFor,
  type BsCashAccount,
  type BsTxn,
  type MonthlyBsInput,
} from "./mqMonthlyBs";
import type { RePropertyMaster } from "./rePropertyMaster";
import { bsDiffYen, isBsBalanced } from "./mqBs";

// ---- 返済表
{
  const loan = {
    id: "l1",
    principal_jpy: 12_000_000,
    balance_jpy: 12_000_000,
    monthly_payment_jpy: 110_000,
    rate_pct: 1.2,
    start_date: "2025-11-30",
    payload: { firstPaymentDate: "2025-12-10" },
  };
  const s = buildLoanSchedule(loan, "2026-12-31");
  assert.equal(s.payments[0]!.interest, 12_000);
  assert.equal(s.payments[0]!.principal, 98_000);
  assert.equal(s.principalAt("2025-11-29"), 0);
  assert.equal(s.principalAt("2025-12-10"), 11_902_000);
  // 途中の残高1点から逆算しても、同じ表になる
  const mid = s.payments[6]!;
  const back = buildLoanSchedule(
    { ...loan, balance_jpy: mid.balanceAfter, payload: { ...loan.payload, asOf: mid.date } },
    "2026-12-31"
  );
  assert.equal(back.anchored, true);
  assert.deepEqual(back.payments, s.payments);
  const y = loanYearFigures(loan, 2026);
  assert.equal(y.interest + y.principal, 110_000 * 12);
  assert.equal(y.endBalance, s.principalAt("2026-12-31"));
}
{
  // 金利が変わった月から新しい金利（引き落とし日が休みでずれても同じ月で見る）
  const s = buildLoanSchedule(
    {
      id: "l2",
      principal_jpy: 1_200_000,
      monthly_payment_jpy: 50_000,
      rate_pct: 1.2,
      start_date: "2026-01-01",
      payload: {
        firstPaymentDate: "2026-02-10",
        rateHistory: [
          { from: "2026-02-10", rate: 1.2 },
          { from: "2026-03-13", rate: 2.4 },
        ],
      },
    },
    "2026-04-30"
  );
  assert.equal(s.payments[0]!.interest, 1_200);
  assert.equal(s.payments[1]!.interest, Math.floor((s.payments[0]!.balanceAfter * 2.4) / 1200));
}

// ---- 月末の残高
{
  const snaps = [{ account_id: "x", as_of: "2026-03-10", balance_jpy: 500 }];
  const flows = [
    { date: "2026-02-20", amount: 200, adjustment: false },
    { date: "2026-03-05", amount: -100, adjustment: false },
    { date: "2026-03-20", amount: 50, adjustment: false },
  ];
  assert.equal(cashAt("2026-02-28", snaps, flows, true, null).yen, 600);
  assert.equal(cashAt("2026-01-31", snaps, flows, true, null).yen, 400);
  assert.equal(cashAt("2026-03-31", snaps, flows, true, null).yen, 550);
  assert.equal(cashAt("2026-01-31", snaps, flows, true, null).estimated, true);
  assert.equal(cashAt("2026-03-10", snaps, flows, true, null).estimated, false);
}

const accounts: BsCashAccount[] = [
  { id: "corp", unit: "corporate", label: "見本銀行（法人）", match: "見本銀行(法人" },
  { id: "rent", unit: "personal_re", label: "見本銀行（賃貸）", match: "見本銀行(賃貸" },
];
const CORP = "★見本銀行(法人)";
const RENT = "見本銀行(賃貸)";
const HOME = "くらし銀行";
let seq = 0;
const txn = (t: Partial<BsTxn>): BsTxn =>
  ({
    id: ++seq,
    category: "-",
    subcategory: "-",
    entity: null,
    kind: null,
    income_jpy: 0,
    expense_jpy: 0,
    from_account: null,
    to_account: null,
    description: null,
    memo: null,
    ...t,
  }) as BsTxn;

// ---- 振替のくせ
{
  const dup = [
    txn({ txn_date: "2026-02-01", from_account: CORP, to_account: HOME, transfer_jpy: 700 }),
    txn({ txn_date: "2026-02-01", from_account: CORP, to_account: "別の銀行", transfer_jpy: 700 }),
    txn({ txn_date: "2026-02-01", to_account: CORP, adjustment_jpy: 700 }),
  ];
  const a = repairTransfers(dup, accounts);
  assert.equal(a.repaired.length, 1);
  assert.equal(a.txns.filter((t) => t.from_account === CORP).length, 1);
  assert.equal(a.txns.filter((t) => t.adjustment_jpy).length, 0);
  assert.equal(dup[2]!.adjustment_jpy, 700, "元の行は変えない");
  const astray = repairTransfers(
    [
      txn({ txn_date: "2026-02-01", from_account: CORP, to_account: HOME, transfer_jpy: 900 }),
      txn({ txn_date: "2026-02-01", to_account: RENT, adjustment_jpy: 900 }),
    ],
    accounts
  );
  assert.equal(astray.txns[0]!.to_account, RENT);
  // 額が違えば触らない
  const none = repairTransfers(
    [
      txn({ txn_date: "2026-02-01", from_account: CORP, to_account: HOME, transfer_jpy: 900 }),
      txn({ txn_date: "2026-02-01", to_account: RENT, adjustment_jpy: 901 }),
    ],
    accounts
  );
  assert.equal(none.repaired.length, 0);

  // 出る側: 引落の日と着金の日に1行ずつ。着金の日の振替と調整は対で外れ、引落の日だけ残る
  const monthly = repairTransfers(
    [
      txn({ txn_date: "2026-02-20", from_account: RENT, to_account: HOME, transfer_jpy: 300 }),
      txn({ txn_date: "2026-02-20", from_account: HOME, adjustment_jpy: 300 }),
      txn({ txn_date: "2026-02-25", from_account: RENT, to_account: HOME, transfer_jpy: 300 }),
      txn({ txn_date: "2026-02-25", to_account: RENT, adjustment_jpy: 300 }),
    ],
    accounts
  ).txns;
  assert.deepEqual(monthly.map((t) => t.from_account === RENT), [true, false, false, false]);
  assert.equal(monthly[3]!.adjustment_jpy, null);
  assert.equal(monthly[1]!.adjustment_jpy, 300, "事業の口座でない調整は触らない");

  // 入る側: 1回の入金に振替が2行。片方と調整が対で外れる
  const incoming = repairTransfers(
    [
      txn({ txn_date: "2026-02-01", from_account: HOME, to_account: CORP, transfer_jpy: 800 }),
      txn({ txn_date: "2026-02-01", from_account: "別の銀行", to_account: CORP, transfer_jpy: 800 }),
      txn({ txn_date: "2026-02-01", from_account: CORP, adjustment_jpy: 800 }),
    ],
    accounts
  );
  assert.equal(incoming.txns.filter((t) => t.to_account === CORP).length, 1);
  assert.equal(incoming.txns[2]!.adjustment_jpy, null);

  // 同じ額の対が2組あれば、2組とも外れる
  const twice = repairTransfers(
    [1, 2].flatMap(() => [
      txn({ txn_date: "2026-02-01", from_account: RENT, to_account: HOME, transfer_jpy: 500 }),
      txn({ txn_date: "2026-02-01", to_account: RENT, adjustment_jpy: 500 }),
    ]),
    accounts
  );
  assert.equal(twice.repaired.length, 2);
  assert.equal(twice.txns.filter((t) => t.from_account === RENT || t.adjustment_jpy).length, 0);

  // 相手も事業の口座なら、相手の側の動きは残す
  const between = repairTransfers(
    [
      txn({ txn_date: "2026-02-01", from_account: RENT, to_account: CORP, transfer_jpy: 600 }),
      txn({ txn_date: "2026-02-01", to_account: RENT, adjustment_jpy: 600 }),
    ],
    accounts
  ).txns;
  assert.equal(between[0]!.from_account, null);
  assert.equal(between[0]!.to_account, CORP);
  assert.equal(between[0]!.transfer_jpy, 600);

  // 日が違う・向きが同じなら対ではない
  const apart = repairTransfers(
    [
      txn({ txn_date: "2026-02-01", from_account: RENT, to_account: HOME, transfer_jpy: 400 }),
      txn({ txn_date: "2026-02-02", to_account: RENT, adjustment_jpy: 400 }),
      txn({ txn_date: "2026-02-01", from_account: RENT, adjustment_jpy: 400 }),
    ],
    accounts
  );
  assert.equal(apart.repaired.length, 0);
}

// ---- 残高の基準: 更新が遅れた日の記録を避ける
{
  const flows = [{ date: "2026-03-10", amount: -300, adjustment: false }];
  const snap = (as_of: string, balance_jpy: number, source = "zaim") => ({
    account_id: "x",
    as_of,
    balance_jpy,
    source,
  });
  // 3/11・3/12 は 3/10 の引落がまだ入っていない
  const snaps = [
    snap("2026-03-11", 1000),
    snap("2026-03-12", 1000),
    snap("2026-03-13", 700),
    snap("2026-03-14", 700),
    snap("2026-03-15", 700),
  ];
  assert.deepEqual(agreeingSnapshots(snaps, flows).map((s) => s.as_of), [
    "2026-03-13",
    "2026-03-14",
    "2026-03-15",
  ]);
  assert.equal(cashAt("2026-02-28", snaps, flows, true, null).yen, 1000);
  assert.equal(cashAt("2026-03-12", snaps, flows, true, null).yen, 700);
  // そろう記録が足りない・同数なら、今までどおり一番近い記録
  assert.equal(agreeingSnapshots(snaps.slice(0, 4), flows).length, 4);
  // 試算の記録は数えない
  const guess = snaps.map((s) => ({ ...s, source: "estimate" }));
  assert.equal(agreeingSnapshots(guess, flows).length, 5);
  // 途中で明細が抜けたら、最後にそろった記録から遠い日は推定の印が付く
  const gap = [...snaps, snap("2026-04-29", 650), snap("2026-04-30", 650)];
  const late = cashAt("2026-04-30", gap, flows, true, null);
  assert.equal(late.yen, 700);
  assert.equal(late.estimated, true);
}

// ---- 全体
const prop = (p: Partial<RePropertyMaster>): RePropertyMaster =>
  ({
    id: "p",
    name: "見本",
    entity: "personal",
    acquired: "2025-01-15",
    loanIds: [],
    matchHints: [],
    ...p,
  }) as unknown as RePropertyMaster;
const book = (buildingJpy: number, landJpy: number, annual: number) =>
  ({ buildingJpy, landJpy, equipmentJpy: null, annualDepBuildingJpy: annual, allocation: "tax_return" }) as unknown as NonNullable<RePropertyMaster["book"]>;

const base: MonthlyBsInput = {
  endMonth: "2026-03",
  dataThrough: "2026-03-31",
  hasTransferAmounts: true,
  accounts,
  properties: [
    prop({ id: "pr", name: "見本荘", book: book(12_000_000, 5_000_000, 1_200_000), loanIds: ["lr"] }),
    prop({ id: "pc", name: "見本館", entity: "corporate", book: book(6_000_000, 4_000_000, 600_000), loanIds: ["lc"] }),
  ],
  loans: [
    {
      id: "lr", name: "見本荘の借入", principal_jpy: 10_000_000, balance_jpy: 10_000_000,
      monthly_payment_jpy: 100_000, rate_pct: 1.2, start_date: "2025-12-31",
      category_major: "不動産", tags: ["個人"], payload: { firstPaymentDate: "2026-01-10" },
    },
    {
      id: "lc", name: "見本館の借入", principal_jpy: 8_000_000, balance_jpy: 8_000_000,
      monthly_payment_jpy: 80_000, rate_pct: 1.2, start_date: "2025-12-31",
      category_major: "不動産", tags: ["法人"], payload: { firstPaymentDate: "2026-01-10" },
    },
  ],
  snapshots: [
    { account_id: "corp", as_of: "2026-03-31", balance_jpy: 1_000_000 },
    { account_id: "rent", as_of: "2026-03-31", balance_jpy: 2_000_000 },
  ],
  statements: [{ period_end: "2025-05-31", capital_jpy: 300_000, officer_loan_jpy: 1_500_000, tax_jpy: 70_000 }],
  txns: [
    ...["2026-01", "2026-02", "2026-03"].flatMap((m) => [
      txn({ txn_date: `${m}-05`, category: "α.19.1.家賃収入(個人)", subcategory: "見本荘", entity: "personal", income_jpy: 400_000, to_account: RENT }),
      txn({ txn_date: `${m}-10`, category: "δ.19F.賃貸経営(個人事業)", subcategory: "ローン返済(個人事業)", entity: "personal", expense_jpy: 100_500, from_account: RENT }),
      txn({ txn_date: `${m}-10`, category: "δ.19F.賃貸経営(法人)", subcategory: "ローン返済(法人)", entity: "corporate", expense_jpy: 80_000, from_account: CORP }),
    ]),
    // 法人の修繕を家計のカードで払った → 役員借入
    txn({ txn_date: "2026-02-12", category: "δ.19F.賃貸経営(法人)", subcategory: "[不]修繕費(法人)", entity: "corporate", expense_jpy: 30_000, from_account: "見本カード" }),
    // 賃貸の口座から法人へ → 法人への貸し
    txn({ txn_date: "2026-02-20", from_account: RENT, to_account: CORP, transfer_jpy: 200_000 }),
    // 生活費は事業の利益に入らない
    txn({ txn_date: "2026-02-21", category: "β.食費", subcategory: "食料品", entity: "personal", expense_jpy: 9_999, from_account: "見本カード" }),
    // 事業の口座から家計へ → 元手の引き出し
    txn({ txn_date: "2026-03-20", from_account: RENT, to_account: HOME, transfer_jpy: 50_000 }),
  ],
};
const model = buildMonthlyBs(base);
const re = model.units.personal_re;
const corp = model.units.corporate;
{
  const [jan, feb, mar] = re.columns;
  // 返済 100,500 = 利息 10,000 ＋ 元金 90,000 ＋ 表に無い 500（F）
  assert.equal(jan!.pl.interest, 10_000);
  assert.equal(jan!.principalPaid, 90_000);
  assert.equal(jan!.pl.fCash, 500);
  assert.equal(jan!.pl.depreciation, 100_000);
  assert.equal(jan!.pl.g, jan!.pl.pq - jan!.pl.vq - jan!.pl.f);
  // 税は G の下。払うまで未払金
  assert.equal(jan!.pl.tax, Math.floor(jan!.pl.g * 0.2));
  assert.equal(jan!.lines.taxPayable, jan!.pl.tax);
  assert.equal(jan!.lines.stLoan + jan!.lines.ltLoan, 9_910_000);
  // 物件代は資産だけ。簿価は月割りで減る
  assert.equal(jan!.lines.land, 5_000_000);
  assert.equal(re.opening.lines.building - jan!.lines.building, 100_000);
  // 繰越は前期までのまま、今期の利益だけが積まれる
  assert.equal(mar!.lines.retained, re.opening.lines.retained);
  assert.equal(mar!.lines.currentProfit, jan!.pl.afterTax + feb!.pl.afterTax + mar!.pl.afterTax);
  assert.equal(feb!.lines.lendToCorp, 200_000);
  assert.equal(mar!.lines.ownerMoves, -50_000);
  // 差額で埋めるのは期首だけ。その後も合う
  for (const c of [...re.columns, ...corp.columns]) assert.equal(c.diff, 0, `${c.month}`);
  assert.equal(mar!.lines.capital, re.opening.lines.capital);
  // 推定の理由と、要る資料が付く
  assert.ok(jan!.estimated.includes("cash"));
  assert.ok(jan!.notes.every((n) => n.need.length > 0));
  assert.ok(!mar!.notes.some((n) => n.fields.includes("cash")));
}
{
  const feb = corp.columns[1]!;
  assert.equal(corp.opening.lines.officerLoan, 1_500_000);
  assert.equal(feb.lines.officerLoan, 1_500_000 + 30_000 + 200_000);
  assert.equal(feb.lines.capital, 300_000);
  assert.equal(feb.pl.fCash, 30_000);
}
{
  // 合算では法人と個人の貸し借りを消す
  const all = combineUnits(model, unitsFor("all", "combined"))!;
  const feb = all.columns[1]!;
  assert.equal(feb.lines.lendToCorp, 0);
  assert.equal(feb.lines.officerLoan, 1_530_000);
  assert.equal(feb.diff, 0);
  const f = toMqBsFields(feb.lines);
  assert.ok(isBsBalanced(f));
  assert.equal(bsDiffYen(f), 0);
}
{
  assert.equal(closingFor(model, "realestate", "corporate", "2026")!.asOf, "2026-03-31");
  assert.equal(closingFor(model, "realestate", "corporate", "2025"), null);
  assert.equal(closingFor(null, "realestate", "corporate", "2026"), null);
  assert.equal(columnFor(corp, "2026-02")!.month, "2026-02");
  assert.deepEqual(unitsFor("ai", "corporate"), []);
}
{
  // 対になる振替と調整を足しても、現金・元手・差は変わらない
  const before = buildMonthlyBs(base).units.personal_re.columns;
  const after = buildMonthlyBs({
    ...base,
    txns: [
      ...base.txns,
      txn({ txn_date: "2026-02-25", from_account: RENT, to_account: HOME, transfer_jpy: 12_345 }),
      txn({ txn_date: "2026-02-25", to_account: RENT, adjustment_jpy: 12_345 }),
    ],
  }).units.personal_re.columns;
  assert.deepEqual(after.map((c) => c.lines), before.map((c) => c.lines));
  assert.deepEqual(after.map((c) => c.diff), before.map((c) => c.diff));
}
{
  // 中身の分からない残高調整は、埋めずに差として出る
  const m = buildMonthlyBs({
    ...base,
    txns: [...base.txns, txn({ txn_date: "2026-02-25", to_account: RENT, adjustment_jpy: 12_345 })],
  });
  const c = m.units.personal_re.columns;
  assert.equal(c[0]!.diff, 0);
  assert.equal(c[1]!.diff, 12_345);
  assert.equal(c[2]!.diff, 12_345);
  assert.ok(c[1]!.notes.some((n) => n.why.includes("12,345")));
}
{
  // 路線価の参考は合計に足さない
  const m = buildMonthlyBs({
    ...base,
    landReferences: [{ propertyId: "pr", rosenkaPerM2: 50_000, landM2: 120, year: "見本年" }],
  });
  assert.equal(m.units.personal_re.landReference.totalYen, 6_000_000);
  assert.equal(m.units.personal_re.columns[0]!.totalAssets, re.columns[0]!.totalAssets);
  assert.deepEqual(m.units.corporate.landReference.missing, ["見本館"]);
}
{
  // 元帳のある月は元帳を使う（立替・未収も載る）
  const g = (txn_date: string, account_name: string, debit: number, credit = 0) => ({
    txn_date, account_name, debit_jpy: debit || null, credit_jpy: credit || null,
  });
  const lines = [
    g("2025-12-20", "普通預金", 90_000), g("2025-12-20", "見本館賃貸料", 0, 90_000),
    g("2026-01-10", "支払利息", 8_000), g("2026-01-10", "長期借入金", 72_000), g("2026-01-10", "普通預金", 0, 80_000),
    g("2026-01-15", "消耗品費", 4_000), g("2026-01-15", "未払金", 0, 4_000),
    g("2026-01-31", "未収収益", 90_000), g("2026-01-31", "見本館賃貸料", 0, 90_000),
  ];
  assert.equal(glMonths(lines).get("2026-01")!.officer, 4_000);
  const m = buildMonthlyBs({ ...base, glLines: lines });
  const [jan, feb] = m.units.corporate.columns;
  assert.equal(jan!.pl.pq, 90_000);
  assert.equal(jan!.pl.fCash, 4_000);
  assert.equal(jan!.lines.receivables, 90_000);
  assert.equal(jan!.diff, 0);
  assert.equal(feb!.pl.interest > 0, true);
  assert.equal(feb!.diff, 0);
  assert.equal(m.units.corporate.opening.lines.currentProfit, 90_000);
}
{
  // 期が変わったら今期の利益は繰越へ移る（二重に持たない）
  const m = buildMonthlyBs({
    ...base,
    endMonth: "2026-06",
    dataThrough: "2026-06-30",
    snapshots: base.snapshots,
  });
  const [may, jun] = m.units.corporate.columns.slice(4);
  assert.equal(jun!.lines.retained, may!.lines.retained + may!.lines.currentProfit);
  assert.equal(jun!.lines.currentProfit, jun!.pl.afterTax);
}

// 個人・AI は、専用口座なし・請求の情報が未確認を別々の注記で出す（0 を「無い」と読ませない）
{
  const ai = model.units.personal_ai;
  assert.ok(ai.columns.length > 0);
  for (const c of ai.columns) {
    const cashNote = c.notes.find((n) => n.fields.includes("cash"));
    const recvNote = c.notes.find((n) => n.fields.includes("receivables"));
    assert.ok(cashNote && /専用口座なし/.test(cashNote.why), `${c.month} cash note`);
    assert.ok(recvNote && /請求の情報が未確認/.test(recvNote.why), `${c.month} receivables note`);
    assert.notEqual(cashNote, recvNote);
    assert.ok(c.estimated.includes("cash") && c.estimated.includes("receivables"));
    assert.ok(c.notes.every((n) => n.need.length > 0));
  }
}

// AIコンサルの収入は個人・AI の売上、21F は個人・AI の経費、保険金は個人の不動産の売上（番号の付け直しの前と後の名前）
{
  const meaning = (t: Partial<BsTxn>) => {
    const r = classifyBsTxn(txn({ txn_date: "2026-03-15", ...t }), "household", { overrides: new Map(), rules: [] });
    return `${r.owner}/${r.kind}`;
  };
  for (const c of ["19.5 事業収入(AIコンサル)", "21 事業収入(AIコンサル)"]) assert.equal(meaning({ category: c, income_jpy: 70 }), "personal_ai/pq", c);
  for (const c of ["19.6_保険金収入", "19.5_保険金収入"]) assert.equal(meaning({ category: c, income_jpy: 3 }), "personal_re/pq", c);
  for (const c of ["δ.21F.AIコンサル", "δ.21F.AIリスキリング"]) assert.equal(meaning({ category: c, expense_jpy: 9 }), "personal_ai/f", c);
}

console.log("mqMonthlyBs.selftest: ok");
