/**
 * ホーム（スマホ）の「今日の残り」と「今日の判断の粒」（2026-12-05 試作に合わせる）。
 * 作り数字を出さないため、実データが足りないときは null を返して画面側で出さない。
 * import の無い純粋な部品（tests/homeToday.test.mjs）。
 */

/** 粒の色: 緑=採る（ToDo・回答不要など）・水色=返信・灰=見送る・橙=迷う */
export type TodayBead = "take" | "reply" | "skip" | "hold";

type Row = { action: string; payload?: Record<string, unknown> | null };

const REPLY_ACTIONS = new Set(["sent", "replied"]);

/** 判断ログ1行 → 粒。本人の判断でないもの（自動で閉じた）・メモ・未判断は null */
export function beadOf(r: Row): TodayBead | null {
  const p = r.payload || {};
  if (p.source_detail === "auto_policy") return null;
  if (REPLY_ACTIONS.has(r.action)) return "reply";
  const o = typeof p.outcome === "string" ? p.outcome : null;
  if (o === "take") return "take";
  if (o === "ng") return "skip";
  if (o === "hesitate") return "hold";
  // outcome の無い古い行は action で
  if (["todo", "todoist", "done", "answered", "close"].includes(r.action)) return "take";
  if (["skip", "skipped", "dismiss"].includes(r.action)) return "skip";
  if (r.action === "hesitated") return "hold";
  return null;
}

/** 古い順に並んだ行から粒の列 */
export function todayBeads(rows: Row[]): TodayBead[] {
  const out: TodayBead[] = [];
  for (const r of rows) {
    const b = beadOf(r);
    if (b) out.push(b);
  }
  return out;
}

/** 目安を出すのに要る実測の数（これ未満なら目安は出さない） */
export const MIN_SAMPLES = 5;

/** 表示→判断の時間（payload.decide_ms）の中央値。実測が足りなければ null */
export function medianDecideMs(rows: { payload?: Record<string, unknown> | null }[]): number | null {
  const xs: number[] = [];
  for (const r of rows) {
    const v = r.payload ? r.payload.decide_ms : undefined;
    if (typeof v === "number" && Number.isFinite(v) && v > 0) xs.push(v);
  }
  if (xs.length < MIN_SAMPLES) return null;
  xs.sort((a, b) => a - b);
  const m = Math.floor(xs.length / 2);
  return xs.length % 2 ? xs[m] : Math.round((xs[m - 1] + xs[m]) / 2);
}

/** 残り件数 × 中央値 → 分（1分未満は1分）。出せなければ null */
export function etaMinutes(count: number | null | undefined, medianMs: number | null | undefined): number | null {
  if (typeof count !== "number" || count <= 0 || typeof medianMs !== "number" || medianMs <= 0) return null;
  return Math.max(1, Math.round((count * medianMs) / 60000));
}

/** JST の今日 0 時（ISO） */
export function jstDayStartIso(now: Date = new Date()): string {
  const jst = new Date(now.getTime() + 9 * 3600_000);
  return new Date(Date.UTC(jst.getUTCFullYear(), jst.getUTCMonth(), jst.getUTCDate()) - 9 * 3600_000).toISOString();
}
