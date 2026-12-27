/**
 * AI 使用量（/ai-usage）。Mac の scripts/jarvis_ai_usage_snapshot.py が sync_meta `ai_usage_now` に写した値を読む。
 * 値の古さと「回復時刻を過ぎたか」は、写した時ではなく画面を開いた時刻で判定し直す
 * （写してから時間がたった値を、新しい値のように見せないため）。
 */

export type AiUsageRow = {
  agent: string;
  agent_label: string;
  window: string;
  label: string;
  used_percent: number | null;
  resets_at: string | null;
  observed_at: string | null;
  note?: string | null;
};

export type AiUsageVerdict = {
  agent: string;
  level: "ok" | "keep" | "warn" | "unknown";
  title: string;
  detail: string;
  pace_percent?: number | null;
  pro_multiple?: number | null;
  streak_weeks?: number;
};

export type AiUsageHistoryEntry = { resets_at: string; peak: number; seen_at?: string | null };

export type AiUsagePayload = {
  generated_at: string;
  rows: AiUsageRow[];
  verdicts: AiUsageVerdict[];
  history: Record<string, AiUsageHistoryEntry[]>;
  assumptions?: {
    max_to_pro?: number;
    pro_ok_below?: number;
    weeks_needed?: number;
    stale_min?: number;
    status?: string;
  };
};

export type AiUsageRowView = AiUsageRow & {
  ageMin: number | null;
  /** 値が古い（判断に使えない） */
  stale: boolean;
  /** 回復時刻を過ぎた（この数字はもう前の枠のもの） */
  resetPassed: boolean;
};

const DEFAULT_STALE_MIN = 180;

export function parseAiUsage(raw: string | null | undefined): AiUsagePayload | null {
  if (!raw) return null;
  try {
    const v = JSON.parse(raw) as AiUsagePayload;
    if (!v || typeof v !== "object" || !Array.isArray(v.rows)) return null;
    return { ...v, verdicts: Array.isArray(v.verdicts) ? v.verdicts : [], history: v.history || {} };
  } catch {
    return null;
  }
}

export function viewRows(p: AiUsagePayload, nowMs: number): AiUsageRowView[] {
  const staleMin = p.assumptions?.stale_min ?? DEFAULT_STALE_MIN;
  return p.rows.map((r) => {
    const seen = r.observed_at ? Date.parse(r.observed_at) : NaN;
    const ageMin = Number.isNaN(seen) ? null : Math.max(0, Math.round((nowMs - seen) / 60000));
    const reset = r.resets_at ? Date.parse(r.resets_at) : NaN;
    return {
      ...r,
      ageMin,
      stale: ageMin == null || ageMin > staleMin,
      resetPassed: !Number.isNaN(reset) && reset <= nowMs,
    };
  });
}

/** 判断の目安も、元の値が古くなっていたら「判断できない」に落とす。 */
export function viewVerdicts(p: AiUsagePayload, rows: AiUsageRowView[]): AiUsageVerdict[] {
  const main: Record<string, string> = { claude: "weekly", codex: "weekly", cursor: "monthly" };
  return p.verdicts.map((v) => {
    if (v.level === "unknown") return v;
    const r = rows.find((x) => x.agent === v.agent && x.window === main[v.agent]);
    if (r && (r.stale || r.resetPassed)) {
      return {
        ...v,
        level: "unknown",
        title: `${r.agent_label}：値が古く、判断できません`,
        detail: `最後の値は ${r.used_percent ?? "—"}%（${ageText(r.ageMin)}）。新しい値が入ると判断が戻ります。`,
      };
    }
    return v;
  });
}

export function ageText(ageMin: number | null): string {
  if (ageMin == null) return "時刻不明";
  if (ageMin < 120) return `${ageMin}分前`;
  if (ageMin < 48 * 60) return `${Math.floor(ageMin / 60)}時間前`;
  return `${Math.floor(ageMin / 1440)}日前`;
}

/** 読めない・古い枠を名指しする1文（KPI カード用）。無ければ空文字 */
export function unreadText(rows: AiUsageRowView[]): string {
  const bad = rows.filter((r) => r.used_percent == null || r.stale);
  if (!bad.length) return "";
  return `読めない・古い枠: ${bad
    .map((r) => {
      const what = r.used_percent == null ? "読めない" : `${r.label} ${Math.round(r.used_percent)}%（${ageText(r.ageMin)}の値）`;
      return `${r.agent_label} ${what}${r.note ? `｜${r.note}` : ""}`;
    })
    .join("・")}`;
}

export function historyRows(p: AiUsagePayload, key: string, nowMs: number) {
  return (p.history[key] || [])
    .map((e) => ({ ...e, closed: Date.parse(e.resets_at) <= nowMs }))
    .sort((a, b) => Date.parse(b.resets_at) - Date.parse(a.resets_at));
}

/**
 * AI の月額を2つに分ける（2026-11-22 松野さん指定）。
 *  - tools: エージェントとして使う道具（使用量の枠がある契約）
 *  - base: AI エージェントの基盤を保つための契約（入力・連絡・保管など）
 * 契約の一覧（subscription_services）の id で決める。ここに無い id は base に入る。
 */
export const AGENT_TOOL_IDS = new Set(["claude", "cursor", "chatgpt_plus", "genspark", "grok", "gemini", "antigravity"]);

export type AiSubLite = { id: string; monthly_yen: number };

export function splitAiSubs<T extends AiSubLite>(subs: T[]) {
  const tools = subs.filter((s) => AGENT_TOOL_IDS.has(s.id));
  const base = subs.filter((s) => !AGENT_TOOL_IDS.has(s.id));
  const sum = (l: T[]) => l.reduce((a, s) => a + Number(s.monthly_yen || 0), 0);
  return { tools, base, toolsTotal: sum(tools), baseTotal: sum(base), total: sum(subs) };
}

/* ---------- 燃料計（KPI ボード「AI と育ち」・直し v2 の 5段目・アイテム592） ---------- */

/** 残りがこれ以下なら「尽きた」／「少ない」（％） */
export const FUEL_EMPTY = 5;
export const FUEL_LOW = 30;

export type FuelState = "ok" | "low" | "empty" | "unknown";
export type FuelSlot = "short" | "long";

export type Fuel = {
  slot: FuelSlot;
  /** 5時間枠・週枠・月枠 など（元の行の呼び名） */
  label: string;
  /** 残り％＝100 − 使用率。取れない時は null（画面は「不明」） */
  remain: number | null;
  state: FuelState;
  /** 回復時刻（ISO）。無ければ null */
  resetsAt: string | null;
  /** 不明の理由（値が無い・値が古い・回復時刻を過ぎた） */
  why: string | null;
};

export type FuelGauge = {
  agent: string;
  label: string;
  /** 5時間枠（短い枠）と 週枠・月枠（長い枠）。その AI に無い枠は null */
  short: Fuel | null;
  long: Fuel | null;
  state: FuelState;
  /** 今使えるかの1行（どの枠が尽きているかを名指しする） */
  verdict: string;
};

const SLOT_OF: Record<string, FuelSlot> = { five_hour: "short", session: "short", weekly: "long", monthly: "long" };
const STATE_RANK: Record<FuelState, number> = { ok: 0, low: 1, empty: 2, unknown: 3 };

function fuelOf(r: AiUsageRowView, slot: FuelSlot): Fuel {
  const base = { slot, label: r.label, resetsAt: r.resets_at ?? null };
  if (r.used_percent == null || !Number.isFinite(r.used_percent)) return { ...base, remain: null, state: "unknown", why: "値が取れていない" };
  if (r.resetPassed) return { ...base, remain: null, state: "unknown", why: "回復時刻を過ぎた（回復済みのはず。新しい値を待っている）" };
  if (r.stale) return { ...base, remain: null, state: "unknown", why: "値が古い" };
  const remain = Math.max(0, Math.min(100, Math.round(100 - r.used_percent)));
  return { ...base, remain, state: remain <= FUEL_EMPTY ? "empty" : remain <= FUEL_LOW ? "low" : "ok", why: null };
}

/** 同じ枠に行が複数ある時（モデル別の週枠など）は、一番きつい物を出す。取れた値を、不明より先に見る */
function tighter(a: Fuel | null, b: Fuel): Fuel {
  if (!a) return b;
  if (a.remain == null) return b.remain == null ? a : b;
  if (b.remain == null) return a;
  return b.remain < a.remain ? b : a;
}

/**
 * AI ごとに、5時間枠と週枠（月枠）を分けて残りを出す。どちらかが尽きていれば、もう片方に余裕があっても「使えない」。
 * 並びは 使える（きつい方の残りが多い順）→ 少ない → 尽きた → 不明。
 */
export function fuelGauges(rows: AiUsageRowView[]): FuelGauge[] {
  const by = new Map<string, FuelGauge>();
  for (const r of rows) {
    const slot = SLOT_OF[r.window.split(":")[0]];
    const g = by.get(r.agent) ?? { agent: r.agent, label: r.agent_label, short: null, long: null, state: "unknown" as FuelState, verdict: "" };
    if (slot) g[slot] = tighter(g[slot], fuelOf(r, slot));
    by.set(r.agent, g);
  }
  const out = [...by.values()].map((g) => {
    const slots = [g.short, g.long].filter((f): f is Fuel => f != null);
    const known = slots.filter((f) => f.remain != null);
    const empty = known.filter((f) => f.state === "empty");
    const low = known.filter((f) => f.state === "low");
    const unknown = slots.filter((f) => f.remain == null);
    const room = known.filter((f) => f.state !== "empty");
    let state: FuelState;
    let verdict: string;
    if (empty.length) {
      state = "empty";
      // 片方に余裕があっても、尽きた枠があれば使えない（どの枠かを名指しする）
      verdict = `使えない: ${empty.map((f) => f.label).join("・")}が尽きている${room.length ? `（${room.map((f) => `${f.label}は残り ${f.remain}%`).join("・")}でも使えない）` : ""}`;
    } else if (!known.length) {
      state = "unknown";
      verdict = slots.length ? "不明: 残りが取れていない" : "不明: 枠の記録が無い";
    } else if (low.length) {
      state = "low";
      verdict = `残り少ない: ${low.map((f) => `${f.label} ${f.remain}%`).join("・")}`;
    } else {
      state = "ok";
      verdict = `使える: きつい方で残り ${Math.min(...known.map((f) => f.remain as number))}%`;
    }
    if (unknown.length && known.length) verdict += `（${unknown.map((f) => f.label).join("・")}は不明）`;
    return { ...g, state, verdict };
  });
  const tight = (g: FuelGauge) => Math.min(...[g.short, g.long].map((f) => (f?.remain == null ? 101 : f.remain)));
  return out
    .map((g, i) => ({ g, i }))
    .sort((a, b) => STATE_RANK[a.g.state] - STATE_RANK[b.g.state] || tight(b.g) - tight(a.g) || a.i - b.i)
    .map((x) => x.g);
}

/** 回復時刻を「12/24 15:20」の形で（日本時間）。無ければ null */
export function fuelResetText(iso: string | null): string | null {
  const t = iso ? Date.parse(iso) : NaN;
  if (Number.isNaN(t)) return null;
  return new Intl.DateTimeFormat("ja-JP", { timeZone: "Asia/Tokyo", month: "numeric", day: "numeric", hour: "2-digit", minute: "2-digit" }).format(t);
}
