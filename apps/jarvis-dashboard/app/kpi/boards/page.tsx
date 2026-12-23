import Shell from "@/components/Shell";
import BoardFrame from "@/components/kpi/boards/BoardFrame";
import { TurnRow } from "@/components/kpi/boards/BoardParts";
import { boardBans, boardItems, boardOf, conclusion, tabCounts, turnItems } from "@/lib/kpiBoards";
import { loadKpi } from "@/lib/kpiLoad";

export const dynamic = "force-dynamic";

/**
 * KPI ボード（アイテム592・2026-12-23 松野さん決定）。今の長い画面（/kpi）と同じ元の数字を、枚に分けて出す。
 * この段は共通の部品と枠まで: どの枚も「結論の1行・大きな数字3つ・赤と黄の一覧（担当と期日の札）」。開くだけで書き込みはしない。
 */
export default async function KpiBoardsPage({ searchParams }: { searchParams: Promise<{ b?: string }> }) {
  const sp = await searchParams;
  const board = boardOf(sp.b);
  const { now, cards, extra } = await loadKpi();
  const items = turnItems(cards, extra);
  const here = boardItems(items, board.id);
  const mine = here.filter((i) => i.turn === "owner");
  const others = here.filter((i) => i.turn === "tantou");
  const updated = `${new Intl.DateTimeFormat("ja-JP", { timeZone: "Asia/Tokyo", month: "numeric", day: "numeric", hour: "2-digit", minute: "2-digit" }).format(now)} 時点`;
  return (
    <Shell active="/kpi">
      <BoardFrame board={board} counts={tabCounts(items)} conclusion={conclusion(board.id, items, cards)} bans={boardBans(board.id, cards, items, extra)} updated={updated}>
        <section className="kb-list" aria-label="松野さんの番">
          <h2>
            松野さんの番<small>{mine.length}件</small>
          </h2>
          {mine.length ? mine.map((i) => <TurnRow key={i.id} item={i} />) : <p className="kb-empty">今は松野さんの番はありません</p>}
        </section>
        {others.length ? (
          <section className="kb-list is-tantou" aria-label="担当が持っている物">
            <h2>
              担当が持っている赤・黄<small>{others.length}件・見るだけでよい</small>
            </h2>
            {others.map((i) => (
              <TurnRow key={i.id} item={i} />
            ))}
          </section>
        ) : null}
      </BoardFrame>
    </Shell>
  );
}
