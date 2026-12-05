/**
 * 判断のキー操作（2026-12-05）。
 * - 1／2／3 ＝ 採る・見送る・迷う（画面ごとの名前は違っても順番は同じ。判断デスクだけは前からの 1返信 2見送る 3ToDo 4迷う 0回答不要）
 * - 入力欄（input・textarea・select・contenteditable）にフォーカスがある間は効かせない
 * - Ctrl／⌘／Alt を押しながらのときは効かせない（ブラウザのショートカットを奪わない）
 * - Enter／Esc はここでは扱わない（各画面の既存の動きをそのまま使う）
 */
export type KeyTargetLike = { tagName?: string; isContentEditable?: boolean } | null | undefined;
export type KeyEventLike = { key: string; target?: unknown; ctrlKey?: boolean; metaKey?: boolean; altKey?: boolean; isComposing?: boolean; repeat?: boolean };

/** 入力中の要素か */
export function isTypingTarget(t: KeyTargetLike): boolean {
  if (!t) return false;
  const tag = String(t.tagName || "").toUpperCase();
  if (tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT") return true;
  return Boolean(t.isContentEditable);
}

/** 押されたキーに対応する選択肢。効かせないときは null */
export function keyChoice<T extends string>(e: KeyEventLike, map: Partial<Record<string, T>>): T | null {
  if (e.ctrlKey || e.metaKey || e.altKey || e.isComposing || e.repeat) return null;
  if (isTypingTarget(e.target as KeyTargetLike)) return null;
  return map[e.key] ?? null;
}
