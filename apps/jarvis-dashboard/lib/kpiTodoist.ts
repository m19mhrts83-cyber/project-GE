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
  backfilled?: boolean;
};

export const WHO_LABEL: Record<keyof Who, string> = {
  owner: "松野さん本人（画面・アプリ）",
  ai_owner: "AI（松野さんのトークンのスクリプト）",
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
  completed: number;
  deleted: number;
  closed: number;
  byWho: Who;
  /** 新規 − 処置（＋なら残りが増えた） */
  net: number;
};

/** 届いた日だけの合計（days＝届いた日数）。届いた日が無ければ null */
export function sumTodoist(xs: (TodoistDay | null)[]): TodoistSum | null {
  const got = xs.filter((x): x is TodoistDay => x != null);
  if (!got.length) return null;
  const byWho: Who = { owner: 0, ai_owner: 0, ai_jarvis: 0 };
  let added = 0;
  let completed = 0;
  let deleted = 0;
  for (const x of got) {
    added += x.added;
    completed += sumWho(x.completed);
    deleted += sumWho(x.deleted);
    for (const k of Object.keys(byWho) as (keyof Who)[]) byWho[k] += x.completed[k] + x.deleted[k];
  }
  const closed = completed + deleted;
  return { days: got.length, added, completed, deleted, closed, byWho, net: added - closed };
}

/** 「新規 − 処置」を1行で。残りが増えたか減ったか */
export function netLine(s: TodoistSum | null, label: string): string {
  if (!s) return `${label}: 記録なし`;
  const dir = s.net > 0 ? `残りが ${s.net}件 増えた` : s.net < 0 ? `残りが ${-s.net}件 減った` : "残りは増減なし";
  return `${label}: 新規 ${s.added} − 処置 ${s.closed} ＝ ${s.net > 0 ? "+" : ""}${s.net}（${dir}）`;
}

/** 仮の線（土曜の KPI 見直しで松野さんが決める）: 7日で新規−処置が 0 以下（増えない） */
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
