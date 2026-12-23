import { redirect } from "next/navigation";
import Shell from "@/components/Shell";
import BoardFrame from "@/components/kpi/boards/BoardFrame";
import { AiPanels, JudgePanels, StuckPanels, WorkPanels } from "@/components/kpi/boards/BoardPanels";
import { ScopeNote, SigBar, TileGroups, TurnRow } from "@/components/kpi/boards/BoardParts";
import { DEFAULT_WHO, DELEGATE_TOP, boardBans, boardItems, boardOf, conclusion, isMine, scopeCheck, sigCounts, tabCounts, tileGroups, turnItems, type BoardExtra } from "@/lib/kpiBoards";
import { delegationCandidates } from "@/lib/kpiDecisionVolume";
import { applyActions, type StoredAction } from "@/lib/kpiBoardActions";
import { loadKpi } from "@/lib/kpiLoad";
import { createServiceClient } from "@/lib/supabase/admin";

export const dynamic = "force-dynamic";

/**
 * KPI の入口＝ボード（アイテム592・2026-12-23 松野さん決定）。長い画面（/kpi/all＝全部の数字）と同じ元の数字を、枚に分けて出す。
 * どの枚も「結論の1行・大きな数字3つ・赤と黄の一覧（担当と期日の札）」。要対応の枚は右に全部の数字の小さな札を並べる。開くだけで書き込みはしない。
 */
export default async function KpiBoardsPage({ searchParams }: { searchParams: Promise<{ b?: string; sig?: string; zaim?: string }> }) {
  const sp = await searchParams;
  // 前からあるリンク（印で絞る・Zaim の内訳を開く）は、長い画面（全部の数字）へ送る
  if (sp.sig || sp.zaim) {
    const q = new URLSearchParams();
    if (sp.sig) q.set("sig", sp.sig);
    if (sp.zaim) q.set("zaim", sp.zaim);
    redirect(`/kpi/all?${q.toString()}${sp.zaim ? "#zaim-detail" : ""}`);
  }
  const board = boardOf(sp.b);
  const { now, cards, extra, zaim, vol, tdv, flows } = await loadKpi();
  const bx: BoardExtra = {
    wait: extra.wait,
    red: extra.red,
    zaim: zaim?.kpi ? { needsDecision: zaim.kpi.needs_decision ?? 0, ownerActions: zaim.kpi.owner_actions ?? 0 } : undefined,
    delegate: { kinds: delegationCandidates(vol.meta?.orca?.rec30?.kind, DELEGATE_TOP).map((k) => k.key) },
  };
  // 押したボタンの効き（受け皿の表）。表が読めない時はボタンを出さない（押せるように見せて記録できない、を避ける）
  const svc = createServiceClient();
  const acts = svc
    ? await svc
        .from("kpi_board_actions")
        .select("row_id,action,created_at,hide_until,handoff_state,handoff_at")
        .gte("created_at", new Date(now - 8 * 86_400_000).toISOString())
        .order("created_at", { ascending: true })
        .limit(500)
    : null;
  const buttonsOn = !!acts && !acts.error;
  const applied = applyActions(turnItems(cards, bx), buttonsOn ? ((acts?.data || []) as StoredAction[]) : [], now, DEFAULT_WHO);
  const items = applied.items;
  const here = boardItems(items, board.id);
  const mine = here.filter((i) => i.turn === "owner");
  const mineN = here.filter(isMine).length;
  const others = here.filter((i) => i.turn === "tantou");
  const updated = `${new Intl.DateTimeFormat("ja-JP", { timeZone: "Asia/Tokyo", month: "numeric", day: "numeric", hour: "2-digit", minute: "2-digit" }).format(now)} 時点`;
  return (
    <Shell active="/kpi">
      <BoardFrame board={board} counts={tabCounts(items)} conclusion={conclusion(board.id, items, cards)} bans={boardBans(board.id, cards, items, bx)} updated={updated}>
        {board.id === "todo" ? (
          <>
          <ScopeNote check={scopeCheck(cards, items)} updated={updated} />
          <div className="kb-cols">
            <div>
            <section className="kb-list" aria-label="松野さんの番">
              <h2>
                松野さんの番
                <small>
                  {mineN}件{applied.hidden ? `・あとでにした ${applied.hidden}件は明日の朝まで隠している` : ""}
                </small>
              </h2>
              {mine.length ? mine.map((i) => <TurnRow key={i.id} item={i} buttons={buttonsOn} />) : <p className="kb-empty">今は松野さんの番はありません</p>}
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
            </div>
            <aside className="kb-side" aria-label="全部の数字">
              <h2>
                全部の数字<small>{cards.length}個・色の帯＝状態</small>
              </h2>
              <SigBar counts={sigCounts(cards)} />
              <TileGroups groups={tileGroups(cards)} />
            </aside>
          </div>
          </>
        ) : (
          <>
            {board.id === "judge" ? <JudgePanels wait={extra.wait} vol={vol} /> : null}
            {board.id === "stuck" ? <StuckPanels red={extra.red} schedule={extra.schedule} backup={extra.backup} zaim={zaim} /> : null}
            {board.id === "work" ? <WorkPanels tdv={tdv} flows={flows} /> : null}
            {board.id === "ai" ? <AiPanels ai={extra.ai} pace={cards.find((c) => c.id === "agent_pace")} /> : null}
            <section className="kb-list" aria-label="松野さんの番">
              <h2>
                松野さんの番
                <small>
                  {mineN}件{applied.hidden ? `・あとでにした ${applied.hidden}件は明日の朝まで隠している` : ""}
                </small>
              </h2>
              {mine.length ? mine.map((i) => <TurnRow key={i.id} item={i} buttons={buttonsOn} />) : <p className="kb-empty">今は松野さんの番はありません</p>}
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
          </>
        )}
      </BoardFrame>
    </Shell>
  );
}
