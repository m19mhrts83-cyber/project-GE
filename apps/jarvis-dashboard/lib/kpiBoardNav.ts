/**
 * KPI ボードのキー操作と案内帯（直し v2 の 1段目・アイテム592）— 決まりをまとめた純関数。
 *
 * 決まり（アルテイシアの点検 12/24）:
 * - 使うキーは 矢印・Enter・Esc・Tab（と、前からある J／K・数字）。D・L・H・Z・Q・V は足さない。
 * - キーはボードにフォーカスがある時だけ効く。入力欄・日本語の変換中・⌘／Ctrl／Alt と一緒の時は効かない。
 * - 案内帯には、今使える操作だけを出す。
 */

export type KeyWhere = {
  /** 押した時にフォーカスがある所の tag（大文字） */
  tag: string;
  editable: boolean;
  /** フォーカスがボード（.kb）の中 */
  inBoard: boolean;
  /** どこにもフォーカスが無い（body） */
  onBody: boolean;
  composing: boolean;
  /** 変換中のキーは keyCode 229 で来る事がある */
  keyCode: number;
  mods: boolean;
};

/** このキーをボードが受けてよいか */
export function keyAllowed(w: KeyWhere): boolean {
  if (w.mods || w.composing || w.keyCode === 229) return false;
  if (w.editable || /^(INPUT|TEXTAREA|SELECT)$/.test(w.tag)) return false;
  return w.inBoard || w.onBody;
}

export type NavKey = "up" | "down" | "left" | "right" | "esc" | null;

/** キーの名前 → 動き。J／K は前からある上下 */
export function navKey(key: string): NavKey {
  const k = key.length === 1 ? key.toLowerCase() : key;
  if (k === "ArrowDown" || k === "j") return "down";
  if (k === "ArrowUp" || k === "k") return "up";
  if (k === "ArrowLeft") return "left";
  if (k === "ArrowRight") return "right";
  if (k === "Escape") return "esc";
  return null;
}

/** 行を上下に動かした先。選んでいない時は 下＝先頭・上＝末尾。端では止まる */
export function moveIndex(cur: number, len: number, dir: 1 | -1): number {
  if (len <= 0) return -1;
  if (cur < 0) return dir === 1 ? 0 : len - 1;
  return Math.min(len - 1, Math.max(0, cur + dir));
}

/** 枚を左右に動かした先（端では止まる。回り込まない） */
export function moveBoard(cur: number, len: number, dir: 1 | -1): number {
  return Math.min(len - 1, Math.max(0, cur + dir));
}

export type GuideCtx = {
  rows: number;
  /** 行を選んでいる */
  rowSelected: boolean;
  /** 選んだ行の開く先の呼び名（無ければ null） */
  rowAction: string | null;
  /** 選んだ行のボタンの名前（押せる物だけ） */
  rowButtons: string[];
  /** ボタンにフォーカスがある時、その名前 */
  onButton: string | null;
  boardIndex: number;
  boards: number;
  /** 引き出しなど、閉じる物が開いている */
  overlay: string | null;
  /** 行でもそのボタンでもない、押せる物にフォーカスがある時の呼び名（「全部の数字を開く」など） */
  other?: string | null;
};

export type GuideItem = { keys: string; label: string };

/** 案内帯に出す物。今使える操作だけ */
export function guideItems(c: GuideCtx): GuideItem[] {
  if (c.overlay) return [{ keys: "Esc", label: `${c.overlay}を閉じる` }, { keys: "Tab", label: "中を進む" }];
  if (c.onButton) {
    return [
      { keys: "Enter", label: `「${c.onButton}」を押す` },
      ...(c.rowButtons.length > 1 ? [{ keys: "← →", label: "ボタンを選ぶ" }] : []),
      { keys: "Esc", label: "行へ戻る" },
    ];
  }
  const out: GuideItem[] = [];
  if (c.other) {
    // 行の外の押せる物の上では、Enter はその物に効く（行の操作は出さない）
    out.push({ keys: "Enter", label: c.other });
    if (c.rows > 0) out.push({ keys: "↑ ↓", label: "行へ戻る" });
    return out;
  }
  if (c.rows > 0) out.push({ keys: "↑ ↓", label: c.rowSelected ? "行を選ぶ" : "行を選び始める" });
  if (c.rowSelected && c.rowAction) out.push({ keys: "Enter", label: c.rowAction });
  if (c.rowSelected && c.rowButtons.length) out.push({ keys: "Tab", label: c.rowButtons.join("・") });
  const side = [c.boardIndex > 0 ? "←" : "", c.boardIndex < c.boards - 1 ? "→" : ""].filter(Boolean).join(" ");
  if (side) out.push({ keys: side, label: "枚を替える" });
  if (c.boardIndex > 0 && c.rowSelected) out.push({ keys: "Esc", label: "1枚目へ戻る" });
  return out;
}
