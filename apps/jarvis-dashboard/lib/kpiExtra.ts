/**
 * KPI タブに足した5つ（アイテム457・ファーブル先生の棚卸し (b)）の数え方。純関数だけ（読み書きは app/kpi/page.tsx と Mac の送り元）。
 * 取れない値は 0 にせず「記録なし／取得失敗」と分けて出す。
 */
import { deskWorthy } from "./deskWorthy.ts";
import { weekStartJst } from "./kpi.ts";
import { sameMailTwin, type TwinRow } from "./mailTwin.ts";

const DAY = 86_400_000;
const JST_MS = 9 * 3_600_000;

/* ---------- 1. バックアップの健全さ ---------- */

export type BackupCadence = "daily" | "weekly";

/** 周期ごとの「この時間内に成功していれば守れている」。毎日は GitHub の遅れと見張りの間隔の分だけ24時間より長くする */
export const BACKUP_WINDOW: Record<BackupCadence, { hours: number; label: string; within: string }> = {
  daily: { hours: 30, label: "毎日", within: "30時間以内" },
  weekly: { hours: 8 * 24, label: "週1", within: "8日以内" },
};

/** 守る対象は今ある物だけ（schedule_heartbeats の job_id）と、その周期。Time Machine は保留なので入れない */
export const BACKUP_TARGETS: { id: string; label: string; cadence: BackupCadence }[] = [
  { id: "gha:supabase-nightly-backup.yml", label: "Supabase の夜間予備", cadence: "daily" },
  { id: "launchd:jarvis.mac-onedrive-backup", label: "Mac だけにある物の OneDrive 写し", cadence: "daily" },
  { id: "launchd:jarvis.private-backup", label: "秘密の設定の暗号化した予備", cadence: "weekly" },
  { id: "launchd:jarvis.repo-mirror", label: "コードの OneDrive 写し", cadence: "weekly" },
];

/** Time Machine は松野さんが保留と決めた（2026-12-13・アイテム454）。要対応に出さず、保留と分かる形で出す */
export const TIME_MACHINE_HOLD = "Time Machine は保留（12/13 に決定）";

export type HeartbeatLite = {
  job_id: string;
  day: string;
  state?: string | null;
  last_result?: string | null;
  last_run_at?: string | null;
};

/** ok＝周期の時間内に成功／ng＝失敗・赤・周期の時間より古い／unknown＝記録なし（読めない・走った記録が無い） */
export type BackupStatus = "ok" | "ng" | "unknown";

export function backupStatus(row: HeartbeatLite | undefined, atMs: number, cadence: BackupCadence = "daily"): BackupStatus {
  if (!row) return "unknown";
  const last = row.last_run_at ? Date.parse(row.last_run_at) : NaN;
  if (Number.isNaN(last)) return "unknown";
  if (row.last_result === "error" || row.last_result === "alert" || row.state === "red" || row.state === "black") return "ng";
  return atMs - last <= BACKUP_WINDOW[cadence].hours * 3_600_000 ? "ok" : "ng";
}

export function backupHealth(rows: HeartbeatLite[], day: string, nowMs: number) {
  const atMs = Math.min(nowMs, Date.parse(`${day}T23:59:59+09:00`));
  const items = BACKUP_TARGETS.map((t) => ({
    ...t,
    status: backupStatus(rows.find((r) => r.job_id === t.id && r.day === day), atMs, t.cadence),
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

/* ---------- LINE の本文取得率の読み方 ---------- */

/** 見た件数（母数）がこれより少ない時は、率を良し悪しに使わない */
export const LINE_RATE_MIN_BASE = 10;

/**
 * 率を良し悪し（色・前週比）に使ってよいか。欠けている本文が無い／母数が少ない時は使わない。
 * missing＝やり取りに残っている「本文なし」の印の数（読めなければ null）。
 */
export function lineRateView(seen: number | null, missing: number | null): { judge: boolean; why: string | null } {
  if (missing === 0) return { judge: false, why: "欠けている本文なし" };
  if (seen != null && seen < LINE_RATE_MIN_BASE) return { judge: false, why: `母数${seen}件・${LINE_RATE_MIN_BASE}件未満は判定しない` };
  return { judge: true, why: null };
}

/** 推移に入れてよい日か（母数が少ない日の率は入れない。母数の記録が無い古い行はそのまま） */
export function lineRateCounts(payload: { seen?: unknown } | null | undefined): boolean {
  return typeof payload?.seen !== "number" || payload.seen >= LINE_RATE_MIN_BASE;
}

/* ---------- 声紋の話者判定の迷い率（アイテム589） ---------- */

export type SpeakerCopy = {
  error?: string;
  /** 録音の古い順 */
  recordings?: { day: string; judged: number; unsure: number }[];
  total?: number;
  not_done?: number;
  /** 36時間たっても判定されていない録音 */
  late?: number;
};

/** 今の値に使う録音の本数 */
export const SPEAKER_RECENT = 10;

/** 直近10本の「迷い÷話者を付けた区間」。1本ずつの率の平均ではなく件数で割る。前の10本がそろわなければ prev は null */
export function speakerUnsureView(copy: SpeakerCopy | null | undefined) {
  const recs = (copy?.recordings || []).filter((r) => r.judged > 0);
  const pool = (xs: typeof recs) => {
    const judged = xs.reduce((a, r) => a + r.judged, 0);
    const unsure = xs.reduce((a, r) => a + r.unsure, 0);
    return { judged, unsure, rate: judged ? Math.round((1000 * unsure) / judged) / 10 : null };
  };
  const recent = recs.slice(-SPEAKER_RECENT);
  const before = recs.slice(-2 * SPEAKER_RECENT, -SPEAKER_RECENT);
  return {
    ...pool(recent),
    n: recent.length,
    prev: before.length === SPEAKER_RECENT ? pool(before).rate : null,
    lastDay: recent.length ? recent[recent.length - 1].day : null,
    each: recs.slice(-9).map((r) => ({ day: r.day, rate: pool([r]).rate })),
  };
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

/**
 * Mac の写し（Orca の Needs you）の待ち日数を「今まで」にそろえる。写しは朝に1回なので、
 * そのままだとデスク（今の時点で数える）より最大1日近く短く出る。写した時刻から今までを足す。
 * 写した時刻が読めない時はそのまま返す。
 */
export function ageSnapshotDays(days: number[], generatedAt: string | null | undefined, nowMs: number): number[] {
  const t = generatedAt ? Date.parse(generatedAt) : NaN;
  if (Number.isNaN(t) || nowMs <= t) return [...days];
  const add = (nowMs - t) / DAY;
  return days.map((d) => Math.round((d + add) * 10) / 10);
}

export type OrcaWaitItem = { n: number; days: number };
export type OrcaWait = {
  /** 待ち日数（今まで）。Needs you の1件につき1つ */
  days: number[];
  /** アイテムの番号つき（新しい写しから数えた時だけ入る。古い順） */
  items: OrcaWaitItem[];
  /** どの写しから数えたか: keys＝キー盤の写し（5分おき）／mac＝朝の写し */
  from: "keys" | "mac";
  /** その写しの時刻（読めなければ null） */
  at: string | null;
};

/**
 * Orca の Needs you（松野さんの判断待ち）を、手元にある一番新しい写しから数える（4者協議の締めの分 C2）。
 * 朝の写し（kpi_mac_sources）だけだと、アイテム・Watch DM・通勤ブリーフなど他の入口で答えた物が次の朝まで残る。
 * キー盤の写し（kpi_key_board・5分おき）が朝の写しより新しければ、そちらの「今 Needs you の物」だけを数える
 * （答えて Needs you でなくなった物は、次の読み込みで消える）。数え方は朝の写しと同じ（最後に動いた時刻から今まで）。
 * どちらも無ければ null（0件と偽らない）。
 */
export function orcaWaitNow(
  mac: { days: number[] | null | undefined; generatedAt: string | null | undefined },
  keys: { generated_at_ms: number; items: { n: number; s: string; at: number }[] } | null | undefined,
  nowMs: number,
): OrcaWait | null {
  const macOk = Array.isArray(mac.days);
  const macAt = mac.generatedAt ? Date.parse(mac.generatedAt) : NaN;
  const keysOk = !!keys && Number.isFinite(keys.generated_at_ms) && keys.generated_at_ms > 0;
  if (keysOk && (!macOk || Number.isNaN(macAt) || (keys as { generated_at_ms: number }).generated_at_ms > macAt)) {
    const k = keys as { generated_at_ms: number; items: { n: number; s: string; at: number }[] };
    const seen = new Set<number>();
    const items: OrcaWaitItem[] = [];
    for (const it of k.items) {
      if (it.s !== "needs_you" || !(it.at > 0) || seen.has(it.n)) continue;
      seen.add(it.n);
      items.push({ n: it.n, days: Math.max(0, Math.round(((nowMs - it.at) / DAY) * 10) / 10) });
    }
    items.sort((a, b) => b.days - a.days || a.n - b.n);
    return { days: items.map((i) => i.days).sort((a, b) => a - b), items, from: "keys", at: new Date(k.generated_at_ms).toISOString() };
  }
  if (!macOk) return null;
  return { days: ageSnapshotDays(mac.days as number[], mac.generatedAt, nowMs), items: [], from: "mac", at: Number.isNaN(macAt) ? null : (mac.generatedAt as string) };
}

export type DeskWaitRow = TwinRow & {
  lane?: string | null;
  from_email?: string | null;
  created_at?: string | null;
  payload?: Record<string, unknown> | null;
};

/**
 * デスクの確認待ちに数える行。業者返信の行と、人が見なくてよい行（lib/deskWorthy）は除く。
 * 取込の経路が違う同じメール（lib/mailTwin の双子）は1件に数え、先に届いた方を残す（アイテム589）。
 * Python の写し: scripts/jarvis_kpi_mac_push.py desk_wait_days（直すときは両方直す）。
 */
export function deskWaitRows(rows: DeskWaitRow[]): DeskWaitRow[] {
  const kept: DeskWaitRow[] = [];
  for (const r of [...rows].sort((a, b) => String(a.created_at || "").localeCompare(String(b.created_at || "")))) {
    if (String(r.id || "").startsWith("re-vendor-") || r.payload?.re_vendor_reply || !deskWorthy(r)) continue;
    if (kept.some((k) => sameMailTwin(k, r))) continue;
    kept.push(r);
  }
  return kept;
}

export function waitStats(days: number[]) {
  return { n: days.length, median: median(days), over3: days.filter((d) => d > 3).length };
}

/** 判断待ちの合算（Orca＋デスク）の中央値を残す metric。Orca だけの kpi_wait_median_days とは物差しが違うので混ぜない */
export const WAIT_ALL_METRIC = "kpi_wait_median_all_days";
export const WAIT_NO_PREV_NOTE = "前週比なし（集計の元を増やしたため）";

/**
 * 判断待ちの前週の値。今の値が合算（Orca・デスク両方読めた）で、前週にも合算の記録がある時だけ比べる。
 * 基準が違う（Orca だけ・合算の記録がまだ無い）時は prev を出さず note を返す。
 */
export function waitPrev(allWeekly: (number | null)[], curIsAll: boolean): { prev: number | null; note: string | null } {
  const p = allWeekly.length > 1 ? allWeekly[allWeekly.length - 2] : null;
  if (curIsAll && p != null) return { prev: p, note: null };
  return { prev: null, note: WAIT_NO_PREV_NOTE };
}

/* ---------- 3. 買い進めの手数 ---------- */

/**
 * 週（月曜始まり・日本時間）ごとの範囲。from 以上・to 未満（ISO）。最後の週は to=null（今まで）。
 * 行を全部読むと Supabase の1回の上限（1000行）で切れるので、週ごとに件数だけ数える（count=exact・head）ために使う。
 */
export function weekRangesJst(weeks: string[]): { week: string; from: string; to: string | null }[] {
  return weeks.map((w, i) => ({
    week: w,
    from: new Date(Date.parse(`${w}T00:00:00+09:00`)).toISOString(),
    to: i + 1 < weeks.length ? new Date(Date.parse(`${weeks[i + 1]}T00:00:00+09:00`)).toISOString() : null,
  }));
}

/** 見送り（status=passed）以外。status が空の行も「残った」に数える（PostgREST の or 条件） */
export const DEAL_KEPT_FILTER = "status.is.null,status.neq.passed";

export type DealWeekCount = { all: number | null; kept: number | null; inq: number | null };

/** 週ごとの件数（取り込み全件・見送らず残った・問合せ）。1つでも読めない数があれば failed（0 と偽らない） */
export function buyFunnelFromCounts(counts: DealWeekCount[]) {
  const failed = counts.some((c) => c.all == null || c.kept == null || c.inq == null);
  return {
    failed,
    all: counts.map((c) => c.all ?? 0),
    kept: counts.map((c) => c.kept ?? 0),
    inq: counts.map((c) => c.inq ?? 0),
  };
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

/* ---------- 月 CF への道筋（アイテム458 B） ---------- */

export const CF_PATH_TARGET_YEARS = "2029〜2030年"; // 3〜4年で月50万（2026-12 松野さん）

/**
 * 目標までの残り＝目標 − 済んだ月の平均。到達の月は見積もらない（単月の一時の出費が傾きを作り、当てにならないため）。
 * perDealYen（設定値）があれば「あと何件」＝足りない額÷1件あたりの目安。設定が無ければ null（出さない）。
 */
export function cfGap(avg: number, target: number, perDealYen: number | null) {
  const gap = Math.max(0, target - avg);
  return { reached: gap === 0, gap, deals: perDealYen && perDealYen > 0 ? Math.ceil(gap / perDealYen) : null };
}

/* ---------- 週1の1問（アイテム458 C） ---------- */

export const CHECKIN_AREAS: { key: string; label: string }[] = [
  { key: "space", label: "宇宙" },
  { key: "realestate", label: "不動産" },
  { key: "ai_team", label: "AIチーム" },
  { key: "ai_consult", label: "AIコンサル" },
  { key: "family_health", label: "家族・健康" },
];

export type CheckinRow = { week_start: string; alloc: Record<string, number> | null; space_step: boolean | null };

/** 週ごとの領域別の割合（%）。行が無い週は null。合計が0なら null */
export function checkinShares(rows: CheckinRow[], weeks: string[], key: string): (number | null)[] {
  return weeks.map((w) => {
    const r = rows.find((x) => x.week_start === w);
    const a = r?.alloc || {};
    const total = Object.values(a).reduce((s, v) => s + (Number(v) || 0), 0);
    return r && total > 0 ? Math.round((1000 * (Number(a[key]) || 0)) / total) / 10 : null;
  });
}

/** 宇宙に一歩進んだ週の連続（新しい週から。今週がまだ空なら先週から数える）。空の週・聞けなかった週で切れる */
export function spaceStepStreak(rows: CheckinRow[], weeks: string[]): number {
  let i = weeks.length - 1;
  const at = (w: string) => rows.find((x) => x.week_start === w);
  if (!at(weeks[i])) i -= 1;
  let n = 0;
  for (; i >= 0; i--) {
    if (at(weeks[i])?.space_step === true) n += 1;
    else break;
  }
  return n;
}
