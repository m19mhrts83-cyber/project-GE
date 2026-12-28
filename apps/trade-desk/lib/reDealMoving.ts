/**
 * /deals の先頭に出す「動いている物件」（アイテム740 PR5）。点数・14日の枠・絞り込みに関係なく、動いている物は全部載せる。
 * 段階・担当・次の一手・期限は星取表の判定（hoshitori.ts）をそのまま使い、ここでは決めない。
 * Slack の親（113）も /api/re/summary?view=board の moving を読むので、画面と Slack で同じ物が出る。
 * 純関数だけ（読むのは hoshitoriLoad.ts と components/MovingDealsSection.tsx）。
 */
import { STEPS, buildBoard, cardFor, type Card, type DealRow, type HoshitoriInput, type NextAction } from "./hoshitori";
import { isWaitingOwner } from "./hoshitoriSummary";

export const NO_DUE = "期限なし";

type Thread = { channel?: string; ts?: string; state?: string; deleted_at?: string | null };
export type SeatRow = { key: string; value: unknown };
export type MovingRow = {
  id: string;
  title: string;
  stage: string;
  owner: string;
  next: string;
  /** YYYY-MM-DD。無ければ null（画面は「期限なし」と赤で出す） */
  due: string | null;
  overdue: boolean;
  /** 松野さん待ちの理由。待ちでなければ null */
  waiting: string | null;
  slackUrl: string | null;
  lastAt: string | null;
};

const SEAT_PREFIX = "purchase_thread:";
const threadOf = (d: DealRow): Thread => {
  const v = (d.summary_json || {}).slack_deal_active;
  return v && typeof v === "object" ? (v as Thread) : {};
};
const usable = (t: Thread) => !!(t.channel && t.ts) && t.state !== "missing" && !t.deleted_at;
const isLive = (t: Thread) => usable(t) && t.state !== "closed";

export function slackThreadUrl(channel: string, ts: string): string | null {
  if (!/^[CG][A-Z0-9]+$/.test(channel) || !/^\d+\.\d+$/.test(ts)) return null;
  return `https://slack.com/archives/${channel}/p${ts.replace(".", "")}`;
}

/** 物件購入のスレッドの台帳（sync_meta の purchase_thread:*）→ 案件 id ごとのスレッド */
export function seatThreads(rows: SeatRow[]): Map<string, Thread> {
  const out = new Map<string, Thread>();
  for (const r of rows) {
    let v = r.value;
    if (typeof v === "string") {
      try {
        v = JSON.parse(v);
      } catch {
        continue;
      }
    }
    const seat = (v || {}) as Thread & { aliases?: string[] };
    if (seat.state !== "posted" || !usable(seat)) continue;
    for (const id of [r.key.slice(SEAT_PREFIX.length), ...(seat.aliases || [])]) out.set(id, seat);
  }
  return out;
}

/** 星取表に載る物件＋買付・融資の段階の物件＋Slack のスレッドが生きている物件。見送りは入れない。 */
export function movingCards(input: HoshitoriInput, now: number = Date.now()): Card[] {
  const cards = [...buildBoard(input, now).active];
  const seen = new Set(cards.flatMap((c) => c.memberIds));
  for (const d of input.deals) {
    if (seen.has(d.id) || ["passed", "purchased", "archived"].includes(d.status || "")) continue;
    if (d.status !== "offer" && d.status !== "loan" && !isLive(threadOf(d))) continue;
    const card = cardFor(input, d.id, now);
    if (!card) continue;
    card.memberIds.forEach((id) => seen.add(id));
    if (!card.passed) cards.push(card);
  }
  return cards;
}

/** 案件 id → 担当・次の一手・期限（113 が Slack の親に書く） */
export function movingNext(cards: Card[]): Record<string, NextAction> {
  return Object.fromEntries(cards.flatMap((c) => c.memberIds.map((id) => [id, c.next])));
}

export function movingRows(input: HoshitoriInput, seats: Map<string, Thread>, now: number = Date.now()): MovingRow[] {
  const byId = new Map(input.deals.map((d) => [d.id, d]));
  const today = new Date(now + 9 * 3600_000).toISOString().slice(0, 10);
  const rows = movingCards(input, now).map((c): MovingRow => {
    const own = c.memberIds.flatMap((id) => (byId.has(id) ? [threadOf(byId.get(id)!)] : []));
    const thread =
      own.find(isLive) || c.memberIds.map((id) => seats.get(id)).find((t) => !!t) || own.find(usable);
    const asked = own.some((t) => isLive(t) && t.state === "needs_check");
    return {
      id: c.id,
      title: c.title,
      stage: STEPS.find((s) => s.key === c.current)?.label || "",
      owner: c.next.owner,
      next: c.next.text,
      due: c.next.due,
      overdue: !!c.next.due && c.next.due < today,
      waiting: isWaitingOwner(c) ? "次の一手が松野さん" : asked ? "Slack の「どうしますか？」に未回答" : null,
      slackUrl: thread ? slackThreadUrl(thread.channel!, thread.ts!) : null,
      lastAt: c.lastAt,
    };
  });
  const t = (iso: string | null) => (iso ? Date.parse(iso) || 0 : 0);
  return rows.sort(
    (a, b) => Number(!!b.waiting) - Number(!!a.waiting) || Number(b.overdue) - Number(a.overdue) || t(b.lastAt) - t(a.lastAt)
  );
}
