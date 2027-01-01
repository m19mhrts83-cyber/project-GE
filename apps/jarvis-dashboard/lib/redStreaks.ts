/**
 * 続いている赤（/kpi/red・2026-12-18 松野さん決定）— 表 red_signals・red_signal_stage を画面用にまとめる純関数。
 * 行を書くのは scripts/jarvis_red_streaks.py（collect は GHA・set はラス隊長／大佐）。ここは読むだけ。
 */

export type Stage = "rasu" | "owner" | "yellow" | "resolved";

export const STAGE_LABEL: Record<Stage, string> = {
  rasu: "ラス隊長が対応中",
  owner: "松野さんの判断待ち",
  yellow: "黄に下げた",
  resolved: "解消",
};

export const STAGE_MARK: Record<Stage, string> = { rasu: "🔴", owner: "🙏", yellow: "🟡", resolved: "✅" };

/** 2026-12-19 4者協議: ラス隊長が手を打ってから3日＝赤が出てから6日目で松野さんへ上げる */
export const DEFAULT_LINE_DAYS = 6;

/**
 * Grok 定型報告の #consult の相談（scripts/jarvis_red_streaks.py の CONSULT_SUFFIX）。
 * 要ボス判断・判断依頼はボス本人にしか閉じられないので、既定の段階を「松野さんの判断待ち」にする。
 * 「ラス隊長が対応中」のままだと、KPI ボードの松野さんの番に出ず、余り枠の直しの候補に回っていた（2027-01-02 アイテム589）。
 */
export const CONSULT_SUFFIX = "｜ボスへの相談";

export function defaultStage(signalKey: string): Stage {
  return signalKey.endsWith(CONSULT_SUFFIX) ? "owner" : "rasu";
}

export type RedSignalRow = {
  id: string;
  signal_key: string;
  agent_no: string | null;
  role_name: string | null;
  room: string | null;
  captain: string | null;
  first_red_on: string | null;
  last_red_on: string | null;
  run_days: number | null;
  red_days: number | null;
  red_posts: number | null;
  is_open: boolean;
  closed_on: string | null;
  /** hand は画面だけ（隊長が最後の赤より後の日に「解消」と書いた。表の check は green・quiet のまま） */
  closed_why: "green" | "quiet" | "hand" | null;
  over_line: boolean;
  runs_total: number | null;
  latest_line: string | null;
  latest_permalink: string | null;
  latest_channel: string | null;
  updated_at: string | null;
};

export type StageRow = {
  signal_id: string;
  stage: Stage | null;
  next_look_on: string | null;
  updated_by: string | null;
  note: string | null;
  updated_at: string | null;
};

export type RedView = RedSignalRow & {
  /** 信号名（番号だけにしない: 「516 業者開拓フォロー｜S2地場紹介（業者開拓フォロー係）」） */
  title: string;
  stage: Stage;
  /** 人が書いた段階か（false は既定の段階（defaultStage）か、自動の「解消」） */
  stageByHand: boolean;
  nextLook: string | null;
  /** 次に見る日を人が書いたか（false は「線を越える日」を出している） */
  nextByHand: boolean;
  /** 今日まで何日続いているか（開いている物は今日まで・閉じた物は最後の赤まで） */
  days: number;
  overLine: boolean;
};

const DAY = 86_400_000;

export function jstToday(nowMs: number): string {
  return new Date(nowMs + 9 * 3_600_000).toISOString().slice(0, 10);
}

export function addDays(ymd: string, n: number): string {
  return new Date(Date.parse(`${ymd}T00:00:00Z`) + n * DAY).toISOString().slice(0, 10);
}

export function daysBetween(a: string, b: string): number {
  return Math.round((Date.parse(`${b}T00:00:00Z`) - Date.parse(`${a}T00:00:00Z`)) / DAY);
}

/** 線の日数（sync_meta.red_streak_settings）。読めない・変な値は既定 6日 */
export function parseLineDays(raw: string | null | undefined): number {
  try {
    const n = Number((JSON.parse(raw || "{}") as { line_days?: unknown }).line_days);
    return Number.isInteger(n) && n >= 1 && n <= 60 ? n : DEFAULT_LINE_DAYS;
  } catch {
    return DEFAULT_LINE_DAYS;
  }
}

export function signalTitle(r: Pick<RedSignalRow, "signal_key" | "role_name" | "agent_no">): string {
  if (!r.role_name) return r.signal_key;
  const name = r.signal_key.replace(/^\d{3}\s*/, "");
  // 見出しが役割の名前とほぼ同じなら添えない（「116 メール要対応（メール要対応係）」は冗長）
  if (r.role_name.replace(/係$|室$/, "") === name) return r.signal_key;
  return `${r.signal_key}（${r.role_name}）`;
}

/**
 * 画面に出す段階。
 * - 続きが閉じた（🟢が来た・赤が来なくなった）→ 解消
 * - 人が書いた段階は、今の続きが始まった後に書かれた物だけ効かせる（前の続きの「解消」を新しい赤に持ち越さない）
 * - 人が書いた「解消」が最後の赤より後の日なら、続きを閉じる（今赤・線越え・余り枠の候補から外れる）
 * - それ以外は既定の「ラス隊長が対応中」（#consult のボスへの相談だけ既定が「松野さんの判断待ち」）
 */
export function viewSignal(r: RedSignalRow, st: StageRow | undefined, today: string, lineDays: number): RedView {
  const first = r.first_red_on || today;
  const startMs = Date.parse(`${first}T00:00:00+09:00`);
  const handValid = !!st && !!st.updated_at && Date.parse(st.updated_at) >= startMs;
  // 隊長が最後の赤より後の日（JST）に「解消」と書いた物は、8日待たずに閉じる。
  // その後に赤が来れば収集が last_red_on を進めるので、自然に開き直る（2026-12-23 アイテム589・311 送信前品質ゲート）。
  const handDay = handValid && st?.updated_at ? jstToday(Date.parse(st.updated_at)) : null;
  const handClosed = r.is_open && st?.stage === "resolved" && !!handDay && !!r.last_red_on && handDay > r.last_red_on;
  if (handClosed) r = { ...r, is_open: false, closed_on: handDay, closed_why: "hand", over_line: false };
  let stage: Stage = defaultStage(r.signal_key);
  let stageByHand = handClosed;
  if (!r.is_open) stage = "resolved";
  else if (handValid && st?.stage) {
    stage = st.stage;
    stageByHand = true;
  }
  const days = r.is_open ? daysBetween(first, today) + 1 : r.run_days ?? 1;
  const overLine = r.is_open && days >= lineDays;
  const nextHand = handValid && st?.next_look_on ? st.next_look_on : null;
  const nextLook = r.is_open ? nextHand || (overLine ? today : addDays(first, lineDays - 1)) : null;
  return {
    ...r,
    title: signalTitle(r),
    stage,
    stageByHand,
    nextLook,
    nextByHand: !!nextHand,
    days,
    overLine,
  };
}

/** 開いている物が先、その中は続いた日数の長い順 → 赤の回数の多い順 */
export function sortViews(rows: RedView[]): RedView[] {
  return [...rows].sort(
    (a, b) =>
      Number(b.is_open) - Number(a.is_open) ||
      b.days - a.days ||
      (b.red_posts ?? 0) - (a.red_posts ?? 0) ||
      a.signal_key.localeCompare(b.signal_key),
  );
}

export type MetricRow = { recorded_at: string; value: number; payload?: { over_line?: number } | null };

/** KPI カード用: 今・7日前の「今赤」「線越え」と、線越えの推移 */
export function cardNumbers(views: RedView[], metrics: MetricRow[], today: string) {
  const open = views.filter((v) => v.is_open).length;
  const over = views.filter((v) => v.overLine).length;
  const weekAgo = addDays(today, -7);
  const prevRow = [...metrics].filter((m) => m.recorded_at <= weekAgo).sort((a, b) => b.recorded_at.localeCompare(a.recorded_at))[0];
  const prevOver = prevRow ? Number(prevRow.payload?.over_line ?? NaN) : null;
  const asc = [...metrics].sort((a, b) => a.recorded_at.localeCompare(b.recorded_at)).slice(-14);
  return {
    open,
    over,
    prevOpen: prevRow ? prevRow.value : null,
    prevOver: prevOver != null && Number.isFinite(prevOver) ? prevOver : null,
    spark: asc.map((m) => {
      const n = Number(m.payload?.over_line);
      return Number.isFinite(n) ? n : null;
    }),
    sparkDates: asc.map((m) => m.recorded_at.slice(5).replace("-", "/")),
  };
}

export function mmdd(ymd: string | null | undefined): string {
  if (!ymd) return "—";
  const [, m, d] = ymd.split("-");
  return `${Number(m)}/${Number(d)}`;
}

export const CHANNEL_LABEL: Record<string, string> = { ops: "#ops", consult: "#consult", report: "#report", hub: "#ai-hub" };
