/**
 * KPI ボードの枠（アイテム592）: 見出し・枚のタブ（数字＝松野さんの番の数）・結論の1行・大きな数字3つ・中身・画面下の案内帯（今使えるキー）。
 */
import type { ReactNode } from "react";
import { BAN_MAX, BOARDS, type Ban, type BoardDef, type BoardId } from "@/lib/kpiBoards";
import { BigNumber } from "./BoardParts";
import BoardKeys from "./BoardKeys";
import BoardToast from "./BoardToast";

export const boardHref = (id: BoardId) => (id === "todo" ? "/kpi" : `/kpi?b=${id}`);

export default function BoardFrame({
  board,
  counts,
  conclusion,
  bans,
  updated,
  hero,
  children,
}: {
  board: BoardDef;
  counts: Record<BoardId, number>;
  conclusion: string;
  bans: Ban[];
  updated: string;
  /** 結論の1行の代わりに頭へ置く物（1枚目の「次の一手」の大きい札） */
  hero?: ReactNode;
  children: ReactNode;
}) {
  return (
    <div className="kpi-page kb">
      <header className="kb-head">
        <h1>KPI</h1>
        <nav className="kb-tabs" aria-label="ボードを選ぶ">
          {BOARDS.map((b) => (
            <a key={b.id} className={`kb-tab${b.id === board.id ? " is-on" : ""}`} href={boardHref(b.id)} aria-current={b.id === board.id ? "page" : undefined} data-kb-label={`「${b.label}」の枚を開く`}>
              <kbd>{b.key}</kbd>
              <span>{b.label}</span>
              <strong className={counts[b.id] ? "has" : ""} title="松野さんの番の数">
                {counts[b.id]}
              </strong>
            </a>
          ))}
          <a className="kb-tab kb-tab-all" href="/kpi/all" data-kb-label="全部の数字（長い画面）を開く">
            全部の数字
          </a>
        </nav>
        <span className="kb-updated">{updated}</span>
      </header>
      {hero ?? (
        <p className="kb-conclusion">
          <span className="kb-ask">{board.ask}</span>
          {conclusion}
        </p>
      )}
      <section className={`kb-bans${bans.every((b) => b.spark.filter((v) => v != null).length < 2) ? " is-flat" : ""}`} aria-label="大きな数字">
        {bans.slice(0, BAN_MAX).map((b) => (
          <BigNumber key={b.label} ban={b} />
        ))}
      </section>
      {children}
      <p className="kb-foot">
        タブの数字＝松野さんの番の数。ボタン: 済み・あとで＝明日の朝 7:00 まで／担当に渡す＝大佐へ。押した後は「取り消す」で戻せる（担当に渡すは、大佐が拾う前だけ）。大家業とお金は月1で見るので「全部の数字」にあります。
      </p>
      <div className="kb-dock">
        <BoardToast />
        <BoardKeys boards={BOARDS.map((b) => ({ key: b.key, href: boardHref(b.id) }))} index={BOARDS.findIndex((b) => b.id === board.id)} />
      </div>
    </div>
  );
}
