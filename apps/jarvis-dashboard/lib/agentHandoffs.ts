/**
 * 4者（大佐・番頭・ホーク・ジュゲム）の交代の今と履歴（/agent-handoffs）。
 * 行は Supabase agent_handoffs（scripts/agent_handoff_log.py か REST で追加だけ）。
 * 当番の決まりは #ai-hub 12/6 の4者合意（49_ の R13）。ここは純粋関数だけ（テスト用）。
 */

export const AGENTS = ["大佐", "番頭", "ホーク", "ジュゲム"] as const;
export type AgentName = (typeof AGENTS)[number];

export type HandoffRow = {
  id: number;
  happened_at: string;
  kind: "handoff" | "presence";
  task: string | null;
  from_agent: string;
  to_agent: string | null;
  model: string | null;
  reason: string | null;
  result: string | null;
  until_at: string | null;
  is_test: boolean;
};

export type UsageNow = {
  /** 使用率（%）。読めない時は null */
  pct: number | null;
  /** 値を読んだ時刻（ISO） */
  observed_at: string | null;
  resets_at: string | null;
  /** アプリのキャッシュの期限（ホークだけ。ISO） */
  expires_at?: string | null;
  label: string;
};

export type Presence = {
  agent: AgentName;
  absent: boolean;
  why: string;
  /** 手で書いた不在（presence 行）か、残量から決めたか */
  by: "log" | "usage" | "default";
  until_at: string | null;
};

const DAY = 86_400_000;
/** presence 行の有効時間（戻りの見込みが無い時） */
const PRESENCE_TTL = DAY;
/** 残量の値がこれより古い時は不在の判断に使わない（ai-usage と同じ3時間に、ホークはアプリの都合で48時間） */
const USAGE_STALE_MS: Record<string, number> = { ホーク: 48 * 3600_000, ジュゲム: 3 * 3600_000 };
/** 別の目線にホークを呼ぶのは残り20%以上の時（使用80%以下） */
export const HAWK_SECOND_VIEW_MAX_USED = 80;
/** Codex 残り10%以下（使用90%以上）なら ChatGPT 枠はジュゲム専用 */
export const CODEX_RESERVE_USED = 90;

/** これより前に測った値は「古い値」（scripts/grok_usage.py の STALE_DAYS と同じ） */
export const USAGE_OLD_DAYS = 7;

/**
 * 値が「古い値」になる理由（空なら古くない）。推測で埋めないため、画面は値と測った時刻とこの理由を並べる。
 * 決まりは scripts/grok_usage.py の freshness と同じ: 測った時刻が不明／7日より前／期限切れ／週のリセット後。
 */
export function staleReasons(
  u: { observed_at?: string | null; resets_at?: string | null; expires_at?: string | null } | undefined,
  nowMs: number,
): string[] {
  if (!u) return ["値なし"];
  const out: string[] = [];
  const obs = u.observed_at ? Date.parse(u.observed_at) : NaN;
  if (Number.isNaN(obs)) out.push("測った時刻が不明");
  else if (nowMs - obs > USAGE_OLD_DAYS * DAY) out.push(`${USAGE_OLD_DAYS}日より前に測った値`);
  const exp = u.expires_at ? Date.parse(u.expires_at) : NaN;
  if (!Number.isNaN(exp) && nowMs > exp) out.push("アプリの期限切れ");
  const rst = u.resets_at ? Date.parse(u.resets_at) : NaN;
  if (!Number.isNaN(rst) && nowMs > rst) out.push("週のリセット後（前の週の値）");
  return out;
}

function fresh(u: UsageNow | undefined, agent: string, nowMs: number): boolean {
  if (!u || u.pct == null || !u.observed_at) return false;
  if (staleReasons(u, nowMs).length) return false;
  const lim = USAGE_STALE_MS[agent] ?? 3 * 3600_000;
  return nowMs - Date.parse(u.observed_at) <= lim;
}

/**
 * 各者の在・不在。優先は「有効な presence 行」→「残量100%（制限中）」→「在（ふだん）」。
 * 読めない残量は不在にしない（読み取り失敗を不在と扱わない）。
 */
export function presenceNow(
  rows: HandoffRow[],
  usage: Partial<Record<AgentName, UsageNow>>,
  nowMs: number,
): Presence[] {
  const latest = new Map<string, HandoffRow>();
  for (const r of rows) {
    if (r.kind !== "presence" || r.is_test) continue;
    const prev = latest.get(r.from_agent);
    if (!prev || Date.parse(r.happened_at) > Date.parse(prev.happened_at)) latest.set(r.from_agent, r);
  }
  return AGENTS.map((agent) => {
    const p = latest.get(agent);
    if (p) {
      const t = Date.parse(p.happened_at);
      const end = p.until_at ? Date.parse(p.until_at) : t + PRESENCE_TTL;
      if (p.result === "absent" && nowMs < end) {
        return { agent, absent: true, why: p.reason || "不在の記録", by: "log", until_at: p.until_at };
      }
      if (p.result === "present" && nowMs - t < PRESENCE_TTL) {
        return { agent, absent: false, why: p.reason || "戻った記録", by: "log", until_at: null };
      }
    }
    const u = usage[agent];
    if (fresh(u, agent, nowMs) && (u!.pct as number) >= 100) {
      return { agent, absent: true, why: `${u!.label} 使用100%（制限中）`, by: "usage", until_at: u!.resets_at };
    }
    return { agent, absent: false, why: "ふだんどおり", by: "default", until_at: null };
  });
}

export type DutyLine = { task: string; who: string; note?: string };

/** 今日の当番（4者合意の決まりをそのまま当てる）。 */
export function dutyToday(
  pres: Presence[],
  usage: Partial<Record<AgentName, UsageNow>>,
  nowMs: number,
): { headline: string; lines: DutyLine[]; notes: string[] } {
  const away = new Set(pres.filter((p) => p.absent).map((p) => p.agent));
  const hawk = away.has("ホーク");
  const jugem = away.has("ジュゲム");
  const hu = usage["ホーク"];
  const hawkRoom = fresh(hu, "ホーク", nowMs) && (hu!.pct as number) <= HAWK_SECOND_VIEW_MAX_USED;
  const lines: DutyLine[] = [];
  const notes: string[] = [];

  let headline = "ふだん：大佐＋番頭で回す。ホークとジュゲムは判断を変えそうな時だけ1回呼ぶ";
  if (hawk && jugem) {
    headline = "ホークとジュゲムが不在：大佐＋番頭で回す。割れたら大佐が決める";
  } else if (hawk || jugem) {
    headline = `${hawk ? "ホーク" : "ジュゲム"}が不在：下の代わりで回す`;
  }

  if (hawk) {
    lines.push({ task: "S1", who: "Orca" }, { task: "S2・S9", who: "番頭" });
  } else {
    lines.push({ task: "S1・S2・S9", who: "ホーク" });
  }
  if (jugem) {
    lines.push({ task: "食い違いチェック", who: "番頭" });
    if (!hawk && hawkRoom) {
      lines.push({ task: "別の目線", who: "ホーク", note: "残り20%以上" });
    } else {
      lines.push({
        task: "別の目線",
        who: "大佐",
        note: hawk
          ? "ホークも不在"
          : hu?.pct == null
            ? "ホークの残量が読めない"
            : !fresh(hu, "ホーク", nowMs)
              ? "ホークの残量が古い値"
              : "ホークの残りが20%未満",
      });
    }
  } else {
    lines.push({ task: "食い違いチェック・別の目線", who: "ジュゲム" });
  }
  if (away.has("大佐") || away.has("番頭")) {
    notes.push("大佐か番頭が不在の記録があります。決まりに無い組み合わせなので、残った方が #ai-hub で知らせて決める");
  }
  const ju = usage["ジュゲム"];
  if (fresh(ju, "ジュゲム", nowMs) && (ju!.pct as number) >= CODEX_RESERVE_USED) {
    notes.push(`Codex（ChatGPT）の残りが10%以下（使用${Math.round(ju!.pct as number)}%）：ChatGPT 枠はジュゲム専用。Codex へ振らない`);
  }
  return { headline, lines, notes };
}

/** JST の ISO 週ラベル（2026-W49）。 */
export function weekLabel(ms: number): string {
  const d = new Date(ms + 9 * 3600_000);
  const day = (d.getUTCDay() + 6) % 7; // 月=0
  const thu = new Date(Date.UTC(d.getUTCFullYear(), d.getUTCMonth(), d.getUTCDate() - day + 3));
  const y = thu.getUTCFullYear();
  const jan4 = new Date(Date.UTC(y, 0, 4));
  const w = 1 + Math.round(((thu.getTime() - jan4.getTime()) / DAY - 3 + ((jan4.getUTCDay() + 6) % 7)) / 7);
  return `${y}-W${String(w).padStart(2, "0")}`;
}

/** 週ごとの交代の回数（古い順・試しは除く）。 */
export function weeklyCounts(rows: HandoffRow[], nowMs: number, weeks = 8): { week: string; count: number }[] {
  const labels: string[] = [];
  for (let i = weeks - 1; i >= 0; i--) labels.push(weekLabel(nowMs - i * 7 * DAY));
  const c = new Map(labels.map((l) => [l, 0]));
  for (const r of rows) {
    if (r.kind !== "handoff" || r.is_test) continue;
    const l = weekLabel(Date.parse(r.happened_at));
    if (c.has(l)) c.set(l, (c.get(l) || 0) + 1);
  }
  return labels.map((week) => ({ week, count: c.get(week) || 0 }));
}

export type HandoffWeekly = {
  generated_at: string;
  week: string;
  this_week: { count: number; failed: number; reasons: { reason: string; count: number }[] };
  repeats: { reason: string; this_week: number; prev_week: number }[];
  suggestions: string[];
};

export function parseHandoffWeekly(raw: string | null | undefined): HandoffWeekly | null {
  if (!raw) return null;
  try {
    const p = JSON.parse(raw);
    return p && Array.isArray(p.suggestions) ? (p as HandoffWeekly) : null;
  } catch {
    return null;
  }
}

export const RESULT_LABEL: Record<string, string> = {
  done: "済み",
  partial: "一部",
  failed: "うまくいかず",
  skipped: "見送り",
  absent: "不在",
  present: "戻った",
};

// ------------------------------------------------------------------ S1 取込の到着時刻
// 117 の代行判断は S1 の後に「取込が来たか」で見る（12/6 #ai-hub）。元は KURASHIFT kurashift_re_deals の
// [Grok調査] 行の created_at（取込の時刻に近い値。重複の統合などで実際の到着とずれることがある）。
// 行が無い日は「取込なし」で、届いた時刻は不明のまま（推測で埋めない）。

export type S1ArrivalDay = {
  date: string; // JST YYYY-MM-DD
  weekday: string;
  count: number;
  first: string | null; // JST HH:MM
  last: string | null;
};

const WEEKDAYS = ["日", "月", "火", "水", "木", "金", "土"];

function jstParts(ms: number) {
  const d = new Date(ms + 9 * 3600_000);
  const date = d.toISOString().slice(0, 10);
  return { date, weekday: WEEKDAYS[d.getUTCDay()], hm: d.toISOString().slice(11, 16), min: d.getUTCHours() * 60 + d.getUTCMinutes() };
}

/** 新しい日が先頭。days 日ぶん、行の無い日も入れる。 */
export function s1ArrivalsByDay(createdAts: string[], nowMs: number, days = 28): S1ArrivalDay[] {
  const by = new Map<string, number[]>();
  for (const s of createdAts) {
    const t = Date.parse(s);
    if (Number.isNaN(t)) continue;
    const k = jstParts(t).date;
    if (!by.has(k)) by.set(k, []);
    by.get(k)!.push(t);
  }
  const out: S1ArrivalDay[] = [];
  for (let i = 0; i < days; i++) {
    const p = jstParts(nowMs - i * DAY);
    const ts = (by.get(p.date) || []).sort((a, b) => a - b);
    out.push({
      date: p.date,
      weekday: p.weekday,
      count: ts.length,
      first: ts.length ? jstParts(ts[0]).hm : null,
      last: ts.length ? jstParts(ts[ts.length - 1]).hm : null,
    });
  }
  return out;
}

/** 代行の切り替え時刻の候補 = 届いた日の「初件」のうち一番遅い時刻 + 30分。届いた日が無ければ null。 */
export function s1SwitchCandidate(days: S1ArrivalDay[]): { latestFirst: string; latestDate: string; candidate: string } | null {
  let best: S1ArrivalDay | null = null;
  const toMin = (hm: string) => Number(hm.slice(0, 2)) * 60 + Number(hm.slice(3, 5));
  for (const d of days) {
    if (!d.first) continue;
    if (!best || toMin(d.first) > toMin(best.first!)) best = d;
  }
  if (!best) return null;
  const m = Math.min(toMin(best.first!) + 30, 23 * 60 + 59);
  const candidate = `${String(Math.floor(m / 60)).padStart(2, "0")}:${String(m % 60).padStart(2, "0")}`;
  return { latestFirst: best.first!, latestDate: best.date, candidate };
}
