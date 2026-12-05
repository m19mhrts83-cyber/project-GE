/** /agent-team の「最終更新日」の古さ判定（2026-12-05） */
/** 最終更新からの経過日数（JST の暦日）。読めなければ null */
export function daysSince(iso: string | undefined, now: Date = new Date()): number | null {
  if (!iso) return null;
  const t = Date.parse(iso);
  if (Number.isNaN(t)) return null;
  const day = (ms: number) => Math.floor((ms + 9 * 3600 * 1000) / 86400000);
  return Math.max(0, day(now.getTime()) - day(t));
}

/** これ以上あくと「古い」とみなす日数（週1の見直し＋1日） */
export const STALE_DAYS = 8;
