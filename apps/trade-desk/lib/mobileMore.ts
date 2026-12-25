/** スマホで長い一覧を分けて出すときの切り分け（PC は全件のまま。隠すのは CSS 側）。 */
export const MOBILE_FIRST = 20;

/**
 * 並びは変えずに、隠す行を true で返す。
 * 先頭 shown 件と、急ぎ（keep）の行は何番目でも出す。
 */
export function mobileHidden(keep: boolean[], shown: number): boolean[] {
  return keep.map((k, i) => i >= shown && !k);
}
