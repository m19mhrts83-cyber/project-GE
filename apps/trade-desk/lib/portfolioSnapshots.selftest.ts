/** 資産の値の基準日・種類の読み方の試験。口座の額はすべて架空 */
import assert from "node:assert/strict";
import { loadPortfolioSnapshots, pickPortfolioRows, staleSummary, todayJst, valueBasis, type PortfolioSnapRow } from "./portfolioSnapshots";

const TODAY = "2027-01-04";
const row = (over: Partial<PortfolioSnapRow>): PortfolioSnapRow => ({
  account_id: "prudential_life", as_of: "2026-12-28", value_jpy: 100, source: "weekly_manual", note: null, ...over,
});
const dated = row({ as_of: "2026-04-21", source: "manual_value", note: "kind=surrender;loan=before;via=manual" });

// 旧い手入力は、行の日付を基準日として見せない
const legacy = valueBasis(row({}), TODAY);
assert.equal(legacy.asOf, null);
assert.equal(legacy.stale, true);
assert.ok(legacy.text.includes("基準日不明") && !legacy.text.includes("2026-12-28"));

// 基準日つきの行があれば、日付の新しい旧い手入力より優先する（ほかの口座には効かない）
const other = row({ account_id: "prudential_life_chikage" });
assert.deepEqual(pickPortfolioRows([row({}), other, dated]), [other, dated]);
assert.equal(valueBasis(dated, TODAY).text, "⚠ 古い（258日前）・2026-04-21 時点・手入力・解約返戻金・貸付控除前");

assert.equal(valueBasis(dated, TODAY).loanDeducted, false);
assert.equal(valueBasis({ ...dated, note: "kind=surrender;loan=after;via=manual" }, TODAY).loanDeducted, true);

// 手入力は90日、自動取得は14日まで新しい扱い
const fresh = row({ as_of: "2026-12-10", source: "manual_value", note: "kind=account_value;loan=none;via=manual" });
assert.equal(valueBasis(fresh, TODAY).stale, false);
assert.equal(valueBasis(row({ account_id: "sbi_index", source: "zaim", as_of: "2026-12-21" }), TODAY).stale, false);
assert.equal(valueBasis(row({ account_id: "sbi_index", source: "zaim", as_of: "2026-12-20" }), TODAY).stale, true);

// 種類: アクサは積立金（解約返戻金と書かない）。分からない物は未登録
const axa = valueBasis(row({ account_id: "axa_life", source: "weekly_web", note: "label:積立金" }), TODAY);
assert.equal(axa.kindLabel, "積立金・貸付控除の前後 未登録");
assert.equal(valueBasis(row({ note: null }), TODAY).kindLabel, "種類 未登録・貸付控除の前後 未登録");
assert.equal(valueBasis(row({ account_id: "sony_life_policy_loan" }), TODAY).kindLabel, "貸付残高");
assert.equal(staleSummary([dated, fresh, row({})], TODAY), "うち古い・基準日不明 2口座");
assert.equal(staleSummary([fresh], TODAY), null);
assert.equal(todayJst(new Date("2027-01-03T16:00:00Z")), "2027-01-04");

// 紙の売買は今までどおり除く。重なって読んだ行は1つにする
const paper = row({ account_id: "tachibana_trade", source: "trade_risk_state" });
assert.deepEqual(pickPortfolioRows([paper, fresh, { ...fresh }]), [fresh]);

// 最近の行から落ちる古い基準日の値・止まっている取得元も読む
const sony = row({ account_id: "sony_life", as_of: "2026-10-26", source: "weekly_web" });
const all = [row({ account_id: "sbi_index", source: "zaim" }), sony, dated];
const sb = {
  from: () => {
    let rows = all;
    const q = {
      select: () => q,
      order: () => q,
      in: (k: "account_id", vs: string[]) => ((rows = rows.filter((r) => vs.includes(r[k]))), q),
      eq: (k: "source", v: string) => ((rows = rows.filter((r) => r[k] === v)), q),
      limit: (n: number) => Promise.resolve({ data: rows.slice(0, n) }),
    };
    return q;
  },
};
loadPortfolioSnapshots(sb, 1).then((got) => {
  assert.deepEqual(got.map((r) => r.account_id), ["sbi_index", "sony_life", "prudential_life"]);
  console.log("portfolioSnapshots selftest ok");
});
