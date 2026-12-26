/**
 * KPI ボード 9枚目「トークン」（アイテム649・2026-12-26 松野さん了承の5者協議の案・第1段）— 札と行の作り方（純関数）。
 * 元は Mac の scripts/jarvis_ai_token_kpi.py が入れる ai_token_usage_daily（表側で週・成果物1件ごとに束ねたビューを読む）。
 * 決まった案: 単位は成果物1件（アイテム・定時・工兵）／値は「実測・枠%だけ・取れない」の3区分で 0 で埋めない／
 *   トークンは 新規入力・キャッシュ書き込み・キャッシュ読み・出力 を分けて持つ／比べるのは同じ契約どうしだけ／週次とタスク別の2段。
 * 並べる目安（入力換算）は料金の比率で重み付けした推測で、枠の減り方そのものではない（画面にもそう出す）。
 */
import type { KpiSignal } from "./kpi.ts";
import { NO_SOURCE, type Ban } from "./kpiBoards.ts";
import { parseAiUsage, viewRows } from "./aiUsage.ts";

export type TokenProvider = "claude_code" | "codex";
export type TokenLane = "worker" | "automation" | "bot_chat" | "other";
export type TokenMeasure = "measured" | "pct_only" | "unavailable";

type Tok = { input_new: number; cache_write: number; cache_read: number; output: number };

export type TokenWeekRow = Tok & {
  week_start: string;
  provider: TokenProvider;
  contract: string;
  model: string;
  lane: TokenLane;
  requests: number;
  sub_requests: number;
  days: number;
  weight: number;
};

export type TokenUnitRow = Tok & {
  contract: string;
  provider: TokenProvider;
  unit_kind: string;
  unit_id: string;
  unit_label: string;
  bot: string;
  lane: TokenLane;
  top_model: string;
  models: number;
  requests: number;
  sub_requests: number;
  weight: number;
};

export type TokenCoverage = { agent: string; contract: string; measure: TokenMeasure; link: string; note: string };

export type TokenMeta = {
  generated_at: string;
  since: string;
  until: string;
  coverage: TokenCoverage[];
  notes: string[];
};

/** pct＝契約 → 「週枠 32%」のような枠の今の値（ai_usage_now。読めない契約は入れない） */
export type TokensInput = {
  weekly: TokenWeekRow[];
  top: Record<TokenProvider, TokenUnitRow[]>;
  topWeek: Record<TokenProvider, TokenUnitRow[]>;
  meta: TokenMeta | null;
  pct: Record<string, string>;
};

export const PROVIDERS: { id: TokenProvider; label: string }[] = [
  { id: "claude_code", label: "Claude Max（Claude Code）" },
  { id: "codex", label: "Codex（ChatGPT）" },
];
export const LANE_LABEL: Record<TokenLane, string> = { worker: "工兵", automation: "定時", bot_chat: "ボットの会話", other: "その他" };
export const MEASURE_LABEL: Record<TokenMeasure, string> = { measured: "実測", pct_only: "枠%だけ", unavailable: "取れない" };
export const KIND_LABEL: Record<string, string> = { item: "アイテム", task: "工兵（番号なし）", workspace: "作業場所", automation: "定時", bot: "ボットの会話", other: "その他" };
/** 成果物1件に結びついた種類（ボットのふだんの会話・その他・番号の無い作業場所は入らない） */
const TIED = new Set(["item", "task", "automation"]);
export const WEIGHT_NOTE = "並びと目安は入力換算（Claude 新規1・書込1.25・読0.1・出力5／Codex 出力8）。料金の比率からの推測で、枠の減り方そのものではありません";

/** 1.2億・345万・9,800 のように縮める */
export function fmtTok(n: number | null | undefined): string {
  if (n == null || !Number.isFinite(n)) return "—";
  const a = Math.abs(n);
  if (a >= 1e8) return `${(n / 1e8).toFixed(a >= 1e9 ? 0 : 1)}億`;
  if (a >= 1e4) return `${(n / 1e4).toFixed(a >= 1e6 ? 0 : 1)}万`;
  return Math.round(n).toLocaleString("ja-JP");
}

export type WeekView = Tok & {
  week: string;
  days: number;
  requests: number;
  weight: number;
  perDay: number;
  lanes: { lane: TokenLane; weight: number; share: number }[];
  models: { model: string; weight: number; share: number }[];
};

/** 週ごとの推移（古い順）。1つの契約（provider）の中だけで束ねる */
export function weekSeries(rows: TokenWeekRow[], provider: TokenProvider): WeekView[] {
  const by = new Map<string, TokenWeekRow[]>();
  for (const r of rows.filter((x) => x.provider === provider)) by.set(r.week_start, [...(by.get(r.week_start) ?? []), r]);
  return [...by.entries()]
    .sort(([a], [b]) => a.localeCompare(b))
    .map(([week, rs]) => {
      const sum = (k: keyof Tok | "requests" | "weight") => rs.reduce((s, r) => s + Number(r[k] || 0), 0);
      const weight = sum("weight");
      const group = <K extends string>(key: (r: TokenWeekRow) => K) => {
        const m = new Map<K, number>();
        for (const r of rs) m.set(key(r), (m.get(key(r)) ?? 0) + Number(r.weight || 0));
        return [...m.entries()].sort((a, b) => b[1] - a[1]).map(([k, w]) => ({ k, w, share: weight ? w / weight : 0 }));
      };
      const days = Math.max(...rs.map((r) => Number(r.days || 0)), 1);
      return {
        week,
        days,
        requests: sum("requests"),
        input_new: sum("input_new"),
        cache_write: sum("cache_write"),
        cache_read: sum("cache_read"),
        output: sum("output"),
        weight,
        perDay: weight / days,
        lanes: group((r) => r.lane).map(({ k, w, share }) => ({ lane: k, weight: w, share })),
        models: group((r) => r.model).map(({ k, w, share }) => ({ model: k, weight: w, share })),
      };
    });
}

/** 1日あたりの前週比（週の途中でも比べられるように1日あたりで） */
export function perDayChange(series: WeekView[]): number | null {
  if (series.length < 2) return null;
  const [prev, cur] = series.slice(-2);
  return prev.perDay ? cur.perDay / prev.perDay - 1 : null;
}

const pctText = (x: number) => `${x >= 0 ? "+" : "−"}${Math.abs(Math.round(x * 100))}%`;
const weekText = (iso: string) => `${Number(iso.slice(5, 7))}/${Number(iso.slice(8, 10))}の週`;

/** 成果物1件に結びついた割合（直近の週・Claude Max）。重みで数える */
export function tiedShare(rows: TokenWeekRow[], provider: TokenProvider): number | null {
  const s = weekSeries(rows, provider).at(-1);
  if (!s || !s.weight) return null;
  // 週のビューは持ち場（lane）までなので、工兵と定時を「結びついた」とみなす（番号の無い作業場所の分は小さいので含めてしまう）
  return s.lanes.filter((l) => l.lane === "worker" || l.lane === "automation").reduce((a, l) => a + l.share, 0);
}

export function tokensBans(input: TokensInput | null): Ban[] {
  const none = (label: string, note: string): Ban => ({ label, value: NO_SOURCE, unit: "", sig: "none", note, spark: [], goal: null, href: null });
  if (!input) return [none("今週の Claude Max（目安）", "表を読めませんでした"), none("今週の Codex（目安）", "表を読めませんでした"), none("仕事に結びついた割合", "表を読めませんでした")];
  const one = (p: TokenProvider, label: string): Ban => {
    const s = weekSeries(input.weekly, p);
    const cur = s.at(-1);
    if (!cur) return none(label, "記録がありません（0 ではありません）");
    const ch = perDayChange(s);
    // 良し悪しの線は本人がまだ決めていない（第2段で決める）ので、色は付けない
    const sig: KpiSignal = "none";
    return {
      label,
      value: fmtTok(cur.weight),
      unit: "",
      sig,
      note: `${weekText(cur.week)}・${cur.days}日分${ch == null ? "" : `・1日あたり前週比 ${pctText(ch)}`}`,
      spark: s.map((w) => Math.round(w.perDay)),
      goal: null,
      href: null,
    };
  };
  const t = tiedShare(input.weekly, "claude_code");
  return [
    one("claude_code", "今週の Claude Max（目安）"),
    one("codex", "今週の Codex（目安）"),
    t == null
      ? none("仕事に結びついた割合", "記録がありません")
      : { label: "仕事に結びついた割合", value: String(Math.round(t * 100)), unit: "%", sig: "none", note: "Claude Max の今週。工兵と定時の分（ボットのふだんの会話・その他は入らない）", spark: [], goal: null, href: null },
  ];
}

export type UnitView = { key: string; title: string; kind: string; who: string; model: string; detail: string; weight: string; share: number; tied: boolean };

/** タスク別の上位（多い順）。share＝その表の1位を1とした長さ（棒） */
export function unitViews(rows: TokenUnitRow[], max = 10): UnitView[] {
  const sorted = [...rows].sort((a, b) => b.weight - a.weight).slice(0, max);
  const top = sorted[0]?.weight || 1;
  return sorted.map((r) => ({
    key: `${r.contract}:${r.unit_kind}:${r.unit_id}`,
    title: r.unit_label || r.unit_id,
    kind: KIND_LABEL[r.unit_kind] ?? r.unit_kind,
    who: r.bot ? `${r.bot}` : "—",
    model: r.models > 1 ? `${r.top_model} ほか${r.models - 1}` : r.top_model,
    detail: `新規 ${fmtTok(r.input_new)}・書込 ${fmtTok(r.cache_write)}・読 ${fmtTok(r.cache_read)}・出力 ${fmtTok(r.output)}・応答 ${r.requests.toLocaleString("ja-JP")}${r.sub_requests ? `（うちサブ ${r.sub_requests}）` : ""}`,
    weight: fmtTok(r.weight),
    share: r.weight / top,
    tied: TIED.has(r.unit_kind),
  }));
}

export type CoverageView = TokenCoverage & { label: string; pct: string | null };

/** 区分の表。実測・枠%だけ・取れない の順。枠%は読めた契約だけ（読めない時は「—」で、0% とは書かない） */
export function coverageViews(input: TokensInput | null): CoverageView[] {
  const order: Record<TokenMeasure, number> = { measured: 0, pct_only: 1, unavailable: 2 };
  return [...(input?.meta?.coverage ?? [])]
    .sort((a, b) => order[a.measure] - order[b.measure])
    .map((c) => ({ ...c, label: MEASURE_LABEL[c.measure] ?? c.measure, pct: input?.pct[c.contract] ?? null }));
}

export function tokensConclusion(input: TokensInput | null): string {
  if (!input) return "トークンの表を読めませんでした（0 ではありません）。";
  const s = weekSeries(input.weekly, "claude_code");
  const cur = s.at(-1);
  if (!cur) return "まだ記録がありません。Mac の集計（scripts/jarvis_ai_token_kpi.py --push）が入ると出ます。";
  const ch = perDayChange(s);
  const top = unitViews(input.topWeek.claude_code).find((u) => u.tied);
  const lane = cur.lanes[0];
  const miss = coverageViews(input).filter((c) => c.measure !== "measured").map((c) => c.agent.replace(/（.*$/, ""));
  return [
    `Claude Max の${weekText(cur.week)}は 1日あたり ${fmtTok(cur.perDay)}${ch == null ? "" : `（前週比 ${pctText(ch)}）`}。`,
    lane ? `いちばん多いのは${LANE_LABEL[lane.lane]}の ${Math.round(lane.share * 100)}%` : "",
    top ? `、仕事（アイテム・定時）では「${top.title.length > 40 ? `${top.title.slice(0, 40)}…` : top.title}」。` : "。",
    miss.length ? `${miss.join("・")}は実測できない（枠%だけか取れない）。` : "",
  ].join("");
}

/** ai_usage_now の agent → 契約（区分の表の contract と同じ名前） */
const AGENT_CONTRACT: Record<string, string> = { claude: "claude_max", codex: "chatgpt", cursor: "cursor", antigravity: "antigravity" };

/** 枠の今の値を契約ごとの1行に（古い値は「古い」と添える。読めない契約は入れない） */
export function pctByContract(raw: string | null | undefined, now: number, grok: { value: number; recorded_at: string } | null): Record<string, string> {
  const out: Record<string, string> = {};
  const p = parseAiUsage(raw);
  for (const r of p ? viewRows(p, now) : []) {
    const c = AGENT_CONTRACT[r.agent];
    if (!c || r.used_percent == null) continue;
    const t = `${r.label} ${Math.round(r.used_percent)}%${r.stale ? "（古い）" : ""}`;
    out[c] = out[c] ? `${out[c]}・${t}` : t;
  }
  if (grok) out.grok = `週枠 ${Math.round(grok.value)}%（${grok.recorded_at.slice(5, 10).replace("-", "/")}）`;
  return out;
}
