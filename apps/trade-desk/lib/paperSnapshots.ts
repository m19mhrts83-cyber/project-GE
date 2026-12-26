/**
 * 紙の売買(trade_risk_state)の評価額は、立花証券の実残高ではなくお金ではない。
 * 2026-08-12〜12-07 に portfolio_snapshots へ account_id=tachibana_trade・source=trade_risk_state で
 * 積まれた行（過去分・消さない）を、合計・推移を出す側で除く。
 * 実残高(source=tachibana_api 等)は通常どおり数える。
 */
export const PAPER_SNAPSHOT_ACCOUNT = "tachibana_trade";
export const PAPER_SNAPSHOT_SOURCE = "trade_risk_state";

export function isPaperSnapshot(row: {
  account_id?: string | null;
  source?: string | null;
}): boolean {
  return (
    row.account_id === PAPER_SNAPSHOT_ACCOUNT &&
    row.source === PAPER_SNAPSHOT_SOURCE
  );
}

export function withoutPaperSnapshots<
  T extends { account_id?: string | null; source?: string | null },
>(rows: T[] | null | undefined): T[] {
  return (rows ?? []).filter((r) => !isPaperSnapshot(r));
}

/** 過去の振り返り（trade_reviews）の合計に紙が入っていた期間の注記 */
export const PAPER_REVIEW_NOTE =
  "8/12〜12/7 の合計は紙の約10万円を含む";
