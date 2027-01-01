/**
 * AIコンサルの収入（Zaim「19.5 事業収入(AIコンサル)」）。
 * 19系でも不動産ではなく、家計の収入の独立した1行として扱う（2027-01-01 松野さんの判断）。
 * 支出の 21F（AIリスキリング・AIコンサル）は δ のままで、ここには入らない。
 */

/** 画面に出す行の名前。変える時はここだけ直す（今は仮の名前。ライフプランの行の名前が決まったら合わせる） */
export const AI_CONSULT_INCOME_LABEL = "AIコンサル（事業収入）";

/** `scripts/jarvis_kurashift_abg.py` の is_ai_consult_income とそろえる。19.4 事業収入(不動産) は入らない */
export function isAiConsultIncome(category: string | null | undefined): boolean {
  const c = (category || "").trim().replace(/^[αβγδε][.．]?\s*/, "");
  return /^19\.5(?!\d)/.test(c) || /事業収入.*AIコンサル/.test(c);
}
