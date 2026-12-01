/**
 * /agent-team「いま、誰が・いつ・何を自動でしているか」の組み立て。
 *
 * 値は持たない。時刻・曜日は data/agentTeamSchedule.json、社員の番号・名前・状態と隊長・Grok 部長の名前は
 * data/agentTeam.json、顔は data/slackCaptainFaces.json から受け取る（呼び出し側が渡す）。
 */

export type RunStatus = "run" | "dev" | "cand";
export type BlockTone = "orca" | "grok" | "banto" | "dx";

type Ref = {
  block: string;
  /** 社員番号（agentTeam.json の agents） */
  agent?: string;
  /** 隊長の室番号。"000" は全体リーダー */
  lead?: string;
  /** Grok Bot の id */
  bot?: string;
  /** 表示名を上書き／名簿に無い相手の名前 */
  who?: string;
  /** 社員（agent）は名簿の状態が優先。それ以外はここで指定 */
  status?: string;
  what: string;
};

export type ScheduleSource = {
  as_of: string;
  source_note: string;
  window: { start: string; end: string };
  statuses: Record<string, string>;
  status_map: Record<string, string>;
  blocks: Array<{
    key: string;
    tone: string;
    name?: string;
    lead?: string;
    dept?: string;
    face?: string;
    mark?: string;
    role?: string;
    how: string;
  }>;
  events: Array<Ref & { time: string; days?: number[] | string; month_week?: number }>;
  always: Array<Ref & { title: string }>;
  monthly: Array<Ref & { when: string; time: string }>;
};

export type TeamSource = {
  team_lead?: { id: string; name: string };
  departments: Array<{ id: string; name: string; lead?: { name: string } }>;
  agents: Array<{ id: string; name: string; status: string }>;
  grok?: { bots: Array<{ id: string; code: string; name: string }> };
};

export type FaceSource = { captains: Record<string, { icon_url: string } | undefined> };

export type TimelineBlock = {
  key: string;
  tone: BlockTone;
  name: string;
  role: string;
  how: string;
  /** 顔の画像。無ければ mark（頭文字）の丸 */
  icon: string;
  mark: string;
};

export type TimelineEvent = {
  id: number;
  time: string;
  min: number;
  block: string;
  who: string;
  what: string;
  status: RunStatus;
  /** 0=日〜6=土。null は毎日 */
  days: number[] | null;
  /** 第何週だけか（1 = 第1◯曜） */
  monthWeek: number | null;
};

export type TimelineAlways = { block: string; title: string; what: string; status: RunStatus };

export type TimelineRegular = { when: string; who: string; what: string; status: RunStatus };

export type Timeline = {
  asOf: string;
  sourceNote: string;
  startMin: number;
  endMin: number;
  statuses: Record<RunStatus, string>;
  blocks: TimelineBlock[];
  events: TimelineEvent[];
  always: TimelineAlways[];
  /** 週・月の定例の表 */
  regular: TimelineRegular[];
  /** 引けなかった参照（テストで空を確かめる） */
  problems: string[];
};

export const DAY_NAMES = ["日", "月", "火", "水", "木", "金", "土"] as const;
const WEEKDAYS = [1, 2, 3, 4, 5];

export function toMinutes(time: string): number {
  const m = /^(\d{1,2}):(\d{2})$/.exec(time);
  if (!m) return NaN;
  return Number(m[1]) * 60 + Number(m[2]);
}

export function formatMinutes(min: number): string {
  const h = Math.floor(min / 60) % 24;
  return `${String(h).padStart(2, "0")}:${String(min % 60).padStart(2, "0")}`;
}

export function runsOn(event: Pick<TimelineEvent, "days">, day: number): boolean {
  return event.days === null || event.days.includes(day);
}

export function daysLabel(days: number[] | null, monthWeek: number | null = null): string {
  if (days === null) return "毎日";
  if (monthWeek) return `第${monthWeek}${days.map((d) => DAY_NAMES[d]).join("・")}曜`;
  if (days.join() === WEEKDAYS.join()) return "平日";
  return days.map((d) => DAY_NAMES[d]).join("・");
}

/** 日本時間の曜日（サーバーは UTC なので変換する） */
export function dayOfWeekJst(now: Date): number {
  return new Date(now.getTime() + 9 * 60 * 60 * 1000).getUTCDay();
}

export function buildTimeline(schedule: ScheduleSource, team: TeamSource, faces: FaceSource): Timeline {
  const problems: string[] = [];
  const agents = new Map(team.agents.map((a) => [a.id, a]));
  const depts = new Map(team.departments.map((d) => [d.id, d]));
  const bots = new Map((team.grok?.bots || []).map((b) => [b.id, b]));
  const blockKeys = new Set(schedule.blocks.map((b) => b.key));

  const leadName = (id: string): string => {
    const name = team.team_lead?.id === id ? team.team_lead.name : depts.get(id)?.lead?.name;
    if (!name) problems.push(`隊長が名簿に無い: ${id}`);
    return name || id;
  };

  /** 名前と状態を決める。画面に出さないもの（停止・廃止・引けない）は null */
  const resolve = (ref: Ref): { who: string; status: RunStatus } | null => {
    if (!blockKeys.has(ref.block)) {
      problems.push(`隊が無い: ${ref.block}（${ref.what}）`);
      return null;
    }
    let who = ref.who || "";
    let rawStatus = ref.status || "";
    if (ref.agent) {
      const a = agents.get(ref.agent);
      if (!a) {
        problems.push(`社員が名簿に無い: ${ref.agent}`);
        return null;
      }
      // 「停止（◯◯へ移管）」のように理由が続くので前方一致
      if (/^(停止|廃止)/.test(a.status)) return null;
      who ||= `${a.id} ${a.name}`;
      rawStatus = schedule.status_map[a.status] || "cand";
    } else if (ref.lead) {
      who ||= leadName(ref.lead);
    } else if (ref.bot) {
      const b = bots.get(ref.bot);
      if (!b) {
        problems.push(`Grok Bot が名簿に無い: ${ref.bot}`);
        return null;
      }
      who ||= `${b.code} ${b.name}`;
    }
    if (!who || !(rawStatus in schedule.statuses)) {
      problems.push(`名前か状態が無い: ${ref.block} ${ref.what}`);
      return null;
    }
    return { who, status: rawStatus as RunStatus };
  };

  const blocks: TimelineBlock[] = schedule.blocks.map((b) => {
    const dept = b.dept ? depts.get(b.dept) : undefined;
    if (b.dept && !dept) problems.push(`室が名簿に無い: ${b.dept}`);
    const name = b.name || (b.lead ? leadName(b.lead) : b.key);
    return {
      key: b.key,
      tone: b.tone as BlockTone,
      name,
      role: b.role || (dept ? `${dept.id} ${dept.name}` : ""),
      how: b.how,
      icon: (b.face && faces.captains[b.face]?.icon_url) || "",
      mark: b.mark || name.slice(0, 1),
    };
  });

  const events: TimelineEvent[] = [];
  for (const e of schedule.events) {
    const hit = resolve(e);
    if (!hit) continue;
    const min = toMinutes(e.time);
    if (Number.isNaN(min)) {
      problems.push(`時刻が読めない: ${e.time}（${e.what}）`);
      continue;
    }
    events.push({
      id: events.length,
      time: e.time,
      min,
      block: e.block,
      who: hit.who,
      what: e.what,
      status: hit.status,
      days: e.days === "weekdays" ? WEEKDAYS : Array.isArray(e.days) ? e.days : null,
      monthWeek: e.month_week ?? null,
    });
  }
  events.sort((a, b) => a.min - b.min);
  events.forEach((e, i) => (e.id = i));

  const always: TimelineAlways[] = [];
  for (const a of schedule.always) {
    const hit = resolve(a);
    if (hit) always.push({ block: a.block, title: a.title, what: a.what, status: hit.status });
  }

  // 表の並び: 平日 → 曜日順（日〜土）→ 月の定例
  const order = (e: TimelineEvent) => (e.days!.length > 2 ? -1 : e.days![0]);
  const weekly = events
    .filter((e) => e.days !== null)
    .sort((a, b) => Number(!!a.monthWeek) - Number(!!b.monthWeek) || order(a) - order(b) || a.min - b.min);
  const regular: TimelineRegular[] = weekly.map((e) => ({
    when: `${daysLabel(e.days, e.monthWeek)} ${e.time}`,
    who: e.who,
    what: e.what,
    status: e.status,
  }));
  for (const m of schedule.monthly) {
    const hit = resolve(m);
    if (hit) regular.push({ when: `${m.when} ${m.time}`, who: hit.who, what: m.what, status: hit.status });
  }

  return {
    asOf: schedule.as_of,
    sourceNote: schedule.source_note,
    startMin: toMinutes(schedule.window.start),
    endMin: toMinutes(schedule.window.end),
    statuses: schedule.statuses as Record<RunStatus, string>,
    blocks,
    events,
    always,
    regular,
    problems,
  };
}
