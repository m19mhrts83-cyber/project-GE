/**
 * カードの左右スワイプ（スマホ・2026-12-05）。右＝採る（判断デスクでは ToDo）、左＝見送る。
 * 縦のスクロールを奪わないよう、横の動きが縦よりはっきり大きいときだけスワイプとみなす。
 */
export const SWIPE_START_PX = 12; // ここまでは指のぶれとして無視
export const SWIPE_MIN_PX = 96; // これより短いと元に戻る
export const SWIPE_RATIO = 0.3; // 狭い端末では画面幅の3割でも決まる（96px と小さい方）
export const UNDO_MS = 4000; // 「元に戻す」を出しておく時間。この後で保存する

/** 指が動いている途中: 横に追従させるか（縦スクロールなら false） */
export function isHorizontalDrag(dx: number, dy: number): boolean {
  return Math.abs(dx) > SWIPE_START_PX && Math.abs(dx) > Math.abs(dy) * 1.5;
}

/** 指を離したとき: どちらに決まったか。足りなければ null（元の位置へ戻す） */
export function swipeDecision(dx: number, dy: number, width: number): "right" | "left" | null {
  if (!isHorizontalDrag(dx, dy)) return null;
  const need = Math.min(SWIPE_MIN_PX, Math.max(48, width * SWIPE_RATIO));
  if (dx >= need) return "right";
  if (dx <= -need) return "left";
  return null;
}

/** スワイプを始めてはいけない場所（ボタン・リンク・入力欄・下書きの行など） */
export function isSwipeBlocked(t: { closest?: (sel: string) => unknown } | null | undefined): boolean {
  if (!t || typeof t.closest !== "function") return false;
  return Boolean(t.closest("button, a, input, textarea, select, summary, label, [contenteditable='true'], .desk-draft li, .no-swipe"));
}

/** この幅で決まるまでの距離（swipeDecision と同じ） */
export function swipeNeed(width: number): number {
  return Math.min(SWIPE_MIN_PX, Math.max(48, width * SWIPE_RATIO));
}

/** カードの傾き（度）。決まる距離で最大 4 度、それ以上は傾けない */
export const SWIPE_TILT_DEG = 4;
export function swipeTilt(dx: number, width: number): number {
  const r = dx / swipeNeed(width);
  return Math.max(-1, Math.min(1, r)) * SWIPE_TILT_DEG;
}
