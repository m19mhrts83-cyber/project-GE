/**
 * KPI タブに足した5つ（アイテム457・ファーブル先生の棚卸し (b)）の数え方。純関数だけ（読み書きは app/kpi/page.tsx と Mac の送り元）。
 * 取れない値は 0 にせず「記録なし／取得失敗」と分けて出す。
 */
import { weekStartJst } from "./kpi.ts";

const DAY = 86_400_000;
const JST_MS = 9 * 3_600_000;

/* ---------- 1. バックアップの健全さ ---------- */

/** 守る対象は今ある物だけ（schedule_heartbeats の job_id）。Time Machine は未設定なので別に赤で出す */
export const BACKUP_TARGETS: { id: string; label: string }[] = [
  { id: "gha:supabase-nightly-backup.yml", label: "Supabase の夜間予備" },
  { id: "launchd:jarvis.private-backup", label: "非公開リポの30分同期" },
  { id: "launchd:jarvis.repo-mirror", label: "コードの OneDrive 写し" },
];

export type HeartbeatLite = {
  job_id: string;
  day: string;
  state?: string | null;
  last_result?: string | null;
  last_run_at?: string | null;
};

/** ok＝24時間以内に成功／ng＝失敗・赤・24時間より古い／unknown＝記録なし（読めない・走った記録が無い） */
export type BackupStatus = "ok" | "ng" | "unknown";

export function backupStatus(row: HeartbeatLite | undefined, atMs: number): BackupStatus {
  if (!row) return "unknown";
  const last = row.last_run_at ? Date.parse(row.last_run_at) : NaN;
  if (Number.isNaN(last)) return "unknown";
  if (row.last_result === "error" || row.last_result === "alert" || row.state === "red" || row.state === "black") return "ng";
  return atMs - last <= DAY ? "ok" : "ng";
}

export function backupHealth(rows: HeartbeatLite[], day: string, nowMs: number) {
  const atMs = Math.min(nowMs, Date.parse(`${day}T23:59:59+09:00`));
  const items = BACKUP_TARGETS.map((t) => ({
    ...t,
    status: backupStatus(rows.find((r) => r.job_id === t.id && r.day === day), atMs),
  }));
  const ok = items.filter((i) => i.status === "ok").length;
  const ng = items.filter((i) => i.status === "ng").length;
  const unknown = items.length - ok - ng;
  // 分母＝状態が分かる物。ひとつも分からなければ null（0% と出さない）
  const rate = ok + ng ? Math.round((1000 * ok) / (ok + ng)) / 10 : null;
  return { items, ok, ng, unknown, rate };
}

/** 週ごと（その週の最後の日の値）。行が無い週は null */
export function backupWeekly(rows: HeartbeatLite[], weeks: string[], nowMs: number): (number | null)[] {
  const lastDay = new Map<string, string>();
  for (const r of rows) {
    const w = weekStartJst(Date.parse(`${r.day}T12:00:00+09:00`));
    if (!weeks.includes(w)) continue;
    if (!lastDay.get(w) || r.day > (lastDay.get(w) as string)) lastDay.set(w, r.day);
  }
  return weeks.map((w) => {
    const d = lastDay.get(w);
    return d ? backupHealth(rows, d, nowMs).rate : null;
  });
}

/* ---------- 2. 判断待ちの日数 ---------- */

export function median(xs: number[]): number | null {
  if (!xs.length) return null;
  const s = [...xs].sort((a, b) => a - b);
  const m = Math.floor(s.length / 2);
  return s.length % 2 ? s[m] : Math.round(((s[m - 1] + s[m]) / 2) * 10) / 10;
}

/** 待っている日数（小数1桁）。日時が読めなければ null */
export function waitDays(sinceIso: string | null | undefined, nowMs: number): number | null {
  const t = sinceIso ? Date.parse(sinceIso) : NaN;
  return Number.isNaN(t) ? null : Math.max(0, Math.round(((nowMs - t) / DAY) * 10) / 10);
}

export function waitStats(days: number[]) {
  return { n: days.length, median: median(days), over3: days.filter((d) => d > 3).length };
}

/* ---------- 3. 買い進めの手数 ---------- */

export type DealStageRow = { created_at?: string | null; inquiry_sent_at?: string | null };

/** 週ごとの 候補（案件が出来た）・問合せ（問合せを送った）。内見・買付は記録の口が無いので数えない */
export function buyFunnelWeekly(rows: DealStageRow[], weeks: string[]) {
  const cand = weeks.map(() => 0);
  const inq = weeks.map(() => 0);
  const put = (iso: string | null | undefined, arr: number[]) => {
    const t = iso ? Date.parse(iso) : NaN;
    if (Number.isNaN(t)) return;
    const i = weeks.indexOf(weekStartJst(t));
    if (i >= 0) arr[i] += 1;
  };
  for (const r of rows) {
    put(r.created_at, cand);
    put(r.inquiry_sent_at, inq);
  }
  return { cand, inq };
}

/* ---------- 4. 使用量の線の守られ方 ---------- */

export type LimitHitRow = { recorded_at: string; value: number };

/** 上限に当たった回数（Claude Code の7日分・週の最後の値）。行が無い週は null */
export function limitHitsWeekly(rows: LimitHitRow[], weeks: string[]) {
  return weeks.map((w) => {
    const pts = rows.filter((r) => weekStartJst(Date.parse(`${r.recorded_at}T12:00:00+09:00`)) === w).sort((a, b) => a.recorded_at.localeCompare(b.recorded_at));
    return pts.length ? Number(pts[pts.length - 1].value) : null;
  });
}

/* ---------- 5. 期日切れと確認待ちの溜まり ---------- */

export function todayJstYmd(nowMs: number) {
  return new Date(nowMs + JST_MS).toISOString().slice(0, 10);
}
