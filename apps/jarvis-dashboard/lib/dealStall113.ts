/**
 * 113 物件買進め確認係: 停滞の見回りの記録（/deal-stall-113・2026-12-21 松野さん Q2）。
 * 表 deal_stall_113_runs を画面用にまとめる純関数。行を書くのは scripts/jarvis_deal_stall_113.py。ここは読むだけ。
 * 表には物件名を入れない。名前は画面で kurashift_re_deals から引く（ログイン後の画面だけ）。
 */

export type Priority = "high" | "mid" | "low";

export const PRIORITY_LABEL: Record<Priority, string> = { high: "高", mid: "中", low: "低" };
export const PRIORITY_MARK: Record<Priority, string> = { high: "🔴", mid: "🟡", low: "⚪" };
export const STATUS_LABEL: Record<string, string> = { ok: "🟢 正常", partial: "🟡 一部", failed: "🔴 失敗" };
export const TRIGGER_LABEL: Record<string, string> = { monday_card: "月曜カード", manual: "手動" };

/** 2026-12-21 松野さん Q1=B: 14日動きなし＝中・21日以上＝高・内見日超過＝中 */
export const RULE_TEXT = "14日動きなし＝中・21日以上＝高・内見日を過ぎた物は中（次回確認日の超過だけ＝低）";

export type StallItem = {
  deal_id: string | null;
  ref: string;
  stage: string | null;
  idle_days: number | null;
  priority: Priority | null;
  due: boolean | null;
  viewing_overdue: boolean | null;
  no_date: boolean | null;
};

export type StallRunRow = {
  run_id: string;
  ran_at: string;
  day: string;
  trigger: string;
  status: string;
  targets: number | null;
  stalled: number | null;
  high: number | null;
  mid: number | null;
  low: number | null;
  due: number | null;
  viewing_overdue: number | null;
  no_date: number | null;
  items: StallItem[] | null;
  failures: string[] | null;
  head_line: string | null;
};

const ORDER: Record<Priority, number> = { high: 0, mid: 1, low: 2 };

/** 高→中→低、同じ優先度は動かない日数の長い順（日付なしは最後）。 */
export function sortItems(items: StallItem[] | null | undefined): StallItem[] {
  return [...(items || [])].sort((a, b) => {
    const pa = a.priority ? ORDER[a.priority] : 3;
    const pb = b.priority ? ORDER[b.priority] : 3;
    if (pa !== pb) return pa - pb;
    return (b.idle_days ?? -1) - (a.idle_days ?? -1);
  });
}

/** 「なぜ停滞か」の短い文字。 */
export function reasonText(it: StallItem): string {
  const bits: string[] = [];
  if (it.idle_days != null) bits.push(`${it.idle_days}日動きなし`);
  if (it.no_date) bits.push("動いた日が出せない");
  if (it.viewing_overdue) bits.push("内見日超過");
  if (it.due) bits.push("次回確認日超過");
  return bits.join("・") || "—";
}

/** 件数の1行（読めなかった回は「停滞0件ではない」を明記）。 */
export function countsText(r: StallRunRow): string {
  if (r.status === "failed" && r.stalled == null) return "読めず判定していません（停滞0件ではありません）";
  return `停滞 ${r.stalled ?? 0}件（高 ${r.high ?? 0}／中 ${r.mid ?? 0}／低 ${r.low ?? 0}）・対象 ${r.targets ?? 0}件`;
}

/** 案件 id → 表示名（名前が引けなければ伏せた印）。 */
export function displayName(it: StallItem, titles: Map<string, string>): string {
  return (it.deal_id && titles.get(it.deal_id)) || `案件 ${it.ref}`;
}
