/**
 * 候補一覧の「直近」。作成日・段階の日付・最後にメールが届いた日時のうち、いちばん新しいもので選ぶ。
 * 同じ物件のメールは新しい行にならず旧い行に当たる（アイテム613）ので、作成日だけだと再び届いた物件が出ない。
 */
export const RECENT_DEALS_DAYS = 14;
export const RECENT_DEALS_LIMIT = 100;

/** DB から別々に読む時の並べ替えの列。last_mail_at は取込が UTC の同じ書式で書くので文字列のまま比べられる */
export const RECENT_DEAL_SORT_COLUMNS = [
  "created_at",
  "stage_updated_at",
  "summary_json->>last_mail_at",
] as const;

export type RecentDealFields = {
  id: string;
  status?: string | null;
  created_at?: string | null;
  stage?: string | null;
  stage_updated_at?: string | null;
  summary_json?: unknown;
};

function sjOf(d: RecentDealFields): Record<string, unknown> {
  const sj = d.summary_json;
  return sj && typeof sj === "object" ? (sj as Record<string, unknown>) : {};
}

function ms(v: unknown): number {
  const t = typeof v === "string" ? Date.parse(v) : NaN;
  return Number.isNaN(t) ? 0 : t;
}

/** 人が No・見送り・「進行中から外す」を付けた行。もう一度メールが来ても一覧に上げない */
export function isDeclinedDeal(d: RecentDealFields): boolean {
  const sj = sjOf(d);
  const gate = sj.property_gate as { decision?: unknown } | null | undefined;
  return (
    d.status === "passed" ||
    d.stage === "passed" ||
    sj.pursue_exclude === true ||
    gate?.decision === "no"
  );
}

/** 一覧での新しさ。人が外した行は作成日だけで見る（あとから来たメールや段階の日付では上げない） */
export function dealRecencyMs(d: RecentDealFields): number {
  if (isDeclinedDeal(d)) return ms(d.created_at);
  return Math.max(
    ms(d.created_at),
    ms(d.stage_updated_at),
    ms(sjOf(d).last_mail_at)
  );
}

/** 別々に読んだ行を1つにまとめ、期間内のものを新しい順に limit 件 */
export function pickRecentDeals<T extends RecentDealFields>(
  lists: (T[] | null | undefined)[],
  sinceMs: number,
  limit: number = RECENT_DEALS_LIMIT
): T[] {
  const byId = new Map<string, T>();
  for (const list of lists) {
    for (const d of list || []) if (!byId.has(d.id)) byId.set(d.id, d);
  }
  return [...byId.values()]
    .filter(
      (d) =>
        (d.status === "info" || d.status === "viewing") &&
        dealRecencyMs(d) >= sinceMs
    )
    .sort((a, b) => dealRecencyMs(b) - dealRecencyMs(a))
    .slice(0, limit);
}
