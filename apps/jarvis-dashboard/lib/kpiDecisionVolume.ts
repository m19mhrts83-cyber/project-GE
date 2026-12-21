/**
 * KPI タブ「判断の量」（アイテム580）の数え方。純関数だけ（読みは app/kpi/page.tsx、Orca の数の送り元は Mac の scripts/jarvis_kpi_decision_volume.py）。
 * 多いほど良い数ではない。見るのは ①松野さんの判断が要る所で答えられているか（答えた数・待ちの数と日数）②どれくらい対応しているか。
 * 取れない入口は 0 にせず「未接続」と分けて出す。
 */
import { decisionWho, weekStartJst, type DecisionRow } from "./kpi.ts";

const DAY = 86_400_000;
const JST_MS = 9 * 3_600_000;

/** 松野さんの判断の入口 */
export type OwnerEntry = "item_button" | "item_text" | "slack" | "chat" | "screen" | "other";

export const ENTRY_LABEL: Record<OwnerEntry, string> = {
  item_button: "アイテムのボタン",
  item_text: "アイテムの文（その他・コメント）",
  slack: "Slack／Watch DM",
  chat: "チャット・音声",
  screen: "画面のボタン（デスク・Loopware 等）",
  other: "その他",
};

export const ENTRY_ORDER: OwnerEntry[] = ["item_button", "item_text", "slack", "chat", "screen", "other"];

const SLACK_SURFACES = new Set(["slack", "slack_watch", "slack_dm", "slack_feedback"]);
const CHAT_SURFACES = new Set(["orca_chat", "commute_voice"]);
const SCREEN_SOURCES = new Set(["loopware", "dashboard", "kurashift", "app"]);

/** 松野さんの行がどの入口から来たか（decisionWho が owner の行だけに使う） */
export function ownerEntry(r: DecisionRow): OwnerEntry {
  const s = (r.surface || "").toLowerCase();
  const src = (r.source || "").toLowerCase();
  if (s === "orca_item") return (r.pkind || "").toLowerCase() === "button" ? "item_button" : "item_text";
  if (SLACK_SURFACES.has(s) || src === "slack" || src === "slack_button") return "slack";
  if (CHAT_SURFACES.has(s)) return "chat";
  if (SCREEN_SOURCES.has(src)) return "screen";
  return "other";
}

/** AI（ボット・スクリプト）が決めて事後報告した行の主。社員番号 → 出どころ → 入口の順 */
export function aiActor(r: DecisionRow): string {
  return (r.employee || r.origin || r.sd || r.surface || "不明").trim() || "不明";
}

/** JST の日付（YYYY-MM-DD） */
export function dayJst(ms: number): string {
  return new Date(ms + JST_MS).toISOString().slice(0, 10);
}

/** 今日を含めて n 日（古い→新しい） */
export function lastDays(nowMs: number, n: number): string[] {
  const today = Date.parse(`${dayJst(nowMs)}T00:00:00Z`);
  return Array.from({ length: n }, (_, i) => new Date(today - (n - 1 - i) * DAY).toISOString().slice(0, 10));
}

export type DayDecisions = {
  day: string;
  owner: number;
  ai: number;
  byEntry: Record<OwnerEntry, number>;
  byAi: Record<string, number>;
};

const zeroEntries = (): Record<OwnerEntry, number> => ({ item_button: 0, item_text: 0, slack: 0, chat: 0, screen: 0, other: 0 });

/** 判断ログ（owner_decisions）を日ごとに、松野さん（入口別）と AI（主別）に分ける。どちらとも言えない行は数えない */
export function dailyDecisions(rows: DecisionRow[], days: string[]): DayDecisions[] {
  const idx = new Map(days.map((d, i) => [d, i]));
  const out: DayDecisions[] = days.map((day) => ({ day, owner: 0, ai: 0, byEntry: zeroEntries(), byAi: {} }));
  for (const r of rows) {
    const t = Date.parse(r.decided_at);
    if (Number.isNaN(t)) continue;
    const i = idx.get(dayJst(t));
    if (i == null) continue;
    const who = decisionWho(r);
    if (who === "owner") {
      out[i].owner += 1;
      out[i].byEntry[ownerEntry(r)] += 1;
    } else if (who === "bot") {
      out[i].ai += 1;
      const a = aiActor(r);
      out[i].byAi[a] = (out[i].byAi[a] || 0) + 1;
    }
  }
  return out;
}

export type DecisionSum = { owner: number; ai: number; share: number | null; byEntry: Record<OwnerEntry, number>; byAi: Record<string, number> };

/** 日の範囲の合計。松野さんの判断の割合＝松野さん÷（松野さん＋AI） */
export function sumDecisions(days: DayDecisions[]): DecisionSum {
  const byEntry = zeroEntries();
  const byAi: Record<string, number> = {};
  let owner = 0;
  let ai = 0;
  for (const d of days) {
    owner += d.owner;
    ai += d.ai;
    for (const k of ENTRY_ORDER) byEntry[k] += d.byEntry[k];
    for (const [k, v] of Object.entries(d.byAi)) byAi[k] = (byAi[k] || 0) + v;
  }
  return { owner, ai, share: owner + ai ? Math.round((100 * owner) / (owner + ai)) : null, byEntry, byAi };
}

/* ---------- Orca の問い（Mac の送り元から metrics kpi_decision_ask_day） ---------- */

export type AskDay = {
  day: string;
  asked: number;
  questions?: number;
  answered: number;
  answered_button?: number;
  answered_text?: number;
  skipped?: number;
  superseded?: number;
  latency_h?: number[];
  latency_median_h?: number | null;
  rec_n?: number;
  rec_hit?: number;
};

/** 日ごとに並べる。届いていない日は null（0 と偽らない） */
export function askSeries(rows: { recorded_at: string; payload: AskDay | null }[], days: string[]): (AskDay | null)[] {
  const m = new Map(rows.filter((r) => r.payload).map((r) => [String(r.recorded_at).slice(0, 10), r.payload as AskDay]));
  return days.map((d) => m.get(d) ?? null);
}

export function median(xs: number[]): number | null {
  if (!xs.length) return null;
  const s = [...xs].sort((a, b) => a - b);
  const h = Math.floor(s.length / 2);
  return s.length % 2 ? s[h] : Math.round(((s[h - 1] + s[h]) / 2) * 10) / 10;
}

export type AskSum = { days: number; asked: number; answered: number; button: number; text: number; skipped: number; superseded: number; latencyMedianH: number | null; recN: number; recHit: number };

/** 届いた日だけの合計（days＝届いた日数）。届いた日が無ければ null */
export function sumAsks(xs: (AskDay | null)[]): AskSum | null {
  const got = xs.filter((x): x is AskDay => x != null);
  if (!got.length) return null;
  const s = (f: (x: AskDay) => number | undefined) => got.reduce((a, x) => a + (f(x) ?? 0), 0);
  return {
    days: got.length,
    asked: s((x) => x.asked),
    answered: s((x) => x.answered),
    button: s((x) => x.answered_button),
    text: s((x) => x.answered_text),
    skipped: s((x) => x.skipped),
    superseded: s((x) => x.superseded),
    latencyMedianH: median(got.flatMap((x) => x.latency_h ?? [])),
    recN: s((x) => x.rec_n),
    recHit: s((x) => x.rec_hit),
  };
}

/** 日ごとの値を週（月曜始まり・JST）ごとに足す */
export function weekBuckets(days: string[]): { week: string; idx: number[] }[] {
  const out: { week: string; idx: number[] }[] = [];
  days.forEach((d, i) => {
    const w = weekStartJst(Date.parse(`${d}T12:00:00+09:00`));
    const last = out[out.length - 1];
    if (last && last.week === w) last.idx.push(i);
    else out.push({ week: w, idx: [i] });
  });
  return out;
}

/* ---------- 任せる候補 ---------- */

export type RecGroup = { key: string; n: number; hit: number };

export type VolumeMeta = {
  generated_at?: string;
  orca?: {
    ok?: boolean;
    error?: string;
    items_seen?: number;
    asks_seen?: number;
    pending?: { n: number; oldest_days: number | null; over3: number; pending_asks?: number };
    rec30?: { bot?: RecGroup[]; kind?: RecGroup[] };
  };
  last_error?: { at: string; error?: string };
};

export function parseVolumeMeta(v: string | null | undefined): VolumeMeta | null {
  if (!v) return null;
  try {
    const o = JSON.parse(v);
    return o && typeof o === "object" ? (o as VolumeMeta) : null;
  } catch {
    return null;
  }
}

/** 仮の線（土曜の KPI 見直しで松野さんが決める） */
export const DELEGATE_MIN_N = 10;
export const DELEGATE_MIN_RATE = 90;
export const WAIT_LIMIT_DAYS = 3;

/**
 * 「AI に任せてよさそう」の候補: 件数が DELEGATE_MIN_N 以上で、おすすめ通りに選ばれた率が DELEGATE_MIN_RATE% 以上の種類。
 * 率の高い順（同じなら件数の多い順）に top 件。「その他」は種類が決まらないので候補にしない。候補を出すだけで、決めるのは松野さん。
 */
export function delegationCandidates(groups: RecGroup[] | undefined, top = 3, minN = DELEGATE_MIN_N, minRate = DELEGATE_MIN_RATE) {
  return (groups || [])
    .filter((g) => g.key !== "その他" && g.n >= minN)
    .map((g) => ({ ...g, rate: Math.round((1000 * g.hit) / g.n) / 10 }))
    .filter((g) => g.rate >= minRate)
    .sort((a, b) => b.rate - a.rate || b.n - a.n)
    .slice(0, top);
}

export function recRate(g: { n: number; hit: number }): number | null {
  return g.n ? Math.round((1000 * g.hit) / g.n) / 10 : null;
}
