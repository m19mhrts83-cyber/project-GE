/**
 * KPI タブ（/kpi・アイテム366）の計算。画面は読むだけで、数字は既存の置き場から取る。
 *  - 判断の割合 … owner_decisions（松野さん／ボットを分ける）
 *  - 社員づくりのペース … data/agentTeamChanges.json（registry の週ごとの差）
 *  - AI 使用量 … sync_meta.ai_usage_now（/ai-usage と同じ）
 *  - 定時実行の健全さ … metrics(agent_weekly_activity)
 *  - 大家業 CF … metrics(cashflow)。金額はコードに書かず、ログイン後の画面だけに出す
 *  - Zaim 連携 … sync_meta.kpi_zaim_link と metrics(kpi_zaim_link_ok_ratio)（scripts/jarvis_zaim_link_kpi.py）
 * 取れない KPI は「未接続」、別件で協議中の物は「準備中」、数える物がまだ始まっていない物は「段階前」と出す（0 と偽らない）。
 */

export type KpiState = "behind" | "ok" | "draft" | "unconnected" | "preparing" | "before";

export type KpiCard = {
  /** An authoritative projection already evaluated this signal. */
  projectionSignal?: KpiSignal;
  id: string;
  name: string;
  /** 今の値（大きく出す） */
  value: string;
  /** 値の補足（1行） */
  detail?: string;
  /** 目標（未定なら「定義案」） */
  target: string;
  state: KpiState;
  /** 前週比（前月比）の文字。比べられなければ null */
  delta: string | null;
  /** 前週比の見出し（月で比べる物は「前月比」） */
  deltaLabel?: string;
  /** 前週比を出せない時の一言（例: 集計の元を増やしたため）。prev が無い時だけ出す */
  deltaNote?: string | null;
  /** 小さな推移（古い→新しい）。null は欠け */
  spark: (number | null)[];
  sparkLabel?: string;
  /** データの鮮度 */
  freshness: string;
  /** 古い・欠けがあるか */
  stale?: boolean;
  source: string;
  definition: string;
  /** 定義がまだ案（決めるのは松野さん） */
  draft?: boolean;
  href?: string;
  /* ---- 一目で分かる表示用（アイテム376）。無ければ文字だけのカードとして出す ---- */
  /** 大きな数字の下の小さな見出し（何の数字か） */
  valueLabel?: string;
  /** 主の数に添える数（例: 平均に添える単月）。1行 */
  subValue?: string;
  /** 計算用の今の値（前回比・達成度・悪化の連続） */
  num?: number | null;
  /** 1つ前の値（前週・前月・前回） */
  prev?: number | null;
  /** 単位（%・点・件・円 など）。% は差を pt で出す */
  unit?: string;
  digits?: number;
  /** 良し悪しの向き。up＝増えるのが良い、down＝減るのが良い */
  better?: "up" | "down";
  /** 数の目標（無ければ目標未定） */
  goal?: number | null;
  /** 推移の各点の見出し（spark と同じ長さ・ツールチップ用） */
  sparkDates?: string[];
  /**
   * 大きな数字とは別の「あわせて見る条件」が崩れている時の中身（例: 失敗 2件）。
   * 目標割れ／達成は大きな数字と目標だけで決め、これがある時は 🟡 注意にして数字の下に書く（物差しをそろえる・アイテム376）。
   */
  issue?: string | null;
  /** 元が古い・母数が少ないなどで、値の動きを良し悪しに使えない時（悪化の連続・前週比の色を付けない） */
  noTrend?: boolean;
  /** 松野さんの判断・操作待ちがある（🔴 要判断にする） */
  needsOwner?: string | null;
};

export const STATE_ORDER: Record<KpiState, number> = { behind: 0, ok: 1, draft: 2, preparing: 3, before: 4, unconnected: 5 };

export const STATE_LABEL: Record<KpiState, { text: string; tone: string }> = {
  behind: { text: "目標未達", tone: "attention" },
  ok: { text: "達成", tone: "ok" },
  draft: { text: "目標は未定", tone: "warn" },
  preparing: { text: "準備中", tone: "info" },
  before: { text: "段階前", tone: "info" },
  unconnected: { text: "未接続", tone: "info" },
};

/** 目標に届かない物を上に。同じ状態の中は元の順 */
export function sortCards(cards: KpiCard[]): KpiCard[] {
  return cards
    .map((c, i) => ({ c, i }))
    .sort((a, b) => STATE_ORDER[a.c.state] - STATE_ORDER[b.c.state] || a.i - b.i)
    .map((x) => x.c);
}

const DAY = 86_400_000;
const JST_MS = 9 * 3600_000;

/** JST の月曜始まりの週の頭（YYYY-MM-DD） */
export function weekStartJst(ms: number): string {
  const d = new Date(ms + JST_MS);
  const dow = (d.getUTCDay() + 6) % 7; // 月=0
  const start = new Date(Date.UTC(d.getUTCFullYear(), d.getUTCMonth(), d.getUTCDate() - dow));
  return start.toISOString().slice(0, 10);
}

/** 今週を含めて n 週の週頭（古い→新しい） */
export function lastWeeks(nowMs: number, n: number): string[] {
  const cur = Date.parse(`${weekStartJst(nowMs)}T00:00:00Z`);
  return Array.from({ length: n }, (_, i) => new Date(cur - (n - 1 - i) * 7 * DAY).toISOString().slice(0, 10));
}

export function deltaText(cur: number | null | undefined, prev: number | null | undefined, unit = "", digits = 0): string | null {
  if (cur == null || prev == null || !Number.isFinite(cur) || !Number.isFinite(prev)) return null;
  const d = cur - prev;
  const f = Math.abs(d).toLocaleString("ja-JP", { minimumFractionDigits: digits, maximumFractionDigits: digits });
  if (Number(Math.abs(d).toFixed(digits)) === 0) return `±0${unit}`;
  return `${d > 0 ? "+" : "−"}${f}${unit}`;
}

export function ageLabel(iso: string | null | undefined, nowMs: number): { text: string; hours: number | null } {
  if (!iso) return { text: "時刻不明", hours: null };
  const t = Date.parse(iso.length === 10 ? `${iso}T00:00:00+09:00` : iso);
  if (Number.isNaN(t)) return { text: "時刻不明", hours: null };
  const h = Math.max(0, (nowMs - t) / 3600_000);
  if (h < 2) return { text: `${Math.round(h * 60)}分前`, hours: h };
  if (h < 48) return { text: `${Math.floor(h)}時間前`, hours: h };
  return { text: `${Math.floor(h / 24)}日前`, hours: h };
}

/* ---------- 一目で分かる表示（アイテム376） ---------- */

/** 番頭さんの週次報告と同じ印。⚪ は未接続・準備中・目標未定（0 と偽らない） */
export type KpiSignal = "red" | "yellow" | "green" | "none";

export const SIGNAL_LABEL: Record<KpiSignal, { mark: string; text: string }> = {
  red: { mark: "🔴", text: "要判断" },
  yellow: { mark: "🟡", text: "注意" },
  green: { mark: "🟢", text: "順調" },
  none: { mark: "⚪", text: "未接続・未定" },
};

export const SIGNAL_ORDER: Record<KpiSignal, number> = { red: 0, yellow: 1, green: 2, none: 3 };

/** 値が良くなった(1)・悪くなった(-1)・同じ(0)。向きが無ければ null */
export function judgeChange(cur: number | null | undefined, prev: number | null | undefined, better?: "up" | "down"): -1 | 0 | 1 | null {
  if (!better || cur == null || prev == null || !Number.isFinite(cur) || !Number.isFinite(prev)) return null;
  if (cur === prev) return 0;
  return (cur > prev) === (better === "up") ? 1 : -1;
}

/** 直近から数えて、悪化が何回続いているか（欠けは飛ばす） */
export function worseningStreak(series: (number | null)[], better?: "up" | "down"): number {
  if (!better) return 0;
  const v = series.filter((x): x is number => x != null && Number.isFinite(x));
  let n = 0;
  for (let i = v.length - 1; i > 0; i--) {
    if (judgeChange(v[i], v[i - 1], better) === -1) n += 1;
    else break;
  }
  return n;
}

/** カードの悪化の連続。動きを良し悪しに使えないカード（noTrend）は 0 */
export function cardStreak(c: Pick<KpiCard, "spark" | "better" | "noTrend">): number {
  return c.noTrend ? 0 : worseningStreak(c.spark, c.better);
}

/**
 * 達成度（%）。増えるのが良い物＝今÷目標、減るのが良い物＝目標÷今。
 * 目標 0 で減るのが良い物は割合にできないので null（「あと N」で出す）。
 */
export function achievement(num: number | null | undefined, goal: number | null | undefined, better?: "up" | "down"): number | null {
  if (num == null || goal == null || !Number.isFinite(num) || !Number.isFinite(goal)) return null;
  if (better === "down") {
    if (goal === 0) return num === 0 ? 100 : null;
    return num <= 0 ? 100 : Math.round((100 * goal) / num);
  }
  if (goal === 0) return null;
  return Math.round((100 * num) / goal);
}

/** 前回比の文字・向き・良し悪し。% は pt で出す */
export function deltaInfo(c: Pick<KpiCard, "num" | "prev" | "unit" | "digits" | "better">) {
  const unit = c.unit === "%" ? "pt" : c.unit || "";
  const text = deltaText(c.num, c.prev, unit, c.digits ?? 0);
  if (text == null) return null;
  const d = (c.num as number) - (c.prev as number);
  const flat = text.startsWith("±");
  return {
    text,
    arrow: flat ? "→" : d > 0 ? "↑" : "↓",
    judge: flat ? 0 : judgeChange(c.num, c.prev, c.better),
  };
}

/** カードの大きな数字の横の「（前週比 +2件 ↑）」。前の値が無ければ null＝行ごと出さない（アイテム: 並びを静かに） */
export function deltaLine(c: Pick<KpiCard, "num" | "prev" | "unit" | "digits" | "better" | "deltaLabel">) {
  const d = deltaInfo(c);
  return d ? { text: `（${c.deltaLabel || "前週比"} ${d.text} ${d.arrow}）`, judge: d.judge } : null;
}

/**
 * カードの印。
 *  ⚪ 未接続・準備中、または数の目標が無く悪化も続いていない
 *  🔴 松野さんの判断・操作待ちがある／目標割れで2回続けて悪化／達成度 50% 未満
 *  🟡 目標割れ、または2回続けて悪化
 *  🟢 目標どおりで悪化も続いていない
 */
export function kpiSignal(c: KpiCard): KpiSignal {
  if (c.projectionSignal) return c.projectionSignal;
  if (c.state === "unconnected" || c.state === "preparing" || c.state === "before") return "none";
  if (c.needsOwner) return "red";
  const streak = cardStreak(c);
  if (c.state === "behind") {
    const a = achievement(c.num, c.goal, c.better);
    if (streak >= 2 || (a != null && a < 50)) return "red";
    return "yellow";
  }
  if (c.state === "ok") return streak >= 2 || c.issue ? "yellow" : "green";
  return streak >= 2 ? "yellow" : "none";
}

/** 🔴→🟡→🟢→⚪ の順。同じ印の中は元の順 */
export function sortBySignal<T extends KpiCard>(cards: T[]): (T & { signal: KpiSignal })[] {
  return cards
    .map((c, i) => ({ c: { ...c, signal: kpiSignal(c) }, i }))
    .sort((a, b) => SIGNAL_ORDER[a.c.signal] - SIGNAL_ORDER[b.c.signal] || a.i - b.i)
    .map((x) => x.c);
}

/* ---------- 1. 判断の割合 ---------- */

export type DecisionRow = {
  decided_at: string;
  /* 取り消し（アイテム592）: action=undone の行と、その undo_of が指す op の行は数えない（lib/decisionContract.ts の withoutUndone） */
  action?: string | null;
  op?: string | null;
  undo_of?: string | null;
  source?: string | null;
  psrc?: string | null;
  by?: string | null;
  sd?: string | null;
  /* 判断の量（アイテム580）で入口・主を分けるのに使う。無くても decisionWho は同じ */
  surface?: string | null;
  employee?: string | null;
  /** payload.kind（Orca アイテムの答えは button／free_text） */
  pkind?: string | null;
  /** payload.origin（出どころ） */
  origin?: string | null;
};

export type DecisionWho = "owner" | "bot" | "other";

const OWNER_SOURCES = new Set(["slack", "loopware", "dashboard", "kurashift"]);

/**
 * 定義案: payload.decided_by が bot、または source_detail が script_… → ボット（事後報告）。
 * payload.decided_by / payload.source / source_detail が owner、または人が押す入口（slack/loopware/dashboard/kurashift）→ 松野さん。
 * どちらでもない（DB トリガーや古い形）は数えない。
 */
export function decisionWho(r: DecisionRow): DecisionWho {
  const by = (r.by || "").toLowerCase();
  const ps = (r.psrc || "").toLowerCase();
  const sd = (r.sd || "").toLowerCase();
  if (by === "bot" || ps === "bot" || sd.startsWith("script_")) return "bot";
  // Orca のアイテム・チャット・Slack 等での松野さんの答えは script が代理で書き、source_detail="owner" を付ける（source は "script" のまま）
  if (by === "owner" || ps === "owner" || sd === "owner" || OWNER_SOURCES.has((r.source || "").toLowerCase())) return "owner";
  return "other";
}

export function decisionWeekly(rows: DecisionRow[], weeks: string[]) {
  const idx = new Map(weeks.map((w, i) => [w, i]));
  const owner = weeks.map(() => 0);
  const bot = weeks.map(() => 0);
  for (const r of rows) {
    const t = Date.parse(r.decided_at);
    if (Number.isNaN(t)) continue;
    const i = idx.get(weekStartJst(t));
    if (i == null) continue;
    const who = decisionWho(r);
    if (who === "owner") owner[i] += 1;
    else if (who === "bot") bot[i] += 1;
  }
  const share = weeks.map((_, i) => (owner[i] + bot[i] ? Math.round((100 * bot[i]) / (owner[i] + bot[i])) : null));
  return { owner, bot, share };
}

/* ---------- 3. 社員づくりのペース ---------- */

export type ChangeWeek = {
  week_start: string;
  week_end: string;
  counts: Record<string, number>;
  changes: { kind: string; to?: string; from?: string; id?: string; name?: string }[];
};

/** 定義案: 運用への格上げ = 段階が「運用確認」か「運用」へ上がった物 */
export function promotedCount(w: ChangeWeek): number {
  return (w.changes || []).filter((c) => c.kind === "up" && (c.to === "運用確認" || c.to === "運用")).length;
}

export function paceWeekly(weeks: ChangeWeek[], n = 8) {
  const asc = [...weeks].sort((a, b) => a.week_start.localeCompare(b.week_start)).slice(-n);
  return asc.map((w) => ({ week: w.week_start, end: w.week_end, created: w.counts?.created ?? 0, promoted: promotedCount(w) }));
}

/* ---------- 5. 定時実行の健全さ ---------- */

export type ActivityMetricRow = { recorded_at: string; entity: string; payload: Record<string, unknown> | null };

/**
 * 定義案: 予定回数（expected）がある社員だけで、
 *  走った割合 = Σmin(実行, 予定) ÷ Σ予定、失敗 = Σfail、走らなかった = 予定>0 なのに実行0 の社員数。
 */
export function scheduleHealth(rows: ActivityMetricRow[]) {
  const byDay = new Map<string, { exp: number; ran: number; fail: number; missed: number; agents: number }>();
  for (const r of rows) {
    const p = r.payload || {};
    const exp = typeof p.expected === "number" ? p.expected : null;
    if (exp == null || exp <= 0) continue;
    const runs = typeof p.runs === "number" ? p.runs : 0;
    const fail = typeof p.fail === "number" ? p.fail : 0;
    const d = byDay.get(r.recorded_at) || { exp: 0, ran: 0, fail: 0, missed: 0, agents: 0 };
    d.exp += exp;
    d.ran += Math.min(runs, exp);
    d.fail += fail;
    d.agents += 1;
    if (runs === 0) d.missed += 1;
    byDay.set(r.recorded_at, d);
  }
  return [...byDay.entries()]
    .sort((a, b) => a[0].localeCompare(b[0]))
    .map(([day, d]) => ({ day, ...d, rate: d.exp ? Math.round((1000 * d.ran) / d.exp) / 10 : null }));
}

/* ---------- 7. 大家業 CF ---------- */

export type CfRow = { recorded_at: string; entity: string; metric: string; value: number };
export type CfMonth = { ym: string; sum: number; corporate: number | null; personal: number | null; complete: boolean };

/** 賃貸だけの月 CF に使う metrics。家計込みの cashflow は使わない */
export const RENTAL_CF_METRICS = ["rent_income", "rental_expense"];

/**
 * 賃貸だけの月 CF（家賃 − 賃貸の経費）を法人＋個人で足す。今月（途中の月）は外す。古い→新しい。
 * - rental_expense は Zaim「賃貸経営」の支出の全部（ローン返済・修繕費・管理費・税・保険）。返した後の手残りになる。
 * - repair_expense は引かない。賃貸の修繕費は rental_expense に入っていて、repair_expense は賃貸以外の科目の修繕（自宅など）が入る枠のため。
 * - complete＝法人・個人の両方に家賃と経費の記録がある月。
 */
export function monthlyCf(rows: CfRow[], nowMs: number, n = 6): CfMonth[] {
  const curYm = new Date(nowMs + JST_MS).toISOString().slice(0, 7);
  const m = new Map<string, { corporate: number | null; personal: number | null; seen: Set<string> }>();
  for (const r of rows) {
    const ym = String(r.recorded_at).slice(0, 7);
    if (ym >= curYm) continue;
    if (r.entity !== "corporate" && r.entity !== "personal") continue;
    if (!RENTAL_CF_METRICS.includes(r.metric)) continue;
    const v = Number(r.value);
    if (r.value == null || !Number.isFinite(v)) continue;
    const e = m.get(ym) || { corporate: null, personal: null, seen: new Set<string>() };
    e[r.entity] = (e[r.entity] ?? 0) + (r.metric === "rent_income" ? v : -v);
    e.seen.add(`${r.entity}|${r.metric}`);
    m.set(ym, e);
  }
  return [...m.entries()]
    .sort((a, b) => a[0].localeCompare(b[0]))
    .slice(-n)
    .map(([ym, e]) => ({ ym, sum: (e.corporate ?? 0) + (e.personal ?? 0), corporate: e.corporate, personal: e.personal, complete: e.seen.size === 4 }));
}

/** 平均に使う月数の上限 */
export const RENTAL_AVG_MONTHS = 12;

/**
 * 済んだ月の平均（最大12か月）。古い→新しい順に、その月までの平均を並べる。単月の一時の出費で大きく振れないように、主の数はこれを使う。
 * 家賃と経費の記録が法人・個人の両方でそろった月だけを使う（経費の記録が無い月を入れると、家賃がそのまま手残りに見えるため）。
 */
export function rentalAverages(rows: CfRow[], nowMs: number) {
  const mon = monthlyCf(rows, nowMs, 1000).filter((m) => m.complete);
  return mon.map((m, i) => {
    const used = mon.slice(Math.max(0, i + 1 - RENTAL_AVG_MONTHS), i + 1);
    return { ym: m.ym, from: used[0].ym, months: used.length, avg: Math.round(used.reduce((a, x) => a + x.sum, 0) / used.length), single: m.sum };
  });
}

/* ---------- 8. Zaim 連携 ---------- */

export type ZaimStatus = "ok" | "manual_kept" | "stopped" | "manual_only" | "long_dead" | "excluded";

export type ZaimAccount = {
  name: string;
  status: ZaimStatus;
  on_list: boolean;
  age_days: number | null;
  group?: string | null;
  decision?: string | null;
  excluded_why?: string;
  not_on_screen?: boolean;
  /** 「ほか N 件」の連携で、先頭の口座だけ Zaim で非表示（他は表示中かもしれないので分母に残す） */
  hidden_partial?: boolean;
  cause?: string;
  fix?: string;
  owner?: boolean;
  owner_note?: string;
  /* ---- 2026-12-31 アイテム825（段1）で足した項目。どれも無い古い形でも画面は落とさない ---- */
  /** 名簿の id、または名簿外は x_ ＋名前の短いハッシュ（名前そのものではない） */
  key?: string;
  method?: ZaimMethod | string | null;
  last_updated?: string | null;
  /** 何をして成功か（直近30日）。止まりの行は null */
  how?: ZaimHow | null;
  /** 同意の期限。同意の台帳（段3）が入るまで null */
  consent?: ZaimConsent | null;
  /** 銀行側の停止（決めた区分 external）なら "bank" */
  blocked_by?: "bank" | null;
  stopped_since?: string | null;
  /** 誰の番か */
  turn?: ZaimTurn | null;
  hands_free?: "yes" | "no" | "unknown" | null;
};

export type ZaimMethod = "api" | "idpw" | "apikey" | "none" | "unknown";
export type ZaimTurn = "bot" | "owner" | "bank" | "undecided";
export type ZaimHow = {
  by: "human" | "bot" | "zaim_auto" | "manual" | "unknown" | string;
  action?: string | null;
  at?: string | null;
  n30?: number;
  /** observed＝見て分かった／inferred＝推定 */
  basis?: "observed" | "inferred" | null;
};
export type ZaimConsent = {
  expires_at?: string | null;
  days_left?: number | null;
  basis?: string | null;
  renew_mode?: string | null;
};

/**
 * scripts/jarvis_zaim_link_kpi.py が写す形（2026-12-08 改め: 分母＝画面の全口座）。
 * 分母 = 画面の全口座（＋名簿にあるが画面で個別に見えない口座）− 既知の連携不可 − 松野さんが解除と決めた口座。
 * 手動のみ・長期停止は松野さんが決めるまで分母に入れたまま「要判断」。
 */
export type ZaimKpi = {
  generated_at: string;
  snapshot_at?: string | null;
  bank_sync_at?: string | null;
  decisions_n?: number;
  decisions_error?: string | null;
  hidden_reason?: string | null;
  kpi: {
    ok_ratio: number | null;
    ok: number;
    linkable: number;
    stopped: number;
    manual_only?: number;
    long_dead?: number;
    needs_decision?: number;
    manual_kept?: number;
    excluded?: number;
    /** Zaim で非表示の口座（分母外。松野さん決定 2026-12-08） */
    hidden?: number;
    /** 非表示を写しから読めたか。unreadable の間は「非表示0件」と扱わない */
    hidden_status?: "ok" | "unreadable";
    max_stopped_days: number | null;
    screen_total: number;
    off_list: number;
    off_list_stopped?: number;
    owner_actions: number;
    /* ---- 2026-12-31 アイテム825（段1）。null＝測っていない／測れない。0 とは別 ---- */
    hands_free_ratio?: number | null;
    hands_free_n?: number | null;
    hands_free_unknown?: number | null;
    /** 記録が30日に満たない間 true（達成の判定をしない） */
    hands_free_measuring?: boolean;
    observed_days?: number;
    consent_due?: number | null;
    consent_due_human?: number | null;
    consent_unknown?: number | null;
    mttr_days?: number | null;
    mttr_n?: number | null;
    bank_stopped?: number;
    self_fixable_stopped?: number;
    /** 過去90日（zaim_link_daily）を読めたか。unreadable の間は新しい物差しを「測れない」と出す */
    history_status?: "ok" | "none" | "unreadable";
    actions_status?: "ok" | "unreadable";
  };
  top_stopped: { name: string; days: number | null; cause?: string; on_list: boolean }[];
  accounts: ZaimAccount[];
  unlinkable: { label: string }[];
  owner_actions: { name: string; cause: string; fix: string; note?: string; where: string }[];
};

export const ZAIM_STATUS_LABEL: Record<ZaimStatus, string> = {
  ok: "正常",
  manual_kept: "手動で続ける",
  stopped: "止まり",
  manual_only: "手動のみ（要判断）",
  long_dead: "長期停止（要判断）",
  excluded: "分母外",
};

export function parseZaimKpi(raw: unknown): ZaimKpi | null {
  if (!raw) return null;
  try {
    const v = typeof raw === "string" ? JSON.parse(raw) : raw;
    if (!v || typeof v !== "object" || !v.kpi || typeof v.kpi !== "object") return null;
    const isRow = (x: unknown) => !!x && typeof x === "object";
    return {
      ...v,
      top_stopped: Array.isArray(v.top_stopped) ? v.top_stopped.filter(isRow) : [],
      accounts: Array.isArray(v.accounts) ? v.accounts.filter(isRow) : [],
      unlinkable: Array.isArray(v.unlinkable) ? v.unlinkable : [],
      owner_actions: Array.isArray(v.owner_actions) ? v.owner_actions : [],
    } as ZaimKpi;
  } catch {
    return null;
  }
}

/** 写しは週2回なので、これより古ければ止まっている */
export const ZAIM_SNAPSHOT_MAX_DAYS = 5;

/**
 * 連携設定ページの写しが古い（または無い）時の一言。新しければ null。
 * 古い写しのまま日がたつと、動いている口座も「止まり」に変わって率が下がるので、その間は悪化と読まない。
 */
export function zaimSnapshotOld(snapshotAt: string | null | undefined, nowMs: number): string | null {
  const t = snapshotAt ? Date.parse(snapshotAt) : NaN;
  if (Number.isNaN(t)) return "連携設定ページの写しが無い";
  const days = (nowMs - t) / DAY;
  if (days <= ZAIM_SNAPSHOT_MAX_DAYS) return null;
  const d = new Date(t + JST_MS);
  return `連携設定ページの写しが古い（${d.getUTCMonth() + 1}/${d.getUTCDate()}・${Math.floor(days)}日前）`;
}

/** Zaim カードの状態: 全口座 100% 正常・止まり0・要判断0 で達成 */
export function zaimState(k: ZaimKpi["kpi"] | null | undefined): "ok" | "behind" | "unconnected" {
  if (!k || k.ok_ratio == null) return "unconnected";
  return k.ok_ratio >= 100 && k.stopped === 0 && !(k.needs_decision ?? 0) ? "ok" : "behind";
}

/* ---------- Zaim 連携の「成功」と「残り」（アイテム825・段1） ---------- */

export const ZAIM_METHOD_LABEL: Record<string, string> = {
  api: "API",
  idpw: "ID/PW",
  apikey: "APIキー",
  none: "手動",
  unknown: "不明",
};
export function zaimMethodLabel(m: string | null | undefined): string {
  return ZAIM_METHOD_LABEL[String(m ?? "unknown")] ?? "不明";
}

export const ZAIM_ACTION_LABEL: Record<string, string> = {
  update_press: "更新を押した",
  question_code: "確認コードを入れた",
  relogin: "再接続した",
  consent_renew: "同意を更新した",
};

export const ZAIM_TURN_LABEL: Record<ZaimTurn, string> = {
  bot: "ボット",
  owner: "松野さん",
  bank: "銀行",
  undecided: "未定",
};
export function zaimTurnLabel(t: string | null | undefined): string {
  return ZAIM_TURN_LABEL[(t ?? "undecided") as ZaimTurn] ?? "未定";
}

/** 12/31 11:58 の形（日本時間）。読めなければ null */
export function zaimJstMdHm(iso: string | null | undefined): string | null {
  const t = iso ? Date.parse(iso) : NaN;
  if (Number.isNaN(t)) return null;
  const d = new Date(t + JST_MS);
  return `${d.getUTCMonth() + 1}/${d.getUTCDate()} ${String(d.getUTCHours()).padStart(2, "0")}:${String(d.getUTCMinutes()).padStart(2, "0")}`;
}

function zaimMd(v: string | null | undefined): string | null {
  const m = /^(\d{4})-(\d{2})-(\d{2})/.exec(String(v ?? ""));
  return m ? `${Number(m[2])}/${Number(m[3])}` : null;
}

/** 「何をして成功か」の一言。推定には「推定」を付ける（理由を作らない） */
export function zaimHowLabel(how: ZaimHow | null | undefined): string {
  if (!how || typeof how !== "object") return "—";
  const guess = how.basis === "inferred" ? "・推定" : "";
  switch (how.by) {
    case "human": {
      const md = zaimMd(how.at);
      return `人が直した（${md ? `${md}` : "日付なし"}${guess}）`;
    }
    case "bot": {
      const act = ZAIM_ACTION_LABEL[String(how.action ?? "")] ?? "操作した";
      return `ボットが${act}（30日で${how.n30 ?? 1}回）`;
    }
    case "zaim_auto":
      return "Zaim の自動更新（推定）";
    case "manual":
      return "手動で続ける（決めた区分）";
    default:
      return "不明（行動の記録を読めない）";
  }
}

/** 同意の期限の欄。同意の台帳（段3）が入るまでは「不明」 */
export function zaimConsentLabel(c: ZaimConsent | null | undefined): string {
  if (!c || typeof c !== "object" || !c.expires_at) return "不明";
  const ymd = /^(\d{4})-(\d{2})-(\d{2})/.exec(c.expires_at);
  const date = ymd ? `${ymd[1]}/${Number(ymd[2])}/${Number(ymd[3])}` : c.expires_at;
  const left = typeof c.days_left === "number" ? `あと${c.days_left}日` : null;
  const next = c.renew_mode === "human" ? "次は人"
    : c.renew_mode === "stopped" ? "自動は停止中"
    : c.renew_mode === "observe" || c.renew_mode === "armed_once" || c.renew_mode === "auto" ? "次は自動"
    : null;
  const tail = [left, next].filter(Boolean).join("・");
  return tail ? `${date}（${tail}）` : date;
}

export type ZaimSuccessRow = { name: string; method: string; lastUpdated: string; how: string; consent: string; offList: boolean; note: string | null };
export type ZaimRemainingRow = { name: string; days: string; since: string | null; reason: string; next: string; turn: string; turnKey: string; offList: boolean };

function zaimLastUpdated(a: ZaimAccount): string {
  const at = zaimJstMdHm(a.last_updated);
  if (at) return at;
  return a.age_days != null ? `${Math.round(a.age_days)}日前` : "—";
}

/** 成功の表: 正常（動いている・手動で続ける）の口座。古い形（項目なし）でも落ちない */
export function zaimSuccessRows(z: ZaimKpi | null | undefined): ZaimSuccessRow[] {
  return (z?.accounts ?? [])
    .filter((a) => a.status === "ok" || a.status === "manual_kept")
    .map((a) => ({
      name: String(a.name ?? "（名前なし）"),
      method: zaimMethodLabel(a.method),
      lastUpdated: zaimLastUpdated(a),
      how: zaimHowLabel(a.how),
      consent: zaimConsentLabel(a.consent),
      offList: a.on_list === false,
      note: a.hidden_partial ? "先頭の口座は非表示・まとまりの他は表示中のため分母に残す" : null,
    }));
}

/** 残りの表: 止まり・手動のみ・長期停止。止まりの長い順 */
export function zaimRemainingRows(z: ZaimKpi | null | undefined): ZaimRemainingRow[] {
  return (z?.accounts ?? [])
    .filter((a) => a.status === "stopped" || a.status === "manual_only" || a.status === "long_dead")
    .slice()
    .sort((a, b) => (b.age_days ?? -1) - (a.age_days ?? -1))
    .map((a) => {
      const turnKey = a.turn ?? (a.blocked_by === "bank" ? "bank" : a.owner ? "owner" : "undecided");
      return {
        name: String(a.name ?? "（名前なし）"),
        days: a.age_days != null ? `${Math.round(a.age_days)}日` : "—",
        since: zaimMd(a.stopped_since),
        reason: `${ZAIM_STATUS_LABEL[a.status] ?? a.status}${a.cause ? `（${a.cause}）` : ""}`,
        next: a.fix || "—",
        turn: zaimTurnLabel(turnKey),
        turnKey,
        offList: a.on_list === false,
      };
    });
}

export type ZaimTile = { id: string; label: string; value: string; note: string; muted: boolean };

/** 上の6枚。測っていない・測れない物は、0 や 100 にせず、そう書く */
export function zaimTiles(z: ZaimKpi | null | undefined): ZaimTile[] {
  const k = z?.kpi;
  const unreadable = k?.history_status === "unreadable";
  const none = (id: string, label: string, value: string, note: string): ZaimTile => ({ id, label, value, note, muted: true });
  const tiles: ZaimTile[] = [];
  // 1. 正常な割合（今のまま）
  tiles.push(k && k.ok_ratio != null
    ? { id: "ok_ratio", label: "正常な口座の割合", value: `${k.ok_ratio}%`, note: `正常 ${k.ok}/${k.linkable}`, muted: false }
    : none("ok_ratio", "正常な口座の割合", "—", "まだ値がありません"));
  // 2. 人の手なし（30日）
  if (!k) tiles.push(none("hands_free", "人の手なし（30日）", "未計測", "この形のデータにはまだありません"));
  else if (unreadable) tiles.push(none("hands_free", "人の手なし（30日）", "測れない", "過去の記録（zaim_link_daily）を読めない"));
  else if (k.hands_free_ratio == null) tiles.push(none("hands_free", "人の手なし（30日）", "未計測", "この形のデータにはまだありません"));
  else {
    const days = k.observed_days ?? 0;
    tiles.push({
      id: "hands_free", label: "人の手なし（30日）", value: `${k.hands_free_ratio}%`,
      note: `${k.hands_free_n ?? "—"}/${k.linkable}口座${k.hands_free_measuring ? `・計測中（${days}日分）` : ""}${k.hands_free_unknown ? `・判定できない ${k.hands_free_unknown}` : ""}`,
      muted: !!k.hands_free_measuring,
    });
  }
  // 3. 期限の近い同意 / 4. 期限が不明の同意（同意の台帳＝段3 が入るまで未計測）
  tiles.push(k?.consent_due == null
    ? none("consent_due", "期限の近い同意", "未計測", "同意の台帳が入るまで")
    : { id: "consent_due", label: "期限の近い同意", value: `${k.consent_due}件`, note: `人の番 ${k.consent_due_human ?? "—"}件`, muted: false });
  tiles.push(k?.consent_unknown == null
    ? none("consent_unknown", "期限が不明の同意", "未計測", "方式と同意の日数が名簿に入るまで")
    : { id: "consent_unknown", label: "期限が不明の同意", value: `${k.consent_unknown}件`, note: "API 連携で同意の日数が未登録", muted: false });
  // 5. 止まり→直りの中央値
  if (!k) tiles.push(none("mttr", "止まり→直りの中央値", "未計測", "この形のデータにはまだありません"));
  else if (unreadable) tiles.push(none("mttr", "止まり→直りの中央値", "測れない", "過去の記録（zaim_link_daily）を読めない"));
  else if (k.mttr_days == null) tiles.push(none("mttr", "止まり→直りの中央値", "—", "直近90日に終わった止まりがまだありません"));
  else tiles.push({ id: "mttr", label: "止まり→直りの中央値", value: `${k.mttr_days}日`, note: `直近90日に終わった ${k.mttr_n ?? "—"}件（銀行側の停止は別）`, muted: false });
  // 6. 自分たちで直せる止まり（止まり − 銀行側の停止）
  const fix = k ? (k.self_fixable_stopped ?? Math.max(0, k.stopped - (k.bank_stopped ?? 0))) : null;
  tiles.push(fix == null
    ? none("self_fixable", "自分たちで直せる止まり", "—", "まだ値がありません")
    : { id: "self_fixable", label: "自分たちで直せる止まり", value: `${fix}件`, note: `銀行側の停止 ${k?.bank_stopped ?? 0}件は別`, muted: false });
  return tiles;
}

/* ---------- 人に渡せる作り（アイテム455） ---------- */

/** scripts/jarvis_portability_scan.py が sync_meta.kpi_portability へ写す形。値は無く、件数・パス・種類だけ */
export type PortabilityKpi = {
  generated_at: string;
  score: number | null;
  A_hardcoded: number;
  B_clean_file_pct: number | null;
  C_listed_pct: number | null;
  D_handover_pct: number | null;
  files_total: number;
  by_kind: Record<string, number>;
  by_area: Record<string, number>;
  top_files: { path: string; area: string; count: number; kinds: Record<string, number> }[];
  C: { used: number; listed: number; missing: string[] };
  D: { total: number; ok: number; by_kind: Record<string, { total: number; ok: number }>; lacking: string[] };
  unmeasured: string[];
};

export const PORTABILITY_GOAL = 80;

export const PORTABILITY_KIND_LABEL: Record<string, string> = {
  home_path: "ホームの絶対パス",
  email: "メールアドレス",
  phone: "電話番号",
  slack_id: "Slack の ID",
  supabase: "Supabase の ref・URL",
  google_id: "Drive/Sheets の ID",
  person_name: "本人・家族・会社の名前",
  address: "住所",
  member_no: "会員番号",
  personal_misc: "その他の個人の値",
};

export function parsePortabilityKpi(raw: unknown): PortabilityKpi | null {
  if (!raw) return null;
  try {
    const v = typeof raw === "string" ? JSON.parse(raw) : raw;
    if (!v || typeof v !== "object" || typeof v.A_hardcoded !== "number") return null;
    return {
      ...v,
      by_kind: v.by_kind && typeof v.by_kind === "object" ? v.by_kind : {},
      by_area: v.by_area && typeof v.by_area === "object" ? v.by_area : {},
      top_files: Array.isArray(v.top_files) ? v.top_files : [],
      C: v.C && typeof v.C === "object" ? { used: 0, listed: 0, missing: [], ...v.C } : { used: 0, listed: 0, missing: [] },
      D: v.D && typeof v.D === "object" ? { total: 0, ok: 0, by_kind: {}, lacking: [], ...v.D } : { total: 0, ok: 0, by_kind: {}, lacking: [] },
      unmeasured: Array.isArray(v.unmeasured) ? v.unmeasured : [],
    } as PortabilityKpi;
  } catch {
    return null;
  }
}

/** 日ごとの値を、週の最後の値に寄せる（古い→新しい） */
export function weeklyLast(points: { day: string; value: number }[], weeks: string[]): (number | null)[] {
  const out: (number | null)[] = weeks.map(() => null);
  const sorted = [...points].sort((a, b) => a.day.localeCompare(b.day));
  for (const p of sorted) {
    const i = weeks.indexOf(weekStartJst(Date.parse(`${p.day}T12:00:00+09:00`)));
    if (i >= 0) out[i] = p.value;
  }
  return out;
}

/** 7日前（以前で一番近い）の値 */
export function valueDaysAgo(points: { day: string; value: number }[], nowMs: number, days = 7): number | null {
  const cut = new Date(nowMs + JST_MS - days * DAY).toISOString().slice(0, 10);
  const older = points.filter((p) => p.day <= cut).sort((a, b) => b.day.localeCompare(a.day));
  return older.length ? older[0].value : null;
}

/* ---------- 卒業（安定して回るようになった KPI） ---------- */

/**
 * 卒業した KPI の id → 卒業した日。ここに入れると上の並びから外れ、ページ下の「卒業（記録だけ）」に小さく残る。
 * 値の記録（metrics・integrity_checks 等）は止めない。決めるのは松野さん（2026-12-08 依頼）。
 */
export const GRADUATED: Record<string, string> = {
  // 判断ログの記録率: 安定したので卒業。記録（integrity_checks owner_decisions:*）と入口ごとの0件の見張りは続ける（2026-12-12 大佐・アイテム457）
  decision_capture: "2026-12-12",
};

/**
 * 下の段へ下げた KPI の id → 理由。卒業ではない（まだ見る物）が、普段は上の並びに要らない。
 * 画面の下に畳んで残す。消さない・記録も止めない（2026-12-12 松野さんがボタンで決定・アイテム457）。
 */
export const LOWERED: Record<string, string> = {
  speaker_unsure: "声紋の迷い率は普段は見なくてよい",
  line_text_rate: "LINE の本文取得率は普段は見なくてよい",
};

export function splitLowered<T extends { id: string }>(cards: T[], lowered: Record<string, string> = LOWERED) {
  return {
    upper: cards.filter((c) => !lowered[c.id]),
    lowered: cards.filter((c) => lowered[c.id]).map((c) => ({ ...c, loweredWhy: lowered[c.id] })),
  };
}

export function splitGraduated(cards: KpiCard[], graduated: Record<string, string> = GRADUATED) {
  return {
    active: cards.filter((c) => !graduated[c.id]),
    graduated: cards.filter((c) => graduated[c.id]).map((c) => ({ ...c, graduatedOn: graduated[c.id] })),
  };
}

/* ---------- C. 車で話したデイリーログ ---------- */

export type IntegrityRow = { check_date: string; check_name: string; status: string; created_at?: string };

export type DiaryDay = { day: string; mac: "ok" | "miss" | null; drive: "ok" | "miss" | null };

/**
 * integrity_checks の diary:<日>:mac / diary:<日>:drive（scripts/jarvis_record_health_watch.py）を日ごとに。
 * 同じ日の点検が何度もある時は一番新しい点検の結果。点検の行が無い日は null（ログ無し）。
 */
export function diaryDays(rows: IntegrityRow[], nowMs: number, n = 14): DiaryDay[] {
  const latest = new Map<string, IntegrityRow>();
  for (const r of rows) {
    const m = /^diary:(\d{4}-\d{2}-\d{2}):(mac|drive)$/.exec(r.check_name);
    if (!m) continue;
    const prev = latest.get(r.check_name);
    if (!prev || `${r.check_date}${r.created_at || ""}` > `${prev.check_date}${prev.created_at || ""}`) latest.set(r.check_name, r);
  }
  const today = new Date(nowMs + JST_MS).toISOString().slice(0, 10);
  const days = Array.from({ length: n }, (_, i) =>
    new Date(Date.parse(`${today}T00:00:00Z`) - (n - i) * DAY).toISOString().slice(0, 10),
  );
  const st = (k: string) => {
    const r = latest.get(k);
    if (!r || r.status === "known") return null; // 既知の欠け（本人が直さないと決めた日）は欠けに数えない
    return r.status === "ok" ? "ok" : "miss";
  };
  return days.map((d) => ({ day: d, mac: st(`diary:${d}:mac`), drive: st(`diary:${d}:drive`) }));
}

/** 1日の点（%）: Mac と iPhone 両方に残った=100・片方=50・どちらも欠け=0。点検が無い日は null */
export function diaryScore(d: DiaryDay): number | null {
  if (d.mac == null && d.drive == null) return null;
  return (d.mac === "miss" ? 0 : 50) + (d.drive === "miss" ? 0 : 50);
}

/** 大きな数字＝推移の線と同じ物差し（1日の点の平均・%）。ログがあった日が無ければ null */
export function diaryAverage(days: DiaryDay[]): number | null {
  const v = days.map(diaryScore).filter((x): x is number => x != null);
  return v.length ? Math.round(v.reduce((a, b) => a + b, 0) / v.length) : null;
}

/* ---------- D. 大きなプロジェクト ---------- */

export type ProjectProgress = {
  id: string;
  name: string;
  anchor_item: number;
  anchor_found: boolean;
  anchor_status: string | null;
  anchor_title?: string | null;
  remaining: number;
  done: number;
  done_14d: number;
  last_moved_at: string | null;
  item_numbers: number[];
  open_titles?: string[];
};

/** 完了の見込み: ここ14日の済み数のペースで残りを割る。ペースが0なら見込みなし */
export function projectEta(p: Pick<ProjectProgress, "remaining" | "done_14d" | "anchor_status">, nowMs: number): string {
  if (p.anchor_status === "done") return "完了";
  if (p.remaining === 0 && p.done_14d === 0) return "見込みなし（項目がまだ無い）";
  if (p.remaining === 0) return "残り0（入口のアイテムを閉じれば完了）";
  if (p.done_14d === 0) return "見込みなし（ここ14日で済んだ項目が無い）";
  const days = Math.ceil((p.remaining / p.done_14d) * 14);
  const d = new Date(nowMs + JST_MS + days * DAY);
  return `${d.getUTCMonth() + 1}/${d.getUTCDate()} ごろ（ここ14日のペース）`;
}

/* ---------- 仕事の流れ（Orca のアイテム・Todoist の残タスク／12/9 追加） ---------- */

export type FlowCounts = { in: number; out_done: number; out_canceled: number | null; open_end: number };
export type FlowWeek = FlowCounts & {
  week_start: string;
  partial: boolean;
  open_method: "observed" | "reconstructed" | string;
  recurring_done?: number;
  by_bot?: Record<string, FlowCounts>;
};
export type FlowRow = { recorded_at: string; payload: unknown };

/** metrics kpi_flow_week の行を週頭（weeks）にそろえる。無い週は null（0 と偽らない） */
export function flowSeries(rows: FlowRow[], weeks: string[]): (FlowWeek | null)[] {
  const by = new Map<string, FlowWeek>();
  for (const r of rows) {
    const p = r.payload as Partial<FlowWeek> | null;
    if (!p || typeof p.in !== "number" || typeof p.out_done !== "number" || typeof p.open_end !== "number") continue;
    by.set(r.recorded_at.slice(0, 10), { ...(p as FlowWeek), week_start: r.recorded_at.slice(0, 10) });
  }
  return weeks.map((w) => by.get(w) ?? null);
}

/** アウト＝済み＋取りやめ（取りやめが記録前なら済みだけ） */
export function flowOut(w: Pick<FlowCounts, "out_done" | "out_canceled">): number {
  return w.out_done + (w.out_canceled ?? 0);
}

/** 仮置きの目標「アウト ≧ イン」。値が無ければ null */
export function flowMet(w: FlowCounts | null | undefined): boolean | null {
  if (!w) return null;
  return flowOut(w) >= w.in;
}

/** 判定に使う週: 済んだ週のうち一番新しい物（今週は途中なので使わない） */
export function flowJudgeWeek(series: (FlowWeek | null)[]): FlowWeek | null {
  for (let i = series.length - 1; i >= 0; i--) {
    const w = series[i];
    if (w && !w.partial) return w;
  }
  return null;
}
