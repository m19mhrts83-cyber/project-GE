/**
 * Run: npx tsx lib/reDealRecent.selftest.ts（データは架空）
 */
import { pickRecentDeals, type RecentDealFields } from "./reDealRecent";

function assert(cond: unknown, msg: string): asserts cond {
  if (!cond) throw new Error(msg);
}

const since = Date.parse("2026-01-10T00:00:00Z");
const OLD = "2025-10-01T00:00:00+00:00";
const row = (id: string, over: Partial<RecentDealFields> = {}): RecentDealFields => ({
  id,
  status: "viewing",
  created_at: OLD,
  ...over,
});
const mail = { last_mail_at: "2026-01-20T00:00:00+00:00" };
const ids = (rows: RecentDealFields[], limit?: number) =>
  pickRecentDeals([rows], since, limit).map((d) => d.id).join(",");

assert(ids([row("a")]) === "", "古い行は出ない");
assert(ids([row("a", { created_at: "2026-01-11T00:00:00Z" })]) === "a", "作成日");
assert(ids([row("a", { stage_updated_at: "2026-01-11T00:00:00Z" })]) === "a", "段階の日付");
assert(ids([row("a", { summary_json: mail })]) === "a", "もう一度届いたメール");

// 人が外した行・見送りの行は、メールが来ても上げない
assert(ids([row("a", { status: "passed", summary_json: mail })]) === "", "見送り");
assert(ids([row("a", { stage: "passed", summary_json: mail })]) === "", "段階が見送り");
assert(ids([row("a", { summary_json: { ...mail, property_gate: { decision: "no" } } })]) === "", "Slack の No");
assert(ids([row("a", { summary_json: { ...mail, pursue_exclude: true } })]) === "", "進行中から外す");
assert(ids([row("a", { summary_json: { ...mail, property_gate: { decision: "yes" } } })]) === "a", "Yes は出る");

// 新しい順・件数の枠・重なりは1つ
const a = row("a", { created_at: "2026-01-12T00:00:00Z" });
const b = row("b", { summary_json: mail });
assert(ids([a, b]) === "b,a", "新しい順");
assert(ids([a, b], 1) === "b", "件数の枠");
assert(pickRecentDeals([[a], [a, b], null], since).length === 2, "重なりは1つ");

console.log("reDealRecent.selftest: OK");
