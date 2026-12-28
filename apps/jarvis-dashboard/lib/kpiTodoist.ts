/**
 * KPI タブ「Todoist の件数」（アイテム591）の数え方。純関数だけ（読みは app/kpi/page.tsx、送り元は Mac の scripts/jarvis_kpi_todoist_daily.py）。
 * 残り・新規・処置（完了／削除・誰が閉じたか）・期日切れ・30日動きなしを日ごとに。読めない日は 0 にせず null（未接続）。
 * タスクの題名などは持たない（数とプロジェクト名だけ）。
 */
export type Who = { owner: number; ai_owner: number; ai_jarvis: number };

export type TodoistDay = {
  day: string;
  remaining: number | null;
  by_project?: Record<string, number>;
  added: number;
  completed: Who;
  deleted: Who;
  uncompleted?: number;
  overdue: number | null;
  stale30: number | null;
  observed?: boolean;
  /** 今日の行＝朝の集計の時点までの途中の値 */
  partial?: boolean;
  /** その日に見た実数（remaining は、過去の日ならその日の終わりの値） */
  observed_remaining?: number | null;
  backfilled?: boolean;
};

export const WHO_LABEL: Record<keyof Who, string> = {
  owner: "松野さん本人（画面・アプリ）",
  ai_owner: "AI（松野さんの権限のスクリプト・連携アプリ）",
  ai_jarvis: "AI（Jarvis 分身のトークン）",
};

export const sumWho = (w: Who) => w.owner + w.ai_owner + w.ai_jarvis;

/** 日ごとに並べる。届いていない日は null（0 と偽らない） */
export function todoistSeries(rows: { recorded_at: string; payload: TodoistDay | null }[], days: string[]): (TodoistDay | null)[] {
  const m = new Map(rows.filter((r) => r.payload).map((r) => [String(r.recorded_at).slice(0, 10), r.payload as TodoistDay]));
  return days.map((d) => m.get(d) ?? null);
}

export type TodoistSum = {
  days: number;
  added: number;
  /** 戻し（完了から開き直した数） */
  reopened: number;
  completed: number;
  deleted: number;
  closed: number;
  byWho: Who;
  /** 新規 ＋ 戻し − 処置（＋なら残りが増えた） */
  net: number;
};

/** 届いた日だけの合計（days＝届いた日数）。届いた日が無ければ null */
export function sumTodoist(xs: (TodoistDay | null)[]): TodoistSum | null {
  const got = xs.filter((x): x is TodoistDay => x != null);
  if (!got.length) return null;
  const byWho: Who = { owner: 0, ai_owner: 0, ai_jarvis: 0 };
  let added = 0;
  let reopened = 0;
  let completed = 0;
  let deleted = 0;
  for (const x of got) {
    added += x.added;
    reopened += x.uncompleted ?? 0;
    completed += sumWho(x.completed);
    deleted += sumWho(x.deleted);
    for (const k of Object.keys(byWho) as (keyof Who)[]) byWho[k] += x.completed[k] + x.deleted[k];
  }
  const closed = completed + deleted;
  return { days: got.length, added, reopened, completed, deleted, closed, byWho, net: added + reopened - closed };
}

/** 「新規 ＋ 戻し − 処置」を1行で（戻しが無ければ省く）。残りが増えたか減ったか */
export function netLine(s: TodoistSum | null, label: string): string {
  if (!s) return `${label}: 記録なし`;
  const dir = s.net > 0 ? `残りが ${s.net}件 増えた` : s.net < 0 ? `残りが ${-s.net}件 減った` : "残りは増減なし";
  return `${label}: 新規 ${s.added}${s.reopened ? ` ＋ 戻し ${s.reopened}` : ""} − 処置 ${s.closed} ＝ ${s.net > 0 ? "+" : ""}${s.net}（${dir}）`;
}

/**
 * 推移と「N回続けて悪化」に使う残り。1日が終わった日だけ（最後の日＝今日と、途中のままの行は null）。
 * 朝5時台の「今日」は前の日の終わりとほぼ同じ値なので、点に入れると連続の数が毎朝途切れる。
 */
export function closedRemaining(series: (TodoistDay | null)[]): (number | null)[] {
  return series.slice(0, -1).map((x) => (x && !x.partial ? x.remaining : null));
}

/** 仮の線（土曜の KPI 見直しで松野さんが決める）: 7日で新規＋戻し−処置が 0 以下（増えない） */
export const NET_LIMIT_7D = 0;

export type TodoistMeta = {
  generated_at?: string;
  ok?: boolean;
  today?: { remaining: number; overdue: number; stale30: number };
  last_error?: { at: string; error?: string };
};

export function parseTodoistMeta(v: string | null | undefined): TodoistMeta | null {
  if (!v) return null;
  try {
    const o = JSON.parse(v);
    return o && typeof o === "object" ? (o as TodoistMeta) : null;
  } catch {
    return null;
  }
}

/* ---- 数字の元を1つにそろえる（アイテム592）。Todoist の残り・期日切れの正は kpi_todoist_day ---- */

/** 期日切れが入っている一番新しい日（期日切れは実数を見た日にだけ入る） */
export function latestOverdue(series: (TodoistDay | null)[]): { day: string; value: number } | null {
  for (let i = series.length - 1; i >= 0; i--) {
    const x = series[i];
    if (x && typeof x.overdue === "number") return { day: x.day, value: x.overdue };
  }
  return null;
}

/** 残りが入っている一番新しい日 */
export function latestRemaining(series: (TodoistDay | null)[]): { day: string; value: number } | null {
  for (let i = series.length - 1; i >= 0; i--) {
    const x = series[i];
    if (x && typeof x.remaining === "number") return { day: x.day, value: x.remaining };
  }
  return null;
}

/** 週ごとの期日切れ（その週の中で、期日切れが入っている最後の日の値）。無い週は null */
export function overdueWeekly(series: (TodoistDay | null)[], weeks: string[]): (number | null)[] {
  return weeks.map((w, i) => {
    const next = weeks[i + 1];
    const inWeek = series.filter((x): x is TodoistDay => !!x && typeof x.overdue === "number" && x.day >= w && (!next || x.day < next));
    return inWeek.length ? (inWeek[inWeek.length - 1].overdue as number) : null;
  });
}

/**
 * 仕事の流れ（週ごと）の Todoist の「今の残数」を、kpi_todoist_day の残りに合わせる。
 * 今週（最後の週）の中に実数の日がある時だけ差し替える。過去の週は触らない。
 */
export function alignOpenNow<T extends { week_start: string; open_end: number }>(series: (T | null)[], latest: { day: string; value: number } | null): (T | null)[] {
  const last = series[series.length - 1];
  if (!last || !latest || latest.day < last.week_start) return series;
  return [...series.slice(0, -1), { ...last, open_end: latest.value }];
}
