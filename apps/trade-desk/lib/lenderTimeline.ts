import type { LoanConsult } from "./reLoanConsults";

export type Lender = {
  id: string; name: string; display_name: string | null; category: string;
  approach: string; case_report: boolean; matsuno_notes: string | null;
  store_page_label: string | null;
  relationship_status?: "active" | "ended" | null;
  region_tags?: string[] | null;
};
export const APPROACH_LABEL: Record<string, string> = {
  yes: "○ アプローチ候補", maybe: "△ 検討", no: "× 対象外",
  deferred: "後回し", watch: "未確認（事例ウォッチ）",
};
export function sortLenders(rows: Lender[]): Lender[] {
  const rank: Record<string, number> = { yes: 0, maybe: 1, watch: 2, deferred: 3, no: 4 };
  return [...rows].sort((a, b) => (rank[a.approach] ?? 5) - (rank[b.approach] ?? 5)
    || (a.display_name || a.name).localeCompare(b.display_name || b.name, "ja"));
}
export type LoanInfo = {
  loan_item_id: number; info_month: string; source_type: string; source_ref: string;
  lender_branch: string | null; note: string | null; review_status: string;
  loan_amount_jpy_min: number | null; loan_amount_jpy_max: number | null;
  rate_pct_min: number | null; rate_pct_max: number | null;
  term_months_min: number | null; term_months_max: number | null;
};
export type TimelineEvent = { key: string; date: string | null; label: string; body: string };
export type LenderIntel = { id: string; observed_on: string | null; summary: string; source_kind: string; source_ref: string | null; income_requirement?: string | null; specialty?: string | null };
const range = (a: number | null, b: number | null, unit: string) => {
  if (a == null && b == null) return null;
  if (a == null) return `上限 ${b!.toLocaleString("ja-JP")}${unit}`;
  if (b == null) return `下限 ${a.toLocaleString("ja-JP")}${unit}`;
  return `${a.toLocaleString("ja-JP")}${a === b ? "" : `〜${b.toLocaleString("ja-JP")}`}${unit}`;
};
export function timeline(consults: LoanConsult[], loans: LoanInfo[], intel: LenderIntel[] = []): TimelineEvent[] {
  const events: TimelineEvent[] = consults.flatMap(c => {
    const context = [c.lender_branch, c.via_person && `担当・紹介者: ${c.via_person}`, c.channel].filter(Boolean).join(" · ");
    const response = [c.reason, c.next_action && `次: ${c.next_action}`].filter(Boolean).join("\n");
    const rows = [{ key: `c-${c.id}`, date: c.consulted_on, label: `アプローチ · ${c.status}`, body: [context, c.ask_notes, !c.response_on && response].filter(Boolean).join("\n") }];
    if (c.response_on) rows.push({ key: `r-${c.id}`, date: c.response_on, label: `回答 · ${c.status}`, body: [context, response].filter(Boolean).join("\n") });
    return rows;
  });
  for (const l of loans) events.push({
    key: `w-${l.loan_item_id}`, date: l.info_month.slice(0, 7),
    label: `融資情報 · ${{video: "動画", forum: "掲示板", ref_list: "月次の表"}[l.source_type] || l.source_type}${l.review_status === "unreviewed" ? " · 未確認" : ""}`,
    body: [l.lender_branch, l.note, range(l.loan_amount_jpy_min, l.loan_amount_jpy_max, "円"), range(l.rate_pct_min, l.rate_pct_max, "%"), range(l.term_months_min, l.term_months_max, "か月"), `出典: ${l.source_ref}`].filter(Boolean).join("\n"),
  });
  for (const i of intel) events.push({ key: `i-${i.id}`, date: i.observed_on, label: `既存の検討材料 · ${i.source_kind}`, body: [i.income_requirement && `年収: ${i.income_requirement}`, i.specialty && `得意: ${i.specialty}`, i.summary, i.source_ref && `出典: ${i.source_ref}`].filter(Boolean).join("\n") });
  return events.sort((a, b) => (b.date || "").localeCompare(a.date || "") || a.key.localeCompare(b.key));
}

export function relationshipLabel(status: Lender["relationship_status"]): string {
  return status === "active" ? "取引中" : status === "ended" ? "取引終了" : "取引状況 未確認";
}
export function sourceGroups(consults: LoanConsult[], loans: LoanInfo[], intel: LenderIntel[]) {
  return [
    {id:"personal",title:"自分のメモ・打診",description:"チャットや手入力で残した本人の記録",events:timeline(consults,[],intel.filter(i=>i.source_kind === "manual"))},
    {id:"community",title:"神大家の融資事例・情報",description:"DBから読み込んだ参考情報。本人の取引実績とは別です。",events:timeline([],loans,intel.filter(i=>i.source_kind === "kamiooya_qa"))},
    {id:"reference",title:"その他の参考資料",description:"既存資料・出どころ未確認の情報。本人の記録と区別しています。",events:timeline([],[],intel.filter(i=>!["manual","kamiooya_qa"].includes(i.source_kind)))},
  ];
}

export const RELATIONSHIP_DEFINITION = "取引中＝口座または借入がある銀行。打診中は含めません。";
