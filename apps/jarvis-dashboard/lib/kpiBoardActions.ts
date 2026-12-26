/**
 * KPI ボードのボタン「済み・あとで・担当に渡す」（アイテム592・2026-12-23 大佐了承）— 決まりをまとめた純関数。
 * 書くのは app/actions/kpiBoard.ts、拾うのは Orca の定時＋大佐（scripts/jarvis_kpi_board_handoff.py）。ここは形と効き方だけ。
 *
 * 効き方:
 * - あとで: 次の日の朝 7:00（日本時間）まで一覧から隠す。
 * - 済み: 同じ時刻まで「済みにした」と薄く出し、松野さんの番の数から外す。次の日も元の数字が赤・黄なら行は元に戻る。
 * - 担当に渡す: 行を「担当が持っている」へ移し、札を「渡し済み」にする。7日たっても赤・黄なら松野さんの番へ戻る。
 * どれも元の数字は変えない（隠す・移すのは画面の一覧だけ）。
 *
 * 取り消し（直し v2 の 3段目・2026-12-24 アルテイシアの点検）:
 * - 押した時に操作 ID（op_id）付きで保存し、保存が受け付けられてから「済み」と出す。
 * - 取り消しは、同じ操作 ID を指して打ち消す行（action=undo・undo_of=その操作 ID）を足す。元の行は消さない。
 * - 一覧に効かせる時は、打ち消された押下を無かった物として扱う（effectiveActions）。
 */
import type { TurnItem } from "./kpiBoards.ts";

export type BoardAction = "done" | "later" | "handoff";

export const BOARD_ACTIONS: BoardAction[] = ["done", "later", "handoff"];

export const ACTION_LABEL: Record<BoardAction, string> = { done: "済み", later: "あとで", handoff: "担当に渡す" };

/** 判断の記録（owner_decisions）に残す時の action。担当に渡すは判断として残さない（受け皿の行だけ） */
export const DECISION_ACTION: Record<Exclude<BoardAction, "handoff">, "done" | "snoozed"> = { done: "done", later: "snoozed" };

/** 大佐へ渡した行が、松野さんの番へ戻るまでの日数 */
export const HANDOFF_KEEP_DAYS = 7;
/** 隠すのをやめる時刻（日本時間の朝） */
export const WAKE_HOUR_JST = 7;

const JST_MS = 9 * 3_600_000;
const DAY = 86_400_000;

export const dayJst = (ms: number) => new Date(ms + JST_MS).toISOString().slice(0, 10);

/** 次の日の朝 7:00（日本時間）。夜中 0〜7時に押しても「次の日」の朝まで */
export function hideUntil(nowMs: number): string {
  const nextDay = new Date(Date.parse(`${dayJst(nowMs)}T00:00:00Z`) + DAY).toISOString().slice(0, 10);
  return new Date(Date.parse(`${nextDay}T0${WAKE_HOUR_JST}:00:00+09:00`)).toISOString();
}

/** 同じ行・同じボタン・同じ日（日本時間）は1回だけ */
export function idemKey(rowId: string, action: BoardAction, nowMs: number): string {
  return `kpi_board:${rowId}:${action}:${dayJst(nowMs)}`;
}

/** 操作 ID（画面が1押しごとに作る UUID）。送り直しても同じ ID なので、表には1行しか入らない */
export const isOpId = (v: unknown): v is string => typeof v === "string" && /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/.test(v);
export const opKey = (opId: string) => `kpi_board:op:${opId}`;
export const undoKey = (opId: string) => `kpi_board:undo:${opId}`;

export type PressInput = { rowId: string; action: string; title?: string | null; value?: string | null; href?: string | null; opId?: string | null };

export type BoardActionRow = {
  row_id: string;
  action: BoardAction;
  title: string | null;
  value: string | null;
  href: string | null;
  hide_until: string | null;
  handoff_state: "pending" | "sent" | "failed" | null;
  idem_key: string;
  /** 操作 ID。あれば鍵も操作 ID から作る（無いのは、列を足す前の古い形） */
  op_id?: string;
};

/** 取り消しの行（打ち消す行）。元の行と同じ row_id・題を持ち、undo_of で元の操作 ID を指す */
export type UndoRow = {
  row_id: string;
  action: "undo";
  title: string | null;
  value: string | null;
  href: string | null;
  hide_until: null;
  handoff_state: null;
  idem_key: string;
  op_id: string;
  undo_of: string;
};

/** 同じ操作を2回取り消しても1行（鍵は元の操作 ID から作る） */
export function undoRow(target: { row_id: string; title: string | null; value: string | null; href: string | null; op_id: string }, undoOpId: string): UndoRow {
  return { row_id: target.row_id, action: "undo", title: target.title, value: target.value, href: target.href, hide_until: null, handoff_state: null, idem_key: undoKey(target.op_id), op_id: undoOpId, undo_of: target.op_id };
}

const cut = (v: unknown, n: number) => {
  const t = String(v ?? "").trim();
  return t ? t.slice(0, n) : null;
};

/** 画面から来た押下を、表に入れる形へ。おかしな値は弾く（開く先はアプリの中の道だけ） */
export function pressRow(i: PressInput, nowMs: number): { ok: true; row: BoardActionRow } | { ok: false; error: string } {
  const rowId = String(i.rowId ?? "").trim();
  if (!/^[a-z0-9_]+(:[A-Za-z0-9_\-]+)?$/.test(rowId) || rowId.length > 200) return { ok: false, error: "行が不正です" };
  if (!BOARD_ACTIONS.includes(i.action as BoardAction)) return { ok: false, error: "ボタンの種類が不正です" };
  const action = i.action as BoardAction;
  const href = cut(i.href, 300);
  if (i.opId != null && !isOpId(i.opId)) return { ok: false, error: "操作 ID が不正です" };
  return {
    ok: true,
    row: {
      row_id: rowId,
      action,
      title: cut(i.title, 200),
      value: cut(i.value, 60),
      href: href && /^\/(?!\/)/.test(href) ? href : null,
      hide_until: action === "handoff" ? null : hideUntil(nowMs),
      handoff_state: action === "handoff" ? "pending" : null,
      idem_key: i.opId ? opKey(i.opId) : idemKey(rowId, action, nowMs),
      ...(i.opId ? { op_id: i.opId } : {}),
    },
  };
}

export type StoredAction = {
  row_id: string;
  action: BoardAction | "undo";
  created_at: string;
  hide_until: string | null;
  handoff_state: "pending" | "sent" | "failed" | "cancelled" | null;
  handoff_at: string | null;
  op_id?: string | null;
  undo_of?: string | null;
  /** 渡した結果（大佐がアイテムにした後に書く）: 渡した先の呼び名と、アイテムの番号。列を足す前の表では無い */
  handoff_to?: string | null;
  handoff_item?: number | null;
};

type LiveAction = StoredAction & { action: BoardAction };

/** 有効な押下だけ（古い順）。打ち消す行と、打ち消された押下、取り消した「担当に渡す」は除く */
export function effectiveActions(actions: StoredAction[]): LiveAction[] {
  const undone = new Set(actions.filter((a) => a.action === "undo" && a.undo_of).map((a) => a.undo_of as string));
  return actions
    .filter((a): a is LiveAction => a.action !== "undo" && a.handoff_state !== "cancelled" && !(a.op_id && undone.has(a.op_id)))
    .sort((x, y) => x.created_at.localeCompare(y.created_at));
}

/**
 * 同じ行・同じボタンを同じ日（日本時間）にもう一度押した時の、前の有効な押下。あれば新しい行は足さない。
 * 取り消した後・渡せなかった後は、押し直せる（null を返す）。
 */
export function sameDayPress(actions: StoredAction[], rowId: string, action: BoardAction, nowMs: number): LiveAction | null {
  const mine = effectiveActions(actions).filter((a) => a.row_id === rowId);
  const last = mine[mine.length - 1];
  if (!last || last.action !== action || dayJst(Date.parse(last.created_at)) !== dayJst(nowMs)) return null;
  if (action === "handoff" && last.handoff_state === "failed") return null;
  return last;
}

export type MarkKind = "done" | "handoff_sent" | "handoff_pending" | "handoff_failed";
export type RowMark = { kind: MarkKind; text: string; /** 取り消せる押下の操作 ID（済み・渡す手続き中） */ opId?: string | null; /** 渡した先のアイテムの番号（大佐がアイテムにした後） */ item?: number | null };

/** 渡した先の呼び名の長さの上限（表の handoff_to と同じ） */
export const HANDOFF_TO_MAX = 40;

/** 渡した結果（渡した先・アイテムの番号）。おかしな値は「無い」と扱う */
export function handoffResult(a: Pick<StoredAction, "handoff_to" | "handoff_item">): { to: string | null; item: number | null } {
  const to = typeof a.handoff_to === "string" ? a.handoff_to.replace(/\s+/g, " ").trim().slice(0, HANDOFF_TO_MAX) : "";
  const n = Number(a.handoff_item);
  return { to: to || null, item: a.handoff_item != null && Number.isInteger(n) && n > 0 ? n : null };
}

/**
 * 「担当に渡す」を押した後の札の字。次の工程へ進んだかを、その行で読めるようにする（締めの分 C1）。
 * - 大佐がアイテムにした（sent）: 「渡した先: <担当>・アイテム<N>」。番号がまだ書かれていない行は「担当に渡し済み」。
 * - まだ（pending）: 「渡し中」。
 */
export function handoffMarkText(a: Pick<StoredAction, "handoff_state" | "handoff_at" | "created_at" | "handoff_to" | "handoff_item">, tantouName: string): string {
  if (a.handoff_state === "failed") return "渡せていない（もう一度押す）";
  if (a.handoff_state !== "sent") return `渡し中（${tantouName}がアイテムにするのを待っている）`;
  const r = handoffResult(a);
  const when = hm(a.handoff_at || a.created_at);
  if (r.item == null) return r.to ? `渡した先: ${r.to}（${when}）` : `担当に渡し済み（${when}）`;
  return `渡した先: ${r.to ?? tantouName}・アイテム${r.item}（${when}）`;
}

export type MarkedItem = TurnItem;

const hm = (iso: string) =>
  new Intl.DateTimeFormat("ja-JP", { timeZone: "Asia/Tokyo", month: "numeric", day: "numeric", hour: "2-digit", minute: "2-digit" }).format(new Date(iso));

/**
 * 押したボタンを一覧に効かせる。行ごとに一番新しい押下だけを見る。
 * 期限を過ぎた「済み・あとで」と、7日を過ぎた「担当に渡す」は効かせない（行は元に戻る）。
 */
export function applyActions(items: TurnItem[], actions: StoredAction[], nowMs: number, tantouName: string): { items: MarkedItem[]; hidden: number } {
  const latest = new Map<string, LiveAction>();
  for (const a of effectiveActions(actions)) latest.set(a.row_id, a);
  let hidden = 0;
  const out: MarkedItem[] = [];
  for (const it of items) {
    const a = it.turn === "owner" ? latest.get(it.id) : undefined;
    if (!a) {
      out.push(it);
      continue;
    }
    if (a.action === "handoff") {
      if (nowMs - Date.parse(a.created_at) > HANDOFF_KEEP_DAYS * DAY) {
        out.push(it);
        continue;
      }
      const res = handoffResult(a);
      const text = handoffMarkText(a, tantouName);
      const mark: RowMark =
        a.handoff_state === "sent"
          ? { kind: "handoff_sent", text, item: res.item }
          : a.handoff_state === "failed"
            ? { kind: "handoff_failed", text }
            : { kind: "handoff_pending", text, opId: a.op_id ?? null };
      // 渡せていない行は松野さんの番のまま（黙って担当へ移さない）
      // 担当の札は、渡した先が書かれていればその名前（まだなら起点の大佐）
      out.push(a.handoff_state === "failed" ? { ...it, mark } : { ...it, turn: "tantou", who: (a.handoff_state === "sent" && res.to) || tantouName, mark });
      continue;
    }
    if (!a.hide_until || Date.parse(a.hide_until) <= nowMs) {
      out.push(it);
      continue;
    }
    if (a.action === "later") {
      hidden += 1;
      continue;
    }
    out.push({ ...it, mark: { kind: "done", text: "済みにした（明日の朝も赤・黄なら戻る）", opId: a.op_id ?? null } });
  }
  // 担当へ移した行は、担当のまとまりの中へ（松野さんの番 → 担当 の順を保つ）
  return { items: [...out.filter((i) => i.turn === "owner"), ...out.filter((i) => i.turn !== "owner")], hidden };
}

/** 大佐へ出す1通の本文（題・値・開く先・押した時刻だけ。取引先名・金額は入れない） */
export function handoffText(a: { title: string | null; value: string | null; href: string | null; created_at: string }, baseUrl: string): string {
  const url = a.href ? `${baseUrl.replace(/\/$/, "")}${a.href}` : `${baseUrl.replace(/\/$/, "")}/kpi`;
  return [`【KPI ボードから担当に渡す】${a.title ?? "（題なし）"}${a.value ? `（${a.value}）` : ""}`, `押した時刻: ${hm(a.created_at)}`, "開く先:", url, "アイテムにして担当へ振ってください。"].join("\n");
}
