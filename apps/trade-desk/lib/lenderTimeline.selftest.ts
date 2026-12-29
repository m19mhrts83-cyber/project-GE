import assert from "node:assert/strict";
import { sortLenders, timeline, type Lender, type LoanInfo } from "./lenderTimeline";
import type { LoanConsult } from "./reLoanConsults";
const base = { display_name: null, category: "bank", case_report: false, matsuno_notes: null, store_page_label: null };
const rows: Lender[] = [{ ...base, id: "n", name: "見本C", approach: "no" }, { ...base, id: "m", name: "見本B", approach: "maybe" }, { ...base, id: "y", name: "見本A", approach: "yes" }];
assert.deepEqual(sortLenders(rows).map(r => r.id), ["y", "m", "n"]);
assert.equal(rows[0].id, "n", "source is not mutated");
const consult = { id: "1", consulted_on: "2026-11-10", response_on: "2026-12-03", status: "保留", reason: "条件を再確認", via_person: null } as LoanConsult;
const loan = { loan_item_id: 1, info_month: "2026-12-01", source_type: "forum", source_ref: "sample", review_status: "unreviewed", loan_amount_jpy_min: null, loan_amount_jpy_max: null, rate_pct_min: null, rate_pct_max: null, term_months_min: null, term_months_max: null } as LoanInfo;
const events = timeline([consult], [loan]);
assert.deepEqual(events.map(e => e.date), ["2026-12-03", "2026-12", "2026-11-10"]);
assert(events[1].label.includes("未確認"));
assert(!events[1].body.includes("0円"));
assert.equal(timeline([{ ...consult, consulted_on: null, response_on: null }], [loan]).at(-1)?.date, null);
console.log("lender timeline: pass");

async function responseTests() {
  const { jsonResponse } = await import("./lenderResponse");
  for (const status of [401,405]) await assert.rejects(jsonResponse(new Response("",{status})), /ログインが必要/);
  await assert.rejects(jsonResponse(new Response("<html>",{headers:{"content-type":"text/html"}})), /ログインが必要/);
  const redirected = new Response("{}");
  Object.defineProperties(redirected,{redirected:{value:true},url:{value:"https://example.com/login"}});
  await assert.rejects(jsonResponse(redirected), /ログインが必要/);
  assert.deepEqual(await jsonResponse(Response.json({ok:true})),{ok:true});
}
responseTests().catch(e => { console.error(e); process.exitCode=1; });

import { sourceGroups, relationshipLabel } from "./lenderTimeline";
const grouped = sourceGroups([consult],[loan],[{id:"m",observed_on:null,summary:"見本",source_kind:"manual",source_ref:null},{id:"q",observed_on:null,summary:"見本",source_kind:"kamiooya_qa",source_ref:null},{id:"u",observed_on:null,summary:"見本",source_kind:"unknown",source_ref:null}]);
assert.deepEqual(grouped.map(g=>g.events.length),[3,2,1]);
assert.equal(relationshipLabel(undefined),"取引状況 未確認");
assert.equal(relationshipLabel("active"),"取引中");
assert.equal(relationshipLabel("ended"),"取引終了");
assert(!grouped[0].events.some(e=>e.key.startsWith("w-")));
assert(!grouped[1].events.some(e=>e.key.startsWith("c-")));
