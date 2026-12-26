/**
 * KPI ボード 8枚目「質問」の週の数字（アイテム650）— 行の作り方（純関数）。
 * 元は kpi_weekly_counts（topic=question）。数えるのは Mac の scripts/jarvis_kpi_question_weekly.py。ここでは数え直さない。
 * 未計測は「未計測」と出し、0 と書かない。改善と数えてよいかの判定は、土曜の見直しが読む --report だけがする。
 * 定義の正本: docs/AIエージェントチーム/81_質問KPI_20261226.md
 */
import type { KpiSignal } from "./kpi.ts";

export type WeekRow = {
  week_start: string;
  metric: string;
  route: string;
  is_test: boolean;
  state: "measured" | "partial" | "unmeasured";
  numerator: number | null;
  denominator: number | null;
  value: number | null;
  note: string | null;
};

export type WeekLine = { id: string; title: string; value: string; sig: KpiSignal; compare: string; routes: string[] };
export type WeekView = { span: string; lines: WeekLine[]; guards: WeekLine[]; trial: string[] };

export const UNMEASURED = "未計測";

const ROUTE: Record<string, string> = {
  ledger: "台帳", watch_dm: "判断を聞くDM", orca_item: "Orca の needs-you", slack_mention: "Slack の松野さん宛て",
  direct_chat: "各AIとの直接の会話", orca_mail: "Orca の連絡", ai_hub: "#ai-hub", all: "合計", review: "土曜の見直し",
};
/** metric・大きく出す経路・題 */
const MAIN: [string, string, string][] = [
  ["dup_delivered", "ledger", "① 本人に届いた重複質問"],
  ["followup_overdue", "ledger", "② フォロー期限を過ぎた未回答"],
  ["ai_msgs_per_question", "all", "③ 質問1件あたりの AI 間連絡"],
];
const GUARDS: [string, string, string][] = [
  ["guard_missed_check", "review", "聞くべきだったのに聞かなかった"],
  ["guard_expired_unasked", "ledger", "担当を取ったまま聞かずに期限切れ"],
  ["guard_answer_overdue", "ledger", "回答期限を過ぎた未回答"],
  ["guard_answer_hours", "ledger", "答えが出るまでの時間（中央値）"],
];
const TOTAL = "ai_msgs_total";
const LABEL: Record<string, string> = Object.fromEntries([...MAIN, ...GUARDS].map(([m, , t]) => [m, t]));

const n1 = (v: number | null) => (v == null ? "—" : String(Math.round(v * 10) / 10));

export function weekValue(r: WeekRow | undefined): string {
  if (!r || r.state === "unmeasured" || r.numerator == null) return UNMEASURED;
  const { numerator: n, denominator: d, value: v } = r;
  if (r.metric === "dup_delivered") return `${n}件／${d}件${v == null ? "" : `（${n1(v * 100)}%）`}`;
  if (r.metric === "followup_overdue" || r.metric === "guard_answer_overdue") return `${n}件／待ち${d}件${n ? `・最長${n1(v)}時間` : ""}`;
  if (r.metric === "ai_msgs_per_question") return `${n1(v)}通・総数${n}`;
  if (r.metric === "guard_answer_hours") return `${n1(v)}時間（${n}件）`;
  return `${n}件`;
}

/** 前週より増えたか（どれも少ないほど良い）。比べられない時は null */
export function worse(cur: WeekRow | undefined, prev: WeekRow | undefined): boolean | null {
  if (!cur || !prev || cur.state === "unmeasured" || prev.state === "unmeasured") return null;
  if (["dup_delivered", "ai_msgs_per_question", "guard_answer_hours"].includes(cur.metric)) return cur.value == null || prev.value == null ? null : cur.value > prev.value;
  const [a, b] = [cur.numerator ?? 0, prev.numerator ?? 0];
  return a !== b ? a > b : (cur.value ?? 0) > (prev.value ?? 0);
}

const day = (iso: string, add: number) => {
  const d = new Date(Date.parse(`${iso}T00:00:00Z`) + add * 86_400_000);
  return `${d.getUTCMonth() + 1}/${d.getUTCDate()}`;
};
const prevWeek = (iso: string) => new Date(Date.parse(`${iso}T00:00:00Z`) - 7 * 86_400_000).toISOString().slice(0, 10);

/** rows は新しい順でなくてよい。1週も無い時は null */
export function weekView(rows: WeekRow[]): WeekView | null {
  const week = rows.reduce((a, r) => (r.week_start > a ? r.week_start : a), "");
  if (!week) return null;
  const find = (w: string, m: string, route: string) => rows.find((r) => r.week_start === w && r.metric === m && r.route === route && !r.is_test);
  const now = rows.filter((r) => r.week_start === week);
  const line = ([metric, route, title]: [string, string, string]): WeekLine => {
    const cur = find(week, metric, route);
    const prev = find(prevWeek(week), metric, route);
    // 基準値＝その数字が初めて取れた週
    const base = rows.filter((r) => r.metric === metric && r.route === route && !r.is_test && r.state !== "unmeasured").sort((a, b) => a.week_start.localeCompare(b.week_start))[0];
    const w = worse(cur, prev);
    // 減っただけでは「良好」にしない（改善かどうかは歯止めと合わせて見直しで決める）。緑は 0件の時だけ
    const sig: KpiSignal = w ? "yellow" : w === false && cur?.numerator === 0 ? "green" : "none";
    const compare = `前週 ${weekValue(prev)}・基準値 ${base ? `${weekValue(base)}（${day(base.week_start, 0)} の週）` : "まだ無い"}`;
    const same = (r: WeekRow) => cur?.state === "unmeasured" && r.state === "unmeasured" && r.note === cur.note; // 同じ理由の未計測は1回だけ出す
    const others = now.filter((r) => !r.is_test && r.route !== route && !same(r) && (r.metric === metric || (metric === "ai_msgs_per_question" && r.metric === TOTAL)));
    const routes = [...(cur?.note ? [cur.note] : []), ...others.map((r) => `${ROUTE[r.route] ?? r.route}${r.metric === TOTAL ? "の全体" : ""} ${weekValue(r)}${r.note ? `（${r.note}）` : ""}`)];
    return { id: `${metric}:${route}`, title, value: weekValue(cur), sig, compare, routes };
  };
  return {
    span: `${day(week, 0)}〜${day(week, 6)}`,
    lines: MAIN.map(line),
    guards: GUARDS.map(line),
    trial: now.filter((r) => r.is_test && r.state !== "unmeasured").map((r) => `${LABEL[r.metric] ?? r.metric}／${ROUTE[r.route] ?? r.route} ${weekValue(r)}`),
  };
}
