/**
 * 定時の見張り（/schedule-watch・アイテム419）— 表 schedule_heartbeats の行を画面用にまとめる純関数。
 * 行を書くのは Mac の収集 scripts/jarvis_schedule_watch.py（30分ごと・AI なし）。ここは読むだけ。
 */
export type WatchState = "green" | "yellow" | "red" | "black" | "white";

export type HeartbeatRow = {
  job_id: string;
  day: string;
  room: string | null;
  owner: string | null;
  kind: "orca" | "gha" | "launchd" | "ext" | null;
  label: string | null;
  interval_min: number | null;
  runs: number | null;
  woke: number | null;
  fails: number | null;
  seen: number | null;
  last_run_at: string | null;
  last_result: string | null;
  next_due_at: string | null;
  state: WatchState | null;
  streak_days: number | null;
  note: string | null;
};

export type WatchMeta = {
  collected_at?: string;
  errors?: Record<string, string>;
  unassigned?: number;
  oneshot_overdue?: number | null;
  rooms?: Record<string, string>;
  /** 日ごとの数（収集が毎回その日の分を書き直す） */
  daily?: Record<string, Partial<Record<WatchState, number>>>;
};

export const STATES: WatchState[] = ["green", "yellow", "red", "black", "white"];
export const MARK: Record<WatchState, string> = { green: "🟢", yellow: "🟡", red: "🔴", black: "⚫", white: "⚪" };
export const STATE_LABEL: Record<WatchState, string> = {
  green: "異常なし",
  yellow: "空振りの疑い",
  red: "異常・失敗",
  black: "止まり",
  white: "見張りなし",
};
export const KIND_LABEL: Record<string, string> = { orca: "Orca", gha: "GitHub", launchd: "Mac", ext: "外のサービス" };
/** 悪い順（画面の並びと、室の見出しの色） */
const RANK: Record<WatchState, number> = { black: 4, red: 3, yellow: 2, green: 1, white: 0 };
/** 収集がこの時間より古ければ「収集が止まっている」（30分ごとの収集の4回分） */
export const STALE_MS = 2 * 3600_000;
export const NO_ROOM = "持ち主未定";

export type Counts = Record<WatchState, number>;

export function emptyCounts(): Counts {
  return { green: 0, yellow: 0, red: 0, black: 0, white: 0 };
}

export function parseMeta(value: string | null | undefined): WatchMeta {
  if (!value) return {};
  try {
    const v = JSON.parse(value);
    return v && typeof v === "object" ? (v as WatchMeta) : {};
  } catch {
    return {};
  }
}

/** いちばん新しい日の行だけ（収集は毎回、全部の定時をその日の行として書く） */
export function latestRows(rows: HeartbeatRow[]): HeartbeatRow[] {
  const day = rows.reduce((m, r) => (r.day > m ? r.day : m), "");
  return rows.filter((r) => r.day === day);
}

export function isStale(collectedAt: string | undefined, now: number, staleMs = STALE_MS): boolean {
  const t = collectedAt ? Date.parse(collectedAt) : NaN;
  return !Number.isFinite(t) || now - t > staleMs;
}

export type ViewRow = HeartbeatRow & { shown: WatchState; why: string };

/** 画面に出す状態。収集が止まっている間は、最後の状態を信じず ⚫ にする（⚪はそのまま） */
export function viewRow(r: HeartbeatRow, stale: boolean): ViewRow {
  const s: WatchState = r.state && r.state in RANK ? r.state : "white";
  if (stale && s !== "white") {
    return { ...r, shown: "black", why: `収集が止まっている（最後に見た時は${MARK[s]}${STATE_LABEL[s]}）` };
  }
  if (s === "green") {
    const n = r.streak_days || 0;
    const base = r.note && r.note !== "異常なし" ? r.note : n > 0 ? `異常なし ${n}日連続` : "異常なし";
    return { ...r, shown: s, why: base };
  }
  return { ...r, shown: s, why: r.note || STATE_LABEL[s] };
}

export function countStates(rows: ViewRow[]): Counts {
  const c = emptyCounts();
  for (const r of rows) c[r.shown] += 1;
  return c;
}

export type RoomGroup = { room: string; name: string; counts: Counts; worst: WatchState; rows: ViewRow[] };

/** 室ごと。室の中は悪い順→名前順。室は番号順で、持ち主未定は最後 */
export function groupByRoom(rows: ViewRow[], roomNames: Record<string, string> = {}): RoomGroup[] {
  const m = new Map<string, ViewRow[]>();
  for (const r of rows) {
    const k = r.room || NO_ROOM;
    m.set(k, [...(m.get(k) || []), r]);
  }
  return [...m.entries()]
    .sort((a, b) => (a[0] === NO_ROOM ? 1 : b[0] === NO_ROOM ? -1 : a[0].localeCompare(b[0])))
    .map(([room, list]) => {
      const sorted = [...list].sort(
        (a, b) => RANK[b.shown] - RANK[a.shown] || String(a.label || a.job_id).localeCompare(String(b.label || b.job_id), "ja"),
      );
      const counts = countStates(sorted);
      const worst = STATES.reduce<WatchState>((w, s) => (counts[s] > 0 && RANK[s] > RANK[w] ? s : w), "white");
      return { room, name: roomNames[room] || "", counts, worst, rows: sorted };
    });
}

/** 「3時間前」「2日前」。読めなければ「—」 */
export function ago(iso: string | null | undefined, now: number): string {
  const t = iso ? Date.parse(iso) : NaN;
  if (!Number.isFinite(t)) return "—";
  const min = Math.max(0, Math.round((now - t) / 60000));
  if (min < 60) return `${min}分前`;
  if (min < 48 * 60) return `${Math.round(min / 60)}時間前`;
  return `${Math.round(min / 1440)}日前`;
}

/** 「30分ごと」「毎日」「週1回」 */
export function intervalLabel(min: number | null | undefined): string {
  if (!min || min <= 0) return "";
  if (min < 60) return `${min}分ごと`;
  if (min < 1440) return `${Math.round((min / 60) * 10) / 10}時間ごと`;
  if (min === 1440) return "毎日";
  if (min === 10080) return "週1回";
  return `${Math.round((min / 1440) * 10) / 10}日ごと`;
}

/** 見張っている定時（⚪を除く）のうち 🟢 の割合（%）。分母0なら null */
export function greenRate(c: Counts): number | null {
  const watched = c.green + c.yellow + c.red + c.black;
  return watched ? Math.round((1000 * c.green) / watched) / 10 : null;
}

/** 日ごとの 🟢 の割合（古い→新しい）。KPI カードの小さな推移用 */
export function dailyGreenRate(daily: WatchMeta["daily"], n = 14): { day: string; counts: Counts; rate: number | null }[] {
  return Object.entries(daily || {})
    .sort((a, b) => a[0].localeCompare(b[0]))
    .slice(-n)
    .map(([day, c]) => {
      const counts = { ...emptyCounts(), ...c };
      return { day, counts, rate: greenRate(counts) };
    });
}

/** 上の1行「全X本中 🟢n 🟡n 🔴n ⚫n ⚪n」 */
export function summaryLine(c: Counts): string {
  const total = STATES.reduce((n, s) => n + c[s], 0);
  return `全${total}本中 ${STATES.map((s) => `${MARK[s]}${c[s]}`).join(" ")}`;
}
