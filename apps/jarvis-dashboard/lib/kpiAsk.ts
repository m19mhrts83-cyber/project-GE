/**
 * KPI ボード 8枚目「質問」（アイテム642・2026-12-26 松野さん「窓は Jarvis の1枚」）— 札と行の作り方（純関数）。
 * 元は質問の予約・照会台帳（ask_ledger）。写しは作らず正本を直接読む。見るだけの窓で、聞いてよいかの判定はここではしない。
 * 出す物: 誰が・何を・いつまでに・次にいつ聞くか・更新時刻。読めない時は 0件と言わず「元なし」。
 * 使い方の正本: docs/AIエージェントチーム/80_質問の予約照会台帳_20261226.md
 */
import type { KpiSignal } from "./kpi.ts";
import { NO_SOURCE, type Ban, type Due } from "./kpiBoards.ts";

export type AskStatus = "claimed" | "sending" | "asked" | "waiting" | "on_hold";
export const ASK_OPEN: AskStatus[] = ["claimed", "sending", "asked", "waiting", "on_hold"];

export type AskRow = {
  id: number;
  theme: string;
  target: string;
  qtype: string;
  status: AskStatus;
  holder: string;
  question_summary: string | null;
  asked_at: string | null;
  answer_due_at: string | null;
  last_followup_at: string | null;
  next_followup_at: string | null;
  hold_until: string | null;
  /** 送信中・結果不明の送信が残っている（ask_ledger_sends）。残る間は、保留の期限が過ぎても台帳は鍵を空けない */
  send_open: boolean;
  is_test: boolean;
  updated_at: string;
};

/** labels＝一覧の表の「kind:code」→ 呼び名。lastMoved＝台帳が最後に動いた時刻（終わった質問も含む） */
export type AskInput = { rows: AskRow[]; labels: Record<string, string>; lastMoved: string | null };

export type AskItem = { id: number; title: string; detail: string; who: string; sig: KpiSignal; next: string; due: Due | null };

const HOLDER: Record<string, string> = { taisa: "大佐", banto: "番頭", hawk: "ホーク", jugemu: "ジュゲム", miss_lemon: "ミス・レモン", specialist_001: "ジョナサン", specialist_002: "ジョセフ", specialist_003: "ディオ", specialist_004: "ワムウ", specialist_005: "ブチャラティ", specialist_006: "スピードワゴン" };
export const askHolder = (h: string) => HOLDER[h] ?? h.replace(/^captain_(\d{3})$/, "$1 隊長");

const ms = (iso: string | null) => (iso ? Date.parse(iso) : NaN);
const FMT = new Intl.DateTimeFormat("ja-JP", { timeZone: "Asia/Tokyo", month: "numeric", day: "numeric", hour: "2-digit", minute: "2-digit" });
export const askTime = (iso: string | null) => (Number.isFinite(ms(iso)) ? FMT.format(ms(iso)) : "—");

const overdue = (r: AskRow, now: number) => r.status !== "on_hold" && ms(r.answer_due_at) < now;

/** 保留の期限が過ぎた */
const holdOver = (r: AskRow, now: number) => r.status === "on_hold" && ms(r.hold_until) <= now;
/** 大佐が確かめる物: 届いたか不明（保留の期限が過ぎた物も）・2回聞いて答えなし */
const needsCheck = (r: AskRow, now: number) => r.status === "sending" || r.status === "waiting" || (holdOver(r, now) && r.send_open);

/** 次にいつ聞くか */
function nextText(r: AskRow, now: number): string {
  if (r.status === "claimed") return "まだ聞いていない";
  if (r.status === "sending") return "届いたか確かめる";
  if (r.status === "waiting") return "もう聞かない（大佐が確認）";
  if (holdOver(r, now)) return r.send_open ? "保留は終わり・届いたか確かめる" : "保留は終わり・また聞ける";
  if (r.status === "on_hold") return `保留 ${askTime(r.hold_until)} まで`;
  return ms(r.next_followup_at) < now ? `${askTime(r.next_followup_at)} を過ぎた` : `次に聞く ${askTime(r.next_followup_at)}`;
}

function sigOf(r: AskRow, now: number): KpiSignal {
  if (overdue(r, now)) return "red";
  if (needsCheck(r, now)) return "yellow";
  if (r.status === "asked") return ms(r.next_followup_at) < now ? "yellow" : "green";
  return "none";
}

const ORDER: Record<KpiSignal, number> = { red: 0, yellow: 1, green: 2, none: 3 };

/** 行。期限を過ぎた物 → 確かめる物 → 待っている物 の順。同じ色は回答期限の近い順 */
export function askItems(input: AskInput, now: number, isTest: boolean): AskItem[] {
  const name = (kind: string, code: string) => input.labels[`${kind}:${code}`] ?? code;
  return input.rows
    .filter((r) => r.is_test === isTest)
    .map((r) => ({ r, sig: sigOf(r, now) }))
    .sort((a, b) => ORDER[a.sig] - ORDER[b.sig] || (ms(a.r.answer_due_at) || Infinity) - (ms(b.r.answer_due_at) || Infinity) || a.r.id - b.r.id)
    .map(({ r, sig }) => {
      const key = `${name("theme", r.theme)}・${name("target", r.target)}・${name("qtype", r.qtype)}`;
      const asked = r.asked_at ? `・聞いた ${askTime(r.asked_at)}` : "";
      const follow = r.last_followup_at ? `・もう一度聞いた ${askTime(r.last_followup_at)}` : "";
      return {
        id: r.id,
        title: r.question_summary || key,
        detail: `質問${r.id}・${key}${asked}${follow}`,
        who: askHolder(r.holder),
        sig,
        next: nextText(r, now),
        due: r.answer_due_at ? { text: `回答 ${askTime(r.answer_due_at)}`, over: overdue(r, now) } : null,
      };
    });
}

/** 大きな数字3つ（試しの行は数えない） */
export function askBans(input: AskInput | null, now: number): Ban[] {
  const ban = (label: string, n: number | null, sig: KpiSignal, note: string): Ban => ({
    label, value: n == null ? NO_SOURCE : String(n), unit: n == null ? "" : "件", sig: n == null ? "none" : sig, note: n == null ? "台帳を読めませんでした" : note, spark: [], goal: null, href: null,
  });
  const live = input?.rows.filter((r) => !r.is_test) ?? null;
  const count = (f: (r: AskRow) => boolean) => live?.filter(f).length ?? null;
  const late = count((r) => overdue(r, now));
  const check = count((r) => !overdue(r, now) && needsCheck(r, now));
  return [
    ban("答えを待っている質問", count((r) => r.status === "asked" || r.status === "waiting"), "green", "聞いた後、まだ答えが無い物"),
    ban("回答の期限を過ぎた", late, late ? "red" : "green", "保留は数えない"),
    ban("大佐が確かめる物", check, check ? "yellow" : "green", "届いたか不明・2回聞いて答えなし"),
  ];
}

export function askConclusion(input: AskInput | null, now: number): string {
  if (!input) return "質問の台帳を読めませんでした（0件ではありません）。";
  const live = askItems(input, now, false);
  const trial = input.rows.some((r) => r.is_test) ? "いまは試しの行があります。" : "";
  if (!live.length) return `いま聞いている質問はありません。${trial}`;
  const late = live.filter((i) => i.sig === "red").length;
  return `いま動いている質問は ${live.length}件。${late ? `うち ${late}件が回答の期限を過ぎています。` : "期限を過ぎた物はありません。"}${trial}`;
}
