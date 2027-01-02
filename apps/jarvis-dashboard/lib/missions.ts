/**
 * ミッションの結論の一覧（アイテム865）。結論は owner_decisions（target_type=mission）、
 * 番号・テーマ・元スレッドなどの対応表は sync_meta の mission_index（scripts/jarvis_mission_index.py が書く）。
 * テーマ名や中身はこのリポに書かない（公開リポのため）。
 */
export type MissionState = "open" | "partly" | "concluded" | "dropped";
export type IndexIssue = { no?: string; sort?: number; label?: string; review_on?: string; note?: string; area?: string };
export type IndexMission = {
  no: string;
  title: string;
  aliases?: string[];
  thread?: string;
  items?: number[];
  state: MissionState;
  open_note?: string;
  /** 題と状態だけを出す */
  restricted?: boolean;
  docs?: { label: string; url?: string }[];
};
export type MissionIndex = { v: 1; missions: IndexMission[]; issues: Record<string, IndexIssue> };
export type ConclusionRow = {
  id: number;
  decided_at: string;
  action: string;
  employee: string | null;
  target_id: string;
  subject: string | null;
  final_text: string | null;
  review_on?: string | null;
  payload: Record<string, unknown> | null;
};
export type IssueState = "active" | "not_started" | "expired" | "revoked" | "unreadable";
export type IssueView = {
  key: string;
  no: string;
  title: string;
  text: string;
  state: IssueState;
  /** 「試行中」など。状態が有効の時だけ出す */
  label: string;
  scope: "standing" | "once" | "unknown";
  decidedOn: string;
  relayedBy: string;
  recordedBy: string;
  reviewOn: string;
  validUntil: string;
  condition: string;
  area: string;
  note: string;
  item: string;
  decisionId: number;
  prev: { id: number; text: string; decidedOn: string } | null;
};
export type MissionView = {
  no: string;
  title: string;
  aliases: string[];
  state: MissionState;
  restricted: boolean;
  openNote: string;
  threadUrl: string;
  items: number[];
  docs: { label: string; url: string }[];
  issues: IssueView[];
};
export type ScopeFilter = "all" | "standing" | "once";
export type StateFilter = "active" | "open" | "all";

export const MISSION_STATE_LABEL: Record<MissionState, string> = {
  open: "協議中",
  partly: "一部は協議中",
  concluded: "結論あり",
  dropped: "見送り確定",
};
export const ISSUE_STATE_LABEL: Record<IssueState, string> = {
  active: "有効",
  not_started: "まだ始まっていない",
  expired: "期限切れ",
  revoked: "取り消し",
  unreadable: "期限が読めない",
};
export const SCOPE_LABEL = { standing: "次回も", once: "今回だけ", unknown: "範囲の記録なし" } as const;

const THREAD_BASE = "https://aiwsnetwork.slack.com/archives/C0D0XMH3E6M/p";
const isObject = (v: unknown): v is Record<string, unknown> => Boolean(v) && typeof v === "object" && !Array.isArray(v);
const str = (v: unknown) => (typeof v === "string" ? v.trim() : "");

/** 対応表を読む。1件でも形が違えば null（欠けた一覧を正しい一覧として出さない） */
export function parseMissionIndex(raw: unknown): MissionIndex | null {
  let v = raw;
  if (typeof v === "string") {
    try {
      v = JSON.parse(v);
    } catch {
      return null;
    }
  }
  if (!isObject(v) || v.v !== 1 || !Array.isArray(v.missions) || !v.missions.length) return null;
  const nos = new Set<string>();
  for (const m of v.missions) {
    if (!isObject(m) || !/^\d{3}$/.test(str(m.no)) || !str(m.title) || !Object.hasOwn(MISSION_STATE_LABEL, str(m.state))) return null;
    if (nos.has(str(m.no))) return null;
    nos.add(str(m.no));
  }
  return { v: 1, missions: v.missions as IndexMission[], issues: isObject(v.issues) ? (v.issues as Record<string, IndexIssue>) : {} };
}

const jstDay = (iso: string) => {
  const t = Date.parse(iso);
  return Number.isNaN(t) ? "" : new Date(t + 9 * 3600_000).toISOString().slice(0, 10);
};
/** 期限・開始日。日付だけの時は日本時間で、期限はその日の終わり、開始はその日の始まり。読めなければ NaN */
function at(raw: string, edge: "start" | "end"): number {
  if (!/^\d{4}-\d{2}-\d{2}$/.test(raw)) return /[Zz]$|[+-]\d{2}:?\d{2}$/.test(raw) ? Date.parse(raw) : NaN;
  const t = Date.parse(`${raw}T00:00:00+09:00`);
  return edge === "end" ? t + 86400_000 : t;
}

/** 使える最後の日（日本時間） */
function lastDay(raw: string): string {
  const t = raw ? at(raw, "end") : NaN;
  return Number.isNaN(t) ? "" : jstDay(new Date(t - 1000).toISOString());
}

function stateOf(r: ConclusionRow, revoked: Set<number>, now: number): IssueState {
  const p = r.payload || {};
  if (r.action === "revoke" || revoked.has(r.id)) return "revoked";
  const from = str(p.valid_from);
  const until = str(p.valid_until);
  if ((from && Number.isNaN(at(from, "start"))) || (until && Number.isNaN(at(until, "end")))) return "unreadable";
  if (until && at(until, "end") <= now) return "expired";
  if (from && at(from, "start") > now) return "not_started";
  return "active";
}

/** CLI に欄が無かった頃の行は、出どころの文に「伝えた人=…」と入っている */
function relayedBy(p: Record<string, unknown>): string {
  const v = str(p.relayed_by) || (str(p.origin).match(/伝えた人=([^／]+)/)?.[1] ?? "").trim();
  return v === "なし" ? "" : v;
}

export function buildMissions(index: MissionIndex, rows: ConclusionRow[], now: number): { missions: MissionView[]; unlinked: number } {
  const revoked = new Set(rows.filter((r) => r.action === "revoke").map((r) => Number(r.payload?.revokes)).filter(Number.isFinite));
  const byKey = new Map<string, ConclusionRow[]>();
  for (const r of rows) byKey.set(r.target_id, [...(byKey.get(r.target_id) || []), r]);
  const threads = new Map(index.missions.filter((m) => m.thread).map((m) => [m.thread as string, m.no]));
  const issues = new Map<string, IssueView[]>();
  let unlinked = 0;

  for (const [key, all] of byKey) {
    const no = threads.get(key.split(":")[0]);
    if (!no) {
      unlinked++;
      continue;
    }
    // コメントは決定ではない
    const list = all.filter((r) => r.action !== "comment").sort((a, b) => Date.parse(b.decided_at) - Date.parse(a.decided_at) || b.id - a.id);
    // 取り消しの行は本文を持たないので、見せる文は元の判断の方
    const texts = list.filter((r) => r.action !== "revoke");
    const top = texts[0];
    if (!top) continue;
    const p = top.payload || {};
    const extra = index.issues[key] || {};
    const prev = texts[1];
    const scope = str(p.scope);
    issues.set(no, [
      ...(issues.get(no) || []),
      {
        key,
        no: extra.no || no,
        title: str(top.subject).replace(/^ミッション[\d-]+\s*結論[：:]\s*/, "") || "（題なし）",
        text: str(top.final_text),
        state: list[0].action === "revoke" ? "revoked" : stateOf(top, revoked, now),
        label: extra.label || "",
        scope: scope === "standing" || scope === "once" ? scope : "unknown",
        decidedOn: jstDay(top.decided_at),
        relayedBy: relayedBy(p),
        recordedBy: str(top.employee),
        reviewOn: str(top.review_on) || str(p.review_on) || extra.review_on || "",
        validUntil: lastDay(str(p.valid_until)),
        condition: str(p.condition),
        area: extra.area || "",
        note: extra.note || "",
        item: key.split(":")[1] || "",
        decisionId: top.id,
        prev: prev ? { id: prev.id, text: str(prev.final_text), decidedOn: jstDay(prev.decided_at) } : null,
      },
    ]);
  }

  const order = (i: IssueView) => index.issues[i.key]?.sort ?? Number.MAX_SAFE_INTEGER;
  const missions = [...index.missions]
    .sort((a, b) => a.no.localeCompare(b.no))
    .map((m): MissionView => {
      const head = { no: m.no, title: m.title, state: m.state, restricted: Boolean(m.restricted) };
      // 題と状態だけの物は、ここで落として画面へ渡さない
      if (m.restricted) return { ...head, aliases: [], openNote: "", threadUrl: "", items: [], docs: [], issues: [] };
      return {
        ...head,
        aliases: m.aliases || [],
        openNote: m.open_note || "",
        threadUrl: m.thread && /^\d+\.\d+$/.test(m.thread) ? THREAD_BASE + m.thread.replace(".", "") : "",
        items: m.items || [],
        docs: (m.docs || []).map((d) => ({ label: d.label, url: /^(https:\/\/|\/(?!\/))/.test(d.url || "") ? (d.url as string) : "" })),
        issues: (issues.get(m.no) || []).sort((a, b) => order(a) - order(b) || a.decisionId - b.decisionId),
      };
    });
  return { missions, unlinked };
}

/** 協議中の物は、絞り込みに関係なく「結論なし」と分かるように残す（適用範囲で絞った時は出さない） */
export function filterMissions(missions: MissionView[], state: StateFilter, scope: ScopeFilter): MissionView[] {
  return missions.flatMap((m) => {
    const isOpen = m.state === "open" || m.state === "partly";
    if (state === "open") return isOpen ? [{ ...m, issues: [] }] : [];
    const issues = m.issues.filter((i) => (state === "all" || i.state === "active") && (scope === "all" || i.scope === scope));
    return issues.length || (scope === "all" && (isOpen || state === "all")) ? [{ ...m, issues }] : [];
  });
}

export const isStateFilter = (v: unknown): v is StateFilter => v === "active" || v === "open" || v === "all";
export const isScopeFilter = (v: unknown): v is ScopeFilter => v === "all" || v === "standing" || v === "once";
