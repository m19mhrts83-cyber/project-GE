/**
 * KPI ボードのキー盤（直し v2 の 4段目・アイテム592）— 依頼（Orca のアイテム）を探して開く専用の1枚。決まりをまとめた純関数。
 *
 * 元: Mac の scripts/request_deck_export.py --push が sync_meta `kpi_key_board` に写した値（アイテムだけ・短い題だけ）。
 *
 * 決まり（アルテイシアの点検 12/24 と大佐の決定）:
 * - 1依頼＝1キー。番号でまとめ、同じ依頼を2回出さない。松野さんの番・工兵が動いている・止まっているは、キーの印で示す。
 * - 「止まっている」＝閉じていない依頼のうち、状態が 待ち（waiting）と 松野さんの番（needs_you）でない物で、最後の動きから3日を越えた物。
 * - 状態は縁の色と短い文字（要対応・注意・良好・未定）の両方で出す。
 * - 「止まっている N件」は全ページの数。そこから絞り込める（2ページ目の1件だけが止まっていても拾える）。
 * - キーは開くだけ（書き込みをしない）。盤の中は矢印と Enter。枚の切り替えは Tab で届くボタン。
 */

export const KEY_BOARD_SYNC_KEY = "kpi_key_board";
export const KEY_BOARD_HREF = "/kpi/keys";
export const KEY_BOARD_LABEL = "キー盤";
export const KEY_BOARD_DIGIT = "6";

/** 最後の動きからこの日数を越えたら「止まっている」 */
export const STALL_DAYS = 3;
/** 1ページのキーの数（横8×縦4） */
export const KEY_COLS = 8;
export const KEYS_PER_PAGE = 32;
/** 写しがこの分数より古ければ「古い」と出す（Mac は5分おきに写す） */
export const KEY_BOARD_STALE_MIN = 30;

export type RawKey = { n: number; t: string; s: string; c: string | null; b: string | null; at: number; z: boolean };
export type KeyBoardPayload = { generated_at_ms: number; items: RawKey[] };

const STATUSES = ["needs_you", "working", "waiting", "planned"];

/** sync_meta の値（文字列か object）を読む。形が違えば null（未取得として出す） */
export function parseKeyBoard(raw: unknown): KeyBoardPayload | null {
  let v: unknown = raw;
  if (typeof v === "string") {
    try {
      v = JSON.parse(v);
    } catch {
      return null;
    }
  }
  if (!v || typeof v !== "object") return null;
  const o = v as { generated_at_ms?: unknown; items?: unknown };
  if (typeof o.generated_at_ms !== "number" || !Array.isArray(o.items)) return null;
  const items: RawKey[] = [];
  for (const r of o.items as Record<string, unknown>[]) {
    if (!r || typeof r !== "object") continue;
    const n = Number(r.n);
    if (!Number.isInteger(n) || n <= 0 || !STATUSES.includes(String(r.s))) continue;
    items.push({
      n,
      t: typeof r.t === "string" ? r.t : "",
      s: String(r.s),
      c: typeof r.c === "string" && /^\d{1,4}$/.test(r.c) ? r.c : null,
      b: typeof r.b === "string" ? r.b : null,
      at: Number(r.at) || 0,
      z: r.z === true,
    });
  }
  return { generated_at_ms: o.generated_at_ms, items };
}

/** キーの印（1キーに1つ） */
export type KeyMark = "owner" | "stalled" | "working" | "waiting" | "planned" | "snoozed";
/** 縁の色に添える短い文字 */
export type KeyWord = "要対応" | "注意" | "良好" | "未定";

export const KEY_MARK: Record<KeyMark, { word: KeyWord; tone: "red" | "yellow" | "green" | "gray"; label: string }> = {
  owner: { word: "要対応", tone: "red", label: "松野さんの番" },
  stalled: { word: "注意", tone: "yellow", label: "止まっている" },
  working: { word: "良好", tone: "green", label: "工兵が動いている" },
  waiting: { word: "良好", tone: "green", label: "待ち" },
  planned: { word: "未定", tone: "gray", label: "予定" },
  snoozed: { word: "未定", tone: "gray", label: "先送り中" },
};

export type KeyView = {
  n: number;
  title: string;
  mark: KeyMark;
  word: KeyWord;
  tone: "red" | "yellow" | "green" | "gray";
  /** 印の文字（「止まっている 5日」など） */
  label: string;
  /** 最後の動きからの日数（時刻が無い時は null） */
  days: number | null;
  bot: string | null;
  /** Mac の Orca で開く先。組めない時は null */
  url: string | null;
};

const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

/** 開く先は、ここで決まった形にだけ組む（写しの中の文字をそのままリンクにしない） */
export function orcaUrl(botId: string | null, n: number): string | null {
  return botId && UUID.test(botId) && Number.isInteger(n) && n > 0 ? `orca://bot/${botId}?botItem=${n}` : null;
}

export function keyMark(k: Pick<RawKey, "s" | "at" | "z">, now: number): KeyMark {
  if (k.s === "needs_you") return k.z ? "snoozed" : "owner";
  if (k.s === "waiting") return "waiting";
  // 動きの時刻が無い物は、止まっていると決めつけない
  if (k.at > 0 && now - k.at > STALL_DAYS * 86_400_000) return "stalled";
  return k.s === "working" ? "working" : "planned";
}

const MARK_ORDER: KeyMark[] = ["owner", "stalled", "working", "waiting", "planned", "snoozed"];

/** 画面に出すキー。同じ番号は1つにまとめる。並びは 松野さんの番 → 止まっている（古い順）→ ほか（新しい順） */
export function keyViews(p: KeyBoardPayload, now: number): KeyView[] {
  const seen = new Set<number>();
  const out: (KeyView & { at: number })[] = [];
  for (const k of p.items) {
    if (seen.has(k.n)) continue;
    seen.add(k.n);
    const mark = keyMark(k, now);
    const m = KEY_MARK[mark];
    const days = k.at > 0 ? Math.max(0, Math.floor((now - k.at) / 86_400_000)) : null;
    out.push({ n: k.n, title: k.t || "（題なし）", mark, word: m.word, tone: m.tone, label: mark === "stalled" && days != null ? `${m.label} ${days}日` : m.label, days, bot: k.c, url: orcaUrl(k.b, k.n), at: k.at });
  }
  out.sort((a, b) => MARK_ORDER.indexOf(a.mark) - MARK_ORDER.indexOf(b.mark) || (a.mark === "stalled" ? a.at - b.at : b.at - a.at) || a.n - b.n);
  return out.map(({ at: _at, ...v }) => v);
}

export type KeyFilter = "all" | "owner" | "stalled" | "working";
export const KEY_FILTERS: { id: KeyFilter; label: string }[] = [
  { id: "all", label: "全部" },
  { id: "owner", label: "松野さんの番" },
  { id: "stalled", label: "止まっている" },
  { id: "working", label: "工兵が動いている" },
];

export function filterKeys(views: KeyView[], f: KeyFilter): KeyView[] {
  return f === "all" ? views : views.filter((v) => v.mark === f);
}

/** 全ページの数（どのページにいても同じ数を出す） */
export function keyCounts(views: KeyView[]): Record<KeyFilter, number> {
  const n: Record<KeyFilter, number> = { all: views.length, owner: 0, stalled: 0, working: 0 };
  for (const v of views) if (v.mark === "owner" || v.mark === "stalled" || v.mark === "working") n[v.mark] += 1;
  return n;
}

export function pageCount(len: number, per = KEYS_PER_PAGE): number {
  return Math.max(1, Math.ceil(len / per));
}

export function pageKeys<T>(list: T[], page: number, per = KEYS_PER_PAGE): T[] {
  const p = Math.min(pageCount(list.length, per) - 1, Math.max(0, page));
  return list.slice(p * per, (p + 1) * per);
}

/**
 * 盤の中で矢印を押した先（全体の中の番号）。選んでいない時は先頭。
 * 左右は並びの順に進み、ページの端を越えると前後のページへ移る。上下は同じページの中だけ（端では止まる）。
 */
export function moveKey(cur: number, len: number, dir: "left" | "right" | "up" | "down", cols = KEY_COLS, per = KEYS_PER_PAGE): number {
  if (len <= 0) return -1;
  if (cur < 0 || cur >= len) return 0;
  if (dir === "left") return Math.max(0, cur - 1);
  if (dir === "right") return Math.min(len - 1, cur + 1);
  const start = Math.floor(cur / per) * per;
  const end = Math.min(len, start + per) - 1;
  const next = cur + (dir === "down" ? cols : -cols);
  return next < start || next > end ? cur : next;
}

export type KeyFresh = { text: string; stale: boolean };

/** 写しの取れた時刻と、古いかどうか */
export function keyBoardFresh(generatedAtMs: number, now: number): KeyFresh {
  const text = new Intl.DateTimeFormat("ja-JP", { timeZone: "Asia/Tokyo", month: "numeric", day: "numeric", hour: "2-digit", minute: "2-digit" }).format(generatedAtMs);
  return { text: `${text} 時点`, stale: now - generatedAtMs > KEY_BOARD_STALE_MIN * 60_000 };
}

export type KeyGuideCtx = {
  keys: number;
  /** キーを選んでいる */
  selected: boolean;
  /** 選んだキーが開ける（Mac で、開く先がある） */
  canOpen: boolean;
  pages: number;
  /** 盤の外の押せる物にフォーカスがある時の呼び名 */
  other: string | null;
  filtered: boolean;
};

/** 案内帯に出す物。今使える操作だけ */
export function keyGuide(c: KeyGuideCtx): { keys: string; label: string }[] {
  if (c.other) return [{ keys: "Enter", label: c.other }, ...(c.keys > 0 ? [{ keys: "↓", label: "盤へ戻る" }] : [])];
  const out: { keys: string; label: string }[] = [];
  if (c.keys > 0) out.push({ keys: "← → ↑ ↓", label: c.selected ? "キーを選ぶ" : "キーを選び始める" });
  if (c.selected && c.canOpen) out.push({ keys: "Enter", label: "Orca で依頼を開く" });
  if (c.selected && c.pages > 1) out.push({ keys: "← →", label: "端でページが替わる" });
  out.push({ keys: "Tab", label: "絞り込み・枚を替えるボタンへ" });
  if (c.filtered) out.push({ keys: "Esc", label: "絞り込みをやめる" });
  else if (c.selected) out.push({ keys: "Esc", label: "1枚目（要対応）へ戻る" });
  return out;
}
