/**
 * ホームの「締切が迫った本人の作業」の判定。状況ウォッチの payload にある締切項目だけを見る
 * （追加のデータ取得はしない。パートナーメールには締切項目がない）。
 */

/** 締切まであと何日以内なら「迫った」とするか（本人作業のウォッチがホームに出す基準と同じ3日） */
export const DEADLINE_SOON_DAYS = 3;
/** 超過は何日前まで最上段に出すか（古い超過がずっと居座らないように） */
export const DEADLINE_OVERDUE_DAYS = 7;

export type Deadline = {
  /** 締切日 YYYY-MM-DD。日数しかないウォッチは null */
  date: string | null;
  /** 今日からの日数（0＝今日、負＝超過） */
  daysLeft: number;
};

const DAY_MS = 86400_000;

export function todayJstYmd(now: Date = new Date()): string {
  return new Intl.DateTimeFormat("en-CA", {
    timeZone: "Asia/Tokyo",
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
  }).format(now);
}

function ymd(v: unknown): string | null {
  const s = typeof v === "string" ? v.slice(0, 10) : "";
  return /^\d{4}-\d{2}-\d{2}$/.test(s) && !Number.isNaN(Date.parse(s)) ? s : null;
}

function inWindow(daysLeft: number): boolean {
  return daysLeft <= DEADLINE_SOON_DAYS && daysLeft >= -DEADLINE_OVERDUE_DAYS;
}

/** 迫った締切があれば一番近いものを返す。なければ null */
export function urgentDeadline(payload: unknown, today: string = todayJstYmd()): Deadline | null {
  if (!payload || typeof payload !== "object") return null;
  const pl = payload as Record<string, unknown>;

  const dates: string[] = [];
  const due = ymd(pl.due_date);
  if (due && due !== ymd(pl.settled_due)) dates.push(due);
  const report = ymd(pl.report_deadline);
  if (report) dates.push(report);
  for (const c of Array.isArray(pl.cards) ? pl.cards : []) {
    const d = ymd((c as Record<string, unknown> | null)?.cancel_deadline_to_skip_next);
    if (d) dates.push(d);
  }

  const found: Deadline[] = dates.map((date) => ({
    date,
    daysLeft: Math.round((Date.parse(date) - Date.parse(today)) / DAY_MS),
  }));
  // 日付がなく残り日数だけのウォッチ
  if (!dates.length) {
    const n = pl.days_until_deadline ?? pl.days_until;
    if (typeof n === "number" && Number.isFinite(n)) found.push({ date: null, daysLeft: n });
  }

  return found.filter((d) => inWindow(d.daysLeft)).sort((a, b) => a.daysLeft - b.daysLeft)[0] ?? null;
}

export function deadlineLabel(d: Deadline): string {
  const rest =
    d.daysLeft < 0 ? `${-d.daysLeft}日超過` : d.daysLeft === 0 ? "今日まで" : `あと${d.daysLeft}日`;
  if (!d.date) return `締切 ${rest}`;
  const [, m, day] = d.date.split("-");
  return `締切 ${Number(m)}/${Number(day)}（${rest}）`;
}
