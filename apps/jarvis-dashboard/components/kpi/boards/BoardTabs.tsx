/**
 * KPI ボードの枚のタブ（どの枚でも同じ並び）。数字＝松野さんの番の数（キー盤・大家業とお金・質問の枚では数えないので出さない）。
 * キー盤（依頼を探して開く枚）は別の画面（/kpi/keys）。枚の切り替えは、ここの Tab で届くボタンで行う。
 */
import { BOARDS, noTurnBoard, type BoardId } from "@/lib/kpiBoards";
import { KEY_BOARD_DIGIT, KEY_BOARD_HREF, KEY_BOARD_LABEL } from "@/lib/kpiKeyBoard";

export const boardHref = (id: BoardId) => (id === "todo" ? "/kpi" : `/kpi?b=${id}`);

/** 数字のキーと ←→ で動ける枚の並び（キー盤を含む） */
const keyOrder = (key: string) => key === "0" ? 10 : Number(key);
export const BOARD_STOPS = [...BOARDS.map((b) => ({ key: b.key, href: boardHref(b.id) })), { key: KEY_BOARD_DIGIT, href: KEY_BOARD_HREF }].sort((a, b) => keyOrder(a.key) - keyOrder(b.key));

/** キー盤より前の枚（1〜5）と、後ろの枚（7＝大家業とお金・8＝質問）。タブはキーの数字の順に並べる */
const BEFORE_KEYS = BOARDS.filter((b) => keyOrder(b.key) < Number(KEY_BOARD_DIGIT));
const AFTER_KEYS = BOARDS.filter((b) => keyOrder(b.key) > Number(KEY_BOARD_DIGIT));

export default function BoardTabs({ current, counts }: { current: BoardId | "keys"; counts?: Record<BoardId, number> }) {
  const tab = (b: (typeof BOARDS)[number]) => (
    <a key={b.id} className={`kb-tab${b.id === current ? " is-on" : ""}`} href={boardHref(b.id)} aria-current={b.id === current ? "page" : undefined} data-kb-label={`「${b.label}」の枚を開く`}>
      <kbd>{b.key}</kbd>
      <span>{b.label}</span>
      {counts && !noTurnBoard(b.id) ? (
        <strong className={counts[b.id] ? "has" : ""} title="松野さんの番の数">
          {counts[b.id]}
        </strong>
      ) : null}
    </a>
  );
  return (
    <nav className="kb-tabs" aria-label="ボードを選ぶ">
      {BEFORE_KEYS.map(tab)}
      <a className={`kb-tab${current === "keys" ? " is-on" : ""}`} href={KEY_BOARD_HREF} aria-current={current === "keys" ? "page" : undefined} data-kb-label={`「${KEY_BOARD_LABEL}」の枚を開く`}>
        <kbd>{KEY_BOARD_DIGIT}</kbd>
        <span>{KEY_BOARD_LABEL}</span>
      </a>
      {AFTER_KEYS.map(tab)}
      <a className="kb-tab kb-tab-all" href="/kpi/all" data-kb-label="全部の数字（長い画面）を開く">
        全部の数字
      </a>
    </nav>
  );
}
