/**
 * 仮の売買の「週の振り返り」をしたことを trade_reviews へ1週1行で残す（アイテム589）。
 * 成績表の7つ目の信号「週の振り返り」は trade_reviews の payload.review_kind=paper_weekly の行を数えるが、
 * 毎週の振り返り（Mac の ~/.jarvis_reports/paper_scorecard/review_YYYYMMDD.md）をそこへ足す道具が無く、
 * 振り返りをしていても⚪のままだった。
 *
 * 残すのは「その日に振り返った」という事実だけ。本文・金額・銘柄名は写さない（本文は Mac のファイルが正本）。
 * AI を呼ばない純粋な計算。書き込みは scripts/paperScorecard.ts が、成績表を読む前に行う。
 */
import { addDays, mondayOf } from "./paperScorecard";

export const REVIEW_KIND = "paper_weekly";
const FILE_RE = /^review_(\d{4})(\d{2})(\d{2})\.md$/;

export type ReviewFile = { name: string; text: string };
export type ExistingReview = { week_start: string; payload: Record<string, unknown> | null };
export type NewReviewRow = {
  week_start: string;
  summary: string;
  payload: { review_kind: typeof REVIEW_KIND; reviewed_on: string; source: "review_file" };
};

function fileDate(name: string): string | null {
  const m = FILE_RE.exec(name);
  if (!m) return null;
  const d = `${m[1]}-${m[2]}-${m[3]}`;
  // 2026-02-30 のような日付は Date が繰り上げるので、往復して同じ日かで確かめる
  const t = Date.parse(`${d}T00:00:00Z`);
  return Number.isFinite(t) && new Date(t).toISOString().slice(0, 10) === d ? d : null;
}

/**
 * 振り返りの週（土曜〜金曜。KPI「すべて🟢が続いた週」と同じ区切り）を、その土曜の前の月曜で表す。
 * 土曜の振り返りは振り返った週の月曜になり、土曜に出せず日曜〜金曜に出し直した分も同じ週に入る。
 * 土曜の当日の書き出しで数えられるよう、週の後ろの月曜（未来の日付）にはしない。
 */
export function reviewWeekStart(day: string): string {
  const dow = new Date(`${day}T00:00:00Z`).getUTCDay(); // 0=日
  return mondayOf(addDays(day, -((dow + 1) % 7)));
}

/**
 * まだ表に無い週の振り返りを、足す行にする。
 * - 週は reviewWeekStart（土曜〜金曜の週を、その土曜の前の月曜で表す）
 * - 同じ週の振り返りが表にあれば足さない。同じ週にファイルが2つあれば早い方だけ
 * - 中身が空のファイル・今日より先の日付・名前の形が違うものは数えない（振り返ったとみなさない）
 */
export function reviewRowsToAdd(files: ReviewFile[], existing: ExistingReview[], today: string): NewReviewRow[] {
  const have = new Set(
    existing
      .filter((r) => r.payload && (r.payload as Record<string, unknown>).review_kind === REVIEW_KIND)
      .map((r) => String(r.week_start).slice(0, 10))
  );
  const picked = new Map<string, string>();
  const dated = files
    .map((f) => ({ day: fileDate(f.name), text: f.text }))
    .filter((f): f is { day: string; text: string } => f.day != null && f.day <= today && f.text.trim() !== "")
    .sort((a, b) => (a.day < b.day ? -1 : 1));
  for (const f of dated) {
    const week = reviewWeekStart(f.day);
    if (!have.has(week) && !picked.has(week)) picked.set(week, f.day);
  }
  return [...picked].map(([week_start, day]) => ({
    week_start,
    summary: `仮の売買の週の振り返り ${day}（実施の記録だけ。本文は Mac の振り返りファイル）`,
    payload: { review_kind: REVIEW_KIND, reviewed_on: day, source: "review_file" },
  }));
}
