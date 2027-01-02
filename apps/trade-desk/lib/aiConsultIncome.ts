/**
 * AIコンサルの収入（Zaim「21 事業収入(AIコンサル)」。2027-01-02 の付け直しの前は「19.5 事業収入(AIコンサル)」）。
 * 不動産にも 21 の支出にも入れず、家計の収入の独立した1行として扱う（2027-01-01 松野さんの判断）。
 * Zaim の番号は付け直しで変わるので、名前だけで見分ける（今の 19.5 は保険金、21F は支出）。
 * 支出の 21F（AIリスキリング・AIコンサル）は δ のままで、ここには入らない。
 */

/** 画面に出す行の名前。変える時はここだけ直す（今は仮の名前。ライフプランの行の名前が決まったら合わせる） */
export const AI_CONSULT_INCOME_LABEL = "AIコンサル（事業収入）";

/** `scripts/jarvis_kurashift_abg.py` の is_ai_consult_income とそろえる。19.4 事業収入(不動産) は入らない */
export function isAiConsultIncome(category: string | null | undefined): boolean {
  return /事業収入.*AIコンサル/.test(category || "");
}
