/**
 * 判断の色の意味（全画面で同じ）。2026-12-05。
 * 画面ごとに選択肢の名前（act / verdict / choice）が違っても、色はここで決めた5種類だけを使う。
 * CSS 側は `.d-take` などのクラスと `--decide-*` トークン（app/globals.css）。
 */
export type DecideTone = "take" | "skip" | "hold" | "wrong" | "once";

const TONE: Record<string, DecideTone> = {
  // 採る（前に進める）
  take: "take",
  todo: "take",
  done: "take",
  answered: "take",
  close: "take",
  good: "take",
  accept: "take",
  ok: "take",
  use: "take",
  edit_use: "take",
  // 見送る（中立）
  skip: "skip",
  no_reply: "skip",
  // 迷う・保留・残す
  hold: "hold",
  hesitate: "hold",
  hesitated: "hold",
  later: "hold",
  keep: "hold",
  reschedule: "hold",
  // 違う・やめる・削除
  wrong: "wrong",
  reject: "wrong",
  drop: "wrong",
  delete: "wrong",
  // 今回だけ
  once: "once",
};

/** 選択肢の名前から色の種類を返す。分からないものは null（色を付けない） */
export function decideTone(act: string | null | undefined): DecideTone | null {
  if (!act) return null;
  if (act.startsWith("pick:")) return "take";
  return TONE[act] ?? null;
}

/** ボタンに付けるクラス名（例: "d-take"）。分からないものは空文字 */
export function decideClass(act: string | null | undefined): string {
  const t = decideTone(act);
  return t ? `d-${t}` : "";
}
