/**
 * KPI ボードの枠（アイテム592）: 見出し・枚のタブ（数字＝松野さんの番の数）・結論の1行・大きな数字3つ（大家業とお金の枚は6つまで）・中身・画面下の案内帯（今使えるキー）。
 */
import type { ReactNode } from "react";
import { BAN_MAX, type Ban, type BoardDef, type BoardId } from "@/lib/kpiBoards";
import { BigNumber } from "./BoardParts";
import BoardKeys from "./BoardKeys";
import BoardTabs, { BOARD_STOPS } from "./BoardTabs";
import BoardToast from "./BoardToast";

export default function BoardFrame({
  board,
  counts,
  conclusion,
  bans,
  banMax = BAN_MAX,
  updated,
  hero,
  top,
  children,
}: {
  board: BoardDef;
  counts: Record<BoardId, number>;
  conclusion: string;
  bans: Ban[];
  /** 大きな数字の数（大家業とお金の枚だけ 6。ほかは 3） */
  banMax?: number;
  updated: string;
  /** 結論の1行の代わりに頭へ置く物（1枚目の「次の一手」の大きい札） */
  hero?: ReactNode;
  /** 結論・次の一手より上に置く物（1枚目の主要 KPI の札） */
  top?: ReactNode;
  children: ReactNode;
}) {
  return (
    <div className="kpi-page kb">
      <header className="kb-head">
        <h1>KPI</h1>
        <BoardTabs current={board.id} counts={counts} />
        <span className="kb-updated">{updated}</span>
      </header>
      <p className="kb-lead">松野さんの番になっている物と、担当が持っている赤・黄の数字を、タブごとに確かめる画面です。</p>
      {top}
      {hero ?? (
        <p className="kb-conclusion">
          <span className="kb-ask">{board.ask}</span>
          {conclusion}
        </p>
      )}
      <section className={`kb-bans${bans.every((b) => b.spark.filter((v) => v != null).length < 2) ? " is-flat" : ""}`} aria-label="大きな数字">
        {bans.slice(0, banMax).map((b) => (
          <BigNumber key={b.label} ban={b} />
        ))}
      </section>
      {children}
      <p className="kb-foot">
        {board.id === "value" ? "この枚は読むだけです。段は自動で進めず、次の段へ進むかは要対応の枚で確認します。" : <>タブの数字＝松野さんの番の数。ボタン: 済み・あとで＝明日の朝 7:00 まで／担当に渡す＝大佐へ。押した後は「取り消す」で戻せる（担当に渡すは、大佐が拾う前だけ）。大家業とお金の大きな数字は 7 の枚。月1の点数は「全部の数字」にあります。</>}
      </p>
      <div className="kb-dock">
        <BoardToast />
        <BoardKeys boards={BOARD_STOPS} index={BOARD_STOPS.findIndex((b) => b.key === board.key)} />
      </div>
    </div>
  );
}
