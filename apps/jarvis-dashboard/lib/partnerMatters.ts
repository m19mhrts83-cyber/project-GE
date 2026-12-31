/**
 * パートナーの「用件」（アイテム826）。社ごとの 未返信・対応中・待ち・完了／残0 を決める純関数。DB は読まない。
 *
 * 置き場は台帳 comm_items の今ある欄だけ（新しい表・列は無い）:
 *   work_status … new/needs_reply=未着手・drafted=対応中・waiting=相手待ち・done=完了（確かめた根拠がある時だけ）
 *   due_on … 期限（次に確かめる日）
 *   payload.matter … 用件の見出し・待ちの種類・次の一手・Orca の番号・確かめた根拠・フォローの結果
 *   comm_links(todoist_task) … Todoist のタスク
 * 同じ判定を Mac の見張り（scripts/jarvis_partner_matter.py）も使う。例は tests/fixtures/partnerMatters.json で両方を試す。
 */
import policy from "../data/partnerMatterPolicy.json" with { type: "json" };
import { normFolder, type CommParty } from "./commHistory.ts";
import { orcaUrl } from "./kpiKeyBoard.ts";

export type WaitKind = "docs" | "them" | "owner";
export type StallReason = "overdue" | "long" | "owner";
export type MatterPayload = {
  label?: string;
  wait?: WaitKind | null;
  since?: string | null;
  next?: string | null;
  owner?: string | null;
  orca?: { bot: string; n: number }[];
  confirmed?: { at: string; basis: string; by?: string } | null;
  followups?: { at: string; by?: string; result: string }[];
};
export type MatterRow = {
  id: string;
  party_id: string | null;
  occurred_at: string;
  work_status: string;
  due_on: string | null;
  payload: { matter?: MatterPayload } | null;
};
export type TodoistSnap = { id: string; ok: boolean; checked?: boolean; at: string };
export type MatterState = "todo" | "doing" | "waiting" | "done" | "unconfirmed";
export type MatterView = {
  id: string;
  partyId: string | null;
  label: string;
  state: MatterState;
  stateLabel: string;
  wait: WaitKind | null;
  waitLabel: string | null;
  days: number;
  due: string | null;
  next: string | null;
  owner: string | null;
  reasons: StallReason[];
  confirmed: { at: string; basis: string } | null;
  lastFollowup: { at: string; result: string } | null;
  todoist: { id: string; url: string; read: "open" | "done" | "unreadable" }[];
  orca: { n: number; url: string }[];
};

export const WAIT_LABEL: Record<WaitKind, string> = { docs: "資料待ち", them: "相手待ち", owner: "本人の判断待ち" };
export const REASON_LABEL: Record<StallReason, string> = { overdue: "期限切れ", long: "待ちが長い", owner: "本人の判断待ち" };
export const STATE_LABEL: Record<MatterState, string> = {
  todo: "未着手",
  doing: "対応中",
  waiting: "相手待ち",
  done: "完了",
  unconfirmed: "未確認",
};

const DAY = 86_400_000;
const isDay = (s: unknown): s is string => typeof s === "string" && /^\d{4}-\d{2}-\d{2}$/.test(s);
export function jstDay(iso: string | number): string {
  const t = typeof iso === "number" ? iso : Date.parse(iso);
  return Number.isFinite(t) ? new Date(t + 9 * 3600_000).toISOString().slice(0, 10) : "";
}
const daysBetween = (a: string, b: string) => Math.max(0, Math.round((Date.parse(b) - Date.parse(a)) / DAY));

/** 1件の用件の今。today は JST の日付 */
export function evaluateMatter(row: Pick<MatterRow, "occurred_at" | "work_status" | "due_on" | "payload">, today: string) {
  const m = row.payload?.matter ?? {};
  const confirmed = isDay(m.confirmed?.at) && m.confirmed?.basis?.trim() ? { at: m.confirmed.at, basis: m.confirmed.basis.trim() } : null;
  const closed = row.work_status === "done" || row.work_status === "no_action";
  const state: MatterState = closed
    ? confirmed
      ? "done"
      : "unconfirmed"
    : row.work_status === "waiting"
      ? "waiting"
      : row.work_status === "drafted"
        ? "doing"
        : "todo";
  const known = m.wait === "docs" || m.wait === "them" || m.wait === "owner" ? m.wait : null;
  const wait: WaitKind | null = closed ? null : (known ?? (state === "waiting" ? "them" : null));
  const since = isDay(m.since) ? m.since : jstDay(row.occurred_at);
  const days = daysBetween(since, today);
  const due = isDay(row.due_on) ? row.due_on : null;
  const reasons: StallReason[] = [];
  if (!closed) {
    if (due && due < today) reasons.push("overdue");
    // 期限を決めた待ちは、その日までは止まりとしない
    if (wait && wait !== "owner" && !due && days >= policy.longWaitDays) reasons.push("long");
    if (wait === "owner") reasons.push("owner");
  }
  return { state, wait, days, due, reasons, confirmed };
}

export function matterView(row: MatterRow, today: string, todoistIds: string[], snaps: Map<string, TodoistSnap>, nowMs: number): MatterView {
  const m = row.payload?.matter ?? {};
  const e = evaluateMatter(row, today);
  const f = (m.followups ?? []).at(-1);
  return {
    id: row.id,
    partyId: row.party_id,
    label: m.label?.trim() || "（用件名なし）",
    ...e,
    stateLabel: STATE_LABEL[e.state],
    waitLabel: e.wait ? WAIT_LABEL[e.wait] : null,
    next: m.next?.trim() || null,
    owner: m.owner?.trim() || null,
    lastFollowup: f ? { at: f.at, result: f.result } : null,
    todoist: todoistIds.filter((id) => /^[A-Za-z0-9]+$/.test(id)).map((id) => {
      const s = snaps.get(id);
      const fresh = !!s?.ok && nowMs - Date.parse(s.at) <= policy.todoistFreshHours * 3600_000;
      return { id, url: `https://app.todoist.com/app/task/${id}`, read: !fresh ? "unreadable" as const : s!.checked ? "done" as const : "open" as const };
    }),
    orca: (m.orca ?? []).flatMap((o) => {
      const url = orcaUrl(o.bot, o.n);
      return url ? [{ n: o.n, url }] : [];
    }),
  };
}

export type Chip = { tone: "attention" | "warn" | "info" | "ok" | "none"; text: string };
export type CompanyStatus = { unread: number | null; matters: MatterView[]; chips: Chip[]; stalled: number };

const md = (day: string) => `${Number(day.slice(5, 7))}/${Number(day.slice(8, 10))}`;

export function matterText(v: MatterView): string {
  const head = v.state === "waiting" || !v.waitLabel ? (v.waitLabel ?? v.stateLabel) : `${v.stateLabel}・${v.waitLabel}`;
  const over = v.reasons.includes("overdue") ? "（期限切れ）" : "";
  return `${head} ${v.days}日${v.due ? `・期限 ${md(v.due)}${over}` : v.reasons.includes("long") ? "（長い）" : ""}`;
}

/**
 * 1社の状態。unread=null は未返信を読めなかった、mattersOk=false は用件を読めなかった。
 * 「完了・残0」は、確かめた日が最後のやり取り以降で、未返信・未完の用件・未完の Todoist が無い時だけ。
 */
export function companyStatus(o: { unread: number | null; mattersOk: boolean; matters: MatterView[]; lastExchangeAt: string }): CompanyStatus {
  const chips: Chip[] = [];
  const open = o.matters.filter((m) => m.state !== "done" && m.state !== "unconfirmed");
  if (o.unread) chips.push({ tone: "attention", text: `未返信 ${o.unread}件` });
  for (const m of open) chips.push({ tone: m.reasons.length ? "attention" : m.state === "waiting" ? "info" : "warn", text: matterText(m) });
  const unreadable = [
    o.unread == null ? "未返信" : "",
    !o.mattersOk ? "用件" : "",
    o.matters.some((m) => m.todoist.some((t) => t.read === "unreadable")) ? "Todoist" : "",
  ].filter(Boolean);
  if (unreadable.length) chips.push({ tone: "warn", text: `${unreadable.join("・")}を読めません` });
  if (!chips.length) {
    const last = jstDay(o.lastExchangeAt);
    const ok = o.matters
      .filter((m) => m.confirmed && m.confirmed.at >= last)
      .sort((a, b) => b.confirmed!.at.localeCompare(a.confirmed!.at))[0];
    const rest = o.matters.some((m) => m.state === "unconfirmed" || m.todoist.some((t) => t.read === "open"));
    chips.push(ok && !rest ? { tone: "ok", text: `完了・残0（${md(ok.confirmed!.at)} 確認）` } : { tone: "none", text: "未確認" });
  }
  return { unread: o.unread, matters: o.matters, chips, stalled: open.filter((m) => m.reasons.length).length };
}

/** 未返信（triage の pending）が、この社の物か。フォルダがあればフォルダ、無ければ名前 */
export function unreadBelongs(parties: Pick<CommParty, "partner_folder" | "name">[], t: { folder?: string | null; partner?: string | null }): boolean {
  const folders = new Set(parties.map((p) => normFolder(p.partner_folder)).filter(Boolean));
  return folders.size ? folders.has(normFolder(t.folder)) : parties.some((p) => p.name === t.partner);
}

/** 止まりの数（KPI と画面で同じ物を数える） */
export function countStalls(views: MatterView[]) {
  const open = views.filter((v) => v.state !== "done" && v.state !== "unconfirmed");
  const has = (r: StallReason) => open.filter((v) => v.reasons.includes(r)).length;
  const waits = { docs: 0, them: 0, owner: 0 };
  for (const v of open) if (v.wait) waits[v.wait] += 1;
  return { waits, open: open.length, stalled: open.filter((v) => v.reasons.length).length, overdue: has("overdue"), long: has("long"), owner: has("owner") };
}

/** 見張りの記録（integrity_checks・新しい順）から、Todoist のタスクごとの一番新しい読み取り結果 */
export function latestTodoistSnaps(rows: { metrics?: unknown }[]): Map<string, TodoistSnap> {
  const out = new Map<string, TodoistSnap>();
  for (const r of rows) {
    const list = (r.metrics as { todoist?: unknown } | null)?.todoist;
    if (!Array.isArray(list)) continue;
    for (const s of list as TodoistSnap[]) {
      if (typeof s?.id !== "string" || typeof s.at !== "string") continue;
      const prev = out.get(s.id);
      if (!prev || s.at > prev.at) out.set(s.id, s);
    }
  }
  return out;
}
