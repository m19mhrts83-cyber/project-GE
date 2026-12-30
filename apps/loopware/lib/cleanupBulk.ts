/**
 * Todoist 片付けのまとめ判断（Nody /313/bulk）の型と、確定内容 → 判断ログの行。
 * 材料は scripts/jarvis_todoist_cleanup_bulk.py の snapshot（sync_meta.todoist_cleanup_snapshot）。
 * 反映（Todoist を実際に変える）も同じスクリプトの reflect。ここは記録だけ。
 */
import type { DecisionInput } from "./decisionContract.ts";

export type Suggest = "close" | "drop" | "keep";

export type CleanupCard = {
  id: string;
  title: string;
  sender: string;
  subject: string;
  mail_date: string;
  summary: string;
  gmail_url: string;
  due: string | null;
  added_at: string;
  age_days: number | null;
  suggest: Suggest;
  why: string;
  priority?: string | number | null;
  /**
   * どこから来たカードか。
   * 318 … Todoist消化係の判断依頼（②）。scripts/jarvis_todoist_318_handoff.py が作る
   * 313 … 週の整理（金曜）の「済み？／やめてもいいのでは」。scripts/jarvis_todoist_313_weekly.py が作る。
   *       選べるのは 済み／やめる／残す だけ。やめるも完了扱い（削除しない）
   * recheck … やる事の期日を2回過ぎても手付かず。「残すを続けるか決め直す」として判断の列へ戻す（scripts/jarvis_todoist_cleanup_bulk.py）
   */
  origin?: "318" | "313" | "recheck";
  /** 313: 済みの根拠（PR・Issue 等）へのリンク */
  evidence_url?: string | null;
  deadline?: string | null;
  /** 前回の本人判断（例: 前回: 残す（2026-11-20）） */
  prev?: string;
  /** 次の一手の案（あれば初期値に使う。無ければ defaultNextStep） */
  next_step?: string;
};

/** やる事タブの1行（ラベル「やる事」の未完了タスク） */
export type ActionItem = {
  id: string;
  title: string;
  next_step: string;
  who: "self" | "ai";
  due: string | null;
  gmail_url?: string;
};

export type CleanupSnapshot = {
  v: number;
  generated_at: string;
  labels: string[];
  total: number;
  cards: CleanupCard[];
  /** 318 から足した件数 */
  from_318?: number;
  /** 313 週の整理から足した件数 */
  from_313?: number;
  /** AI・ボット担当で止まっている件数（判断の列には出さず、件数だけ見せる） */
  ai_stuck?: number;
  /** やる事タブの材料 */
  actions?: ActionItem[];
};

/** 松野さんの選択。未選択のカードは何も記録しない（おすすめは初期表示だけ） */
export type KeepAction = { next: string; who: "self" | "ai"; when: "today" | "week" | "date"; due: string };
export type Choice = { act: "close" | "drop" | "reschedule" | "keep" | "keep_to_action"; due?: string; todo?: KeepAction };
export type Choices = Record<string, Choice>;

/** 画面の呼び方（全部同じ）。やめる＝完了扱いで削除はしない */
export const ACT_LABEL: Record<Choice["act"], string> = {
  close: "完了",
  drop: "やめる",
  reschedule: "日を変える",
  keep: "残す",
  keep_to_action: "残す→やる事へ",
};

/** 判断の画面で出す3つのボタン（ジャンルをまたいで同じ） */
export const ACTS_UI: Choice["act"][] = ["close", "drop", "keep_to_action"];
/** 313 のカードで記録してよい選択（/all の「あとで＝残す」も通す） */
export const ACTS_313: Choice["act"][] = ["close", "drop", "keep", "keep_to_action"];

export function actLabel(_c: Pick<CleanupCard, "origin">, act: Choice["act"]): string {
  return ACT_LABEL[act];
}

/** 一覧の並び（318 → 313 → スター起票）ごとの見出し */
export function groupOf(c: Pick<CleanupCard, "origin">): "recheck" | "318" | "313" | "star" {
  return c.origin === "recheck" || c.origin === "318" || c.origin === "313" ? c.origin : "star";
}

export const GROUP_TITLE: Record<"recheck" | "318" | "313" | "star", string> = {
  recheck: "残すを続けるか決め直す（やる事の期日を2回過ぎて手付かず）",
  "318": "318 判断依頼（やり切る前に聞きたいこと）",
  "313": "313 週の整理（済み？／やめてもいいのでは）",
  star: "スター付きメール由来",
};

/** 契約の action: keep は defer（今回は見送り・候補に残す）で記録する */
const ACTION_OF: Record<Choice["act"], string> = { close: "close", drop: "drop", reschedule: "reschedule", keep: "defer", keep_to_action: "keep_to_action" };

export function isDate(s: unknown): s is string {
  return typeof s === "string" && /^\d{4}-\d{2}-\d{2}$/.test(s) && !Number.isNaN(Date.parse(s));
}

export function addDaysIso(iso: string, n: number): string {
  const d = new Date(Date.UTC(+iso.slice(0, 4), +iso.slice(5, 7) - 1, +iso.slice(8, 10) + n));
  return d.toISOString().slice(0, 10);
}

export function buildCleanupDecisions(
  cards: CleanupCard[],
  choices: Choices,
  nonce: string,
  decidedAt: string,
): DecisionInput[] {
  const out: DecisionInput[] = [];
  for (const c of cards) {
    const ch = choices[c.id];
    if (!ch) continue;
    if (ch.act === "reschedule" && !isDate(ch.due)) continue;
    if (c.origin === "313" && !ACTS_313.includes(ch.act)) continue; // 313 のカードは 済み・やめる・残す だけ
    if (ch.act === "keep_to_action" && !validKeepAction(ch.todo)) continue; // 次の一手と期日が無ければ記録しない
    out.push({
      surface: "todoist_313",
      action: ACTION_OF[ch.act],
      source: "loopware",
      targetType: "todoist_task",
      targetId: c.id,
      employee: "313",
      subject: c.title,
      aiProposal: c.suggest,
      finalText: ch.act,
      idemKey: `loopware:cleanup:${c.id}:${ch.act}:${nonce}`,
      timing: { decided_at: decidedAt },
      payload: {
        bulk: true,
        due: ch.act === "reschedule" ? ch.due : ch.act === "keep_to_action" ? ch.todo!.due : undefined,
        // keep_to_action: Todoist にラベル「やる事」（誰=AI なら「AIへ」も）・期日・本文先頭の「次の一手: …」を付ける
        next_step: ch.act === "keep_to_action" ? ch.todo!.next.trim() : undefined,
        who: ch.act === "keep_to_action" ? ch.todo!.who : undefined,
        when: ch.act === "keep_to_action" ? ch.todo!.when : undefined,
        window_days: ch.act === "keep_to_action" ? windowDays(ch.todo!.due, decidedAt.slice(0, 10)) : undefined,
        // やめるも完了扱い。Todoist のタスクは削除しない
        close_only: ch.act === "drop" ? true : undefined,
        why: c.why,
        sender: c.sender,
        age_days: c.age_days,
        label: c.origin === "recheck" ? "やる事の決め直し" : c.origin === "318" ? "318判断依頼" : c.origin === "313" ? "313週の整理" : "スター起票",
        origin: c.origin,
        followed_suggest: ch.act === c.suggest,
      },
    });
  }
  return out;
}

// ---- 残す→やる事へ ----

export function validKeepAction(t: KeepAction | undefined): t is KeepAction {
  return !!t && typeof t.next === "string" && t.next.trim().length > 0 && (t.who === "self" || t.who === "ai") && isDate(t.due);
}

/** 今週の最終日（日曜）。日曜なら今日 */
export function endOfWeek(today: string): string {
  const dow = new Date(today + "T00:00:00Z").getUTCDay(); // 0=日
  return addDaysIso(today, dow === 0 ? 0 : 7 - dow);
}

/** 「いつ」→ 期日。date のときは指定日（日付でなければ今週） */
export function dueOfWhen(when: KeepAction["when"], today: string, date?: string): string {
  if (when === "today") return today;
  if (when === "date" && isDate(date)) return date;
  return endOfWeek(today);
}

/** 期日までの「1回分の長さ」（日）。今日=1、今週・日付=今日から期日まで（1〜7日）。手付かず判定の「2回過ぎた」はこの2回分 */
export function windowDays(due: string, today: string): number {
  const n = Math.round((Date.parse(due) - Date.parse(today)) / 86400000);
  return Math.min(7, Math.max(1, n));
}

/** 次の一手の案（AI を呼ばない決まりごと。直さずに確定できる初期値） */
export function defaultNextStep(c: Pick<CleanupCard, "title" | "summary" | "why" | "next_step">): string {
  if (c.next_step && c.next_step.trim()) return c.next_step.trim();
  const text = `${c.title} ${c.summary || ""}`;
  if (/(入金|着金|送金|振込|支払|納付|引落|請求)/.test(text)) return "金額と期日を確認して、必要なら手続きする";
  if (/(返信|回答|連絡|依頼|再提出|提出)/.test(text)) return "相手に返す内容を決めて、返信する";
  if (/(設定|登録)/.test(text)) return "設定画面を開いて、登録を済ませる";
  return `「${c.title.replace(/^次の一手:\s*/, "").slice(0, 30)}」の最初の一歩を決めて、やる`;
}

export function initialKeepAction(c: Pick<CleanupCard, "title" | "summary" | "why" | "next_step">, today: string): KeepAction {
  return { next: defaultNextStep(c), who: "self", when: "week", due: dueOfWhen("week", today) };
}

// ---- やる事タブ ----

export type Bucket = "today" | "week" | "later";
export const BUCKET_TITLE: Record<Bucket, string> = { today: "今日", week: "今週", later: "それ以降" };

/** 期日が今日以前（超過も）→今日、今週の日曜まで→今週、それ以外（期日なしも）→それ以降 */
export function bucketOf(due: string | null | undefined, today: string): Bucket {
  if (!isDate(due)) return "later";
  if (due <= today) return "today";
  return due <= endOfWeek(today) ? "week" : "later";
}

export function groupActions(items: ActionItem[], today: string): Record<Bucket, ActionItem[]> {
  const out: Record<Bucket, ActionItem[]> = { today: [], week: [], later: [] };
  for (const it of items) out[bucketOf(it.due, today)].push(it);
  for (const k of Object.keys(out) as Bucket[]) out[k].sort((a, b) => (a.due || "9999").localeCompare(b.due || "9999"));
  return out;
}

/** やる事タブの 済んだ／日を変える を判断ログの行にする（済んだ＝完了。削除しない） */
export function buildActionDecisions(
  item: Pick<ActionItem, "id" | "title" | "next_step">,
  act: "close" | "reschedule",
  due: string | undefined,
  nonce: string,
  decidedAt: string,
): DecisionInput[] {
  if (act === "reschedule" && !isDate(due)) return [];
  return [
    {
      surface: "todoist_313",
      action: act,
      source: "loopware",
      targetType: "todoist_task",
      targetId: item.id,
      employee: "313",
      subject: item.title,
      finalText: act,
      idemKey: `loopware:action:${item.id}:${act}:${nonce}`,
      timing: { decided_at: decidedAt },
      payload: {
        bulk: true,
        origin: "action",
        label: "やる事",
        due: act === "reschedule" ? due : undefined,
        window_days: act === "reschedule" && due ? windowDays(due, decidedAt.slice(0, 10)) : undefined,
        next_step: item.next_step,
      },
    },
  ];
}

// ---- 反映待ちの判断を画面に重ねる（反映は30分ごと。その間も出てこない／見える） ----

export type DecisionRow = { id: string | number; action: string; target_id: string; subject?: string | null; payload?: Record<string, unknown> | null; decided_at?: string };

/** 対象ごとの最後の判断のうち、まだ Todoist に反映していないもの */
export function pendingLast(rows: DecisionRow[], doneIds: Set<string>): Map<string, DecisionRow> {
  const last = new Map<string, DecisionRow>();
  for (const r of rows) {
    if (!(r.payload as { bulk?: boolean } | null)?.bulk) continue;
    if (!["close", "drop", "reschedule", "keep_to_action"].includes(r.action)) continue;
    last.set(String(r.target_id), r); // 古い順に来る前提。後の行が勝つ
  }
  for (const [k, r] of [...last]) if (doneIds.has(String(r.id))) last.delete(k);
  return last;
}

/** 反映待ちの判断を材料に重ねる。札の件数と開いた先の件数は、必ずこれを通した後の cards を数える */
export function applyPending(snap: CleanupSnapshot, rows: DecisionRow[], doneIds: Set<string>): CleanupSnapshot {
  const pend = pendingLast(rows, doneIds);
  return {
    ...snap,
    cards: (snap.cards || []).filter((c) => !pend.has(String(c.id))),
    actions: mergeActions(snap.actions || [], rows, doneIds),
  };
}

const BREAKDOWN_LABEL: [ReturnType<typeof groupOf>, string][] = [
  ["recheck", "やる事の決め直し"],
  ["318", "318の判断依頼"],
  ["313", "313 週の整理"],
  ["star", "スター付きメール由来"],
];

/**
 * 内訳は、画面に出すカードを出どころ別に数える（足すと必ず全体の件数になる）。
 * snapshot の total / from_318 / from_313 は使わない（AI側を外す前の数なので、引き算すると合わない）
 */
export function cleanupBreakdown(cards: Pick<CleanupCard, "origin">[]): { label: string; n: number }[] {
  return BREAKDOWN_LABEL.map(([g, label]) => ({ label, n: cards.filter((c) => groupOf(c) === g).length })).filter((x) => x.n > 0);
}

export function mergeActions(base: ActionItem[], rows: DecisionRow[], doneIds: Set<string>): ActionItem[] {
  const pend = pendingLast(rows, doneIds);
  const byId = new Map(base.map((a) => [a.id, a]));
  for (const [tid, r] of pend) {
    const p = (r.payload || {}) as { due?: string; next_step?: string; who?: string };
    if (r.action === "close" || r.action === "drop") byId.delete(tid);
    else if (r.action === "reschedule") {
      const cur = byId.get(tid);
      if (cur && isDate(p.due)) byId.set(tid, { ...cur, due: p.due });
    } else if (r.action === "keep_to_action") {
      byId.set(tid, {
        id: tid,
        title: String(r.subject || byId.get(tid)?.title || ""),
        next_step: String(p.next_step || ""),
        who: p.who === "ai" ? "ai" : "self",
        due: isDate(p.due) ? p.due : null,
      });
    }
  }
  return [...byId.values()];
}
