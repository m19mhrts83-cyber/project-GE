import ValuePanel from "@/components/kpi/boards/ValuePanel";
import { valueConclusion } from "@/lib/kpiValue";
import { redirect } from "next/navigation";
import BusinessPlLinks from "@/components/BusinessPlLinks";
import { MQ_REFRESH_KEY } from "@/lib/businessPlLinks";
import Shell from "@/components/Shell";
import BoardFrame from "@/components/kpi/boards/BoardFrame";
import { AiPanels, JudgePanels, StuckPanels, WorkPanels } from "@/components/kpi/boards/BoardPanels";
import NumbersDrawer from "@/components/kpi/boards/NumbersDrawer";
import { FreshStrip, LineDefs, NextCard, ScopeNote, SigBar, TileGroups, TurnRow } from "@/components/kpi/boards/BoardParts";
import { DEFAULT_WHO, DELEGATE_TOP, boardBans, boardItems, boardOf, conclusion, freshNotes, isMine, lineDefs, nextStep, scopeCheck, sigCounts, tabCounts, tileGroups, turnItems, type BoardExtra } from "@/lib/kpiBoards";
import { DELEGATE_MIN_N, DELEGATE_MIN_RATE, delegationCandidates } from "@/lib/kpiDecisionVolume";
import { applyActions, type StoredAction } from "@/lib/kpiBoardActions";
import { zaimSnapshotOld } from "@/lib/kpi";
import { loadKpi } from "@/lib/kpiLoad";
import { createServiceClient } from "@/lib/supabase/admin";
import { createClient } from "@/lib/supabase/server";
import PhoneDigestCard from "@/components/kpi/boards/PhoneDigestCard";
import { phoneDigest } from "@/lib/kpiBoards";
import { ESTATE_MAX, estateConclusion, estateTiles, type EstateInput } from "@/lib/kpiEstate";
import { loadEstate } from "@/lib/kpiEstateLoad";
import { KURASHIFT_URL } from "@/lib/nav";
import AskPanel from "@/components/kpi/boards/AskPanel";
import AskWeekPanel from "@/components/kpi/boards/AskWeekPanel";
import LinkProofPanel from "@/components/kpi/boards/LinkProofPanel";
import { askBans, askConclusion, type AskInput } from "@/lib/kpiAsk";
import { loadAsk, loadAskWeeks } from "@/lib/kpiAskLoad";
import type { WeekRow } from "@/lib/kpiAskWeekly";
import TokensPanel from "@/components/kpi/boards/TokensPanel";
import { tokensBans, tokensConclusion, type TokensInput } from "@/lib/kpiTokens";
import { loadTokens } from "@/lib/kpiTokensLoad";
import ReportAccuracy from "@/components/kpi/boards/ReportAccuracy";
import { AuditLine } from "@/components/kpi/AuditParts";
import { canSeeAudit, loadAuditForViewer } from "@/lib/kpiAudit";
import { loadAudit, loadReportRows } from "@/lib/kpiReportLoad";
import PrimaryKpis from "@/components/kpi/boards/PrimaryKpis";
import { filterByKpi, kpiLabelOf, kpiOf, kpiParam, kpiTitle, otherChips, primaryTiles, kpiHref } from "@/lib/kpiPrimary";
import type { TurnItem } from "@/lib/kpiBoards";

export const dynamic = "force-dynamic";

const NO_SOURCE_NOTE = "「元なし」の札は、記録が無いか読めなかった数字です（0 ではありません）。";

/**
 * KPI の入口＝ボード（アイテム592・2026-12-23 松野さん決定）。長い画面（/kpi/all＝全部の数字）と同じ元の数字を、枚に分けて出す。
 * どの枚も「結論の1行・大きな数字3つ・赤と黄の一覧（担当と期日の札）」。要対応の枚は頭に「次の一手」の大きい札を置き、全部の数字は右から引き出す板に入れる（古い・未取得の札はいつも見える所に出す）。
 */
export default async function KpiBoardsPage({ searchParams }: { searchParams: Promise<{ b?: string; sig?: string; zaim?: string; audit?: string; k?: string }> }) {
  const sp = await searchParams;
  // 前からあるリンク（印で絞る・Zaim の内訳を開く）は、長い画面（全部の数字）へ送る
  if (sp.sig || sp.zaim) {
    const q = new URLSearchParams();
    if (sp.sig) q.set("sig", sp.sig);
    if (sp.zaim) q.set("zaim", sp.zaim);
    redirect(`/kpi/all?${q.toString()}${sp.zaim ? "#zaim-detail" : ""}`);
  }
  const board = boardOf(sp.b);
  const { now, cards, extra, zaim, vol, tdv, flows, weeks9, value } = await loadKpi();
  const bx: BoardExtra = {
    value,
    wait: extra.wait,
    red: extra.red,
    zaim: zaim?.kpi ? { needsDecision: zaim.kpi.needs_decision ?? 0, ownerActions: zaim.kpi.owner_actions ?? 0, snapshotOld: zaimSnapshotOld(zaim.snapshot_at, now) } : undefined,
    delegate: { kinds: delegationCandidates(vol.meta?.orca?.rec30?.kind, DELEGATE_TOP).map((k) => k.key) },
  };
  // 押したボタンの効き（受け皿の表）。表が読めない時はボタンを出さない（押せるように見せて記録できない、を避ける）
  const svc = createServiceClient();
  const since = new Date(now - 8 * 86_400_000).toISOString();
  const readActs = (cols: string) => svc!.from("kpi_board_actions").select(cols).gte("created_at", since).order("created_at", { ascending: true }).limit(500);
  // 取り消しの列（op_id・undo_of）・渡した結果の列（handoff_to・handoff_item）がまだ無い表でも、ボタンは出す（その間は取り消し・渡した先が出ないだけ）
  const BASE_COLS = "row_id,action,created_at,hide_until,handoff_state,handoff_at";
  let acts = svc ? await readActs(`${BASE_COLS},op_id,undo_of,handoff_to,handoff_item`) : null;
  if (acts?.error && svc) acts = await readActs(`${BASE_COLS},op_id,undo_of`);
  if (acts?.error && svc) acts = await readActs(BASE_COLS);
  const buttonsOn = !!acts && !acts.error;
  const applied = applyActions(turnItems(cards, bx), buttonsOn ? ((acts?.data || []) as unknown as StoredAction[]) : [], now, DEFAULT_WHO);
  const items = applied.items;
  // 1枚目だけ: 主要 KPI の札で要対応を絞る（?k=…。アイテム592・2027-01-02 松野さん）
  const kSel = board.id === "todo" ? kpiParam(sp.k, items) : null;
  const here = board.id === "todo" ? filterByKpi(items, kSel) : boardItems(items, board.id);
  const mine = here.filter((i) => i.turn === "owner");
  const mineN = here.filter(isMine).length;
  const others = here.filter((i) => i.turn === "tantou");
  const sig = sigCounts(cards);
  const step = nextStep(here);
  const kpiTag = (i: TurnItem) => ({ label: kpiLabelOf(i, cards), unlinked: kpiOf(i) == null });
  const kName = kpiTitle(kSel, cards);
  const keep = { audit: sp.audit };
  // 7枚目（大家業とお金）: 大きな数字の札だけ。開いた時だけ読む（他の枚の読み込みは増やさない）
  let estate: EstateInput | null = null;
  let mqRefresh: string | null = null;
  if (board.id === "estate") {
    const sb = svc ?? (await createClient());
    const d = extra.deal;
    const [loaded, mq] = await Promise.all([loadEstate(sb), sb.from("sync_meta").select("value").eq("key", MQ_REFRESH_KEY).maybeSingle()]);
    mqRefresh = (mq.data?.value as string | undefined) ?? null;
    estate = {
      ...loaded,
      week: d ? { all: d.all[d.all.length - 1], kept: d.kept[d.kept.length - 1], weekStart: weeks9[weeks9.length - 1] } : null,
      cf: cards.find((c) => c.id === "landlord_cf"),
      now,
      href: { pipeline: `${KURASHIFT_URL}/realestate/deals`, intake: "/properties", finance: "/metrics" },
    };
  }
  // 8枚目（質問）: 質問の台帳を見るだけ。開いた時だけ正本を読む
  let ask: { input: AskInput | null; weeks: WeekRow[] | null } | null = null;
  if (board.id === "ask") {
    const [input, weeks] = await Promise.all([loadAsk(svc).catch(() => null), loadAskWeeks(svc).catch(() => null)]);
    ask = { input, weeks };
  }
  // 9枚目（トークン）: 表側で束ねたビューだけを読む。開いた時だけ
  const tokens: { input: TokensInput | null } | null = board.id === "tokens" ? { input: await loadTokens(svc, now).catch(() => null) } : null;
  // 監査の1行と見積もりの精度は松野さん本人の役だけ（ボットの役では出さない・読みにも行かない）
  let audit: Awaited<ReturnType<typeof loadAuditForViewer>> = { allowed: false };
  let report: { rows: Awaited<ReturnType<typeof loadReportRows>> | null } | null = null;
  if (board.id === "todo" || board.id === "tokens") {
    const db = await createClient();
    const who = await db.rpc("send_approval_viewer");
    const viewer = who.error ? null : who.data;
    if (board.id === "todo") audit = await loadAuditForViewer(viewer, () => loadAudit(sp.audit));
    else if (canSeeAudit(viewer)) report = { rows: await loadReportRows(db).catch(() => null) };
  }
  const updated = `${new Intl.DateTimeFormat("ja-JP", { timeZone: "Asia/Tokyo", month: "numeric", day: "numeric", hour: "2-digit", minute: "2-digit" }).format(now)} 時点`;
  return (
    <Shell active="/kpi">
      <BoardFrame
        board={board}
        counts={tabCounts(items)}
        conclusion={board.id === "value" ? valueConclusion(value) : estate ? estateConclusion(estate) : ask ? askConclusion(ask.input, now) : tokens ? tokensConclusion(tokens.input) : conclusion(board.id, items, cards)}
        bans={estate ? estateTiles(estate) : ask ? askBans(ask.input, now) : tokens ? tokensBans(tokens.input) : boardBans(board.id, cards, items, bx)}
        banMax={estate ? ESTATE_MAX : undefined}
        updated={updated}
        top={board.id === "todo" ? <PrimaryKpis tiles={primaryTiles(cards, items)} others={otherChips(items, cards)} selected={kSel} keep={keep} total={items.length} /> : undefined}
        hero={
          board.id === "todo" ? (
            <>
              {kName ? (
                <p className="kp-filter" role="status">
                  「{kName}」に紐付く要対応だけを出しています（{here.length}件）。<a href={kpiHref(null, kSel, keep)}>すべてに戻す</a>
                </p>
              ) : null}
              <NextCard item={step.next} left={step.left} buttons={buttonsOn} kpi={step.next ? kpiTag(step.next) : undefined} emptyText={kName ? `「${kName}」に紐付く松野さんの番はありません。` : undefined} />
            </>
          ) : undefined
        }>
        {board.id === "todo" ? (
          <>
            <ScopeNote check={scopeCheck(cards, items)} updated={updated} />
            {audit.allowed ? <AuditLine data={audit.data} variant={sp.audit} /> : null}
            <div className="kb-tools">
              <FreshStrip notes={freshNotes(cards)} />
              <NumbersDrawer label="全部の数字" summary={`${cards.length}個・赤 ${sig.red}・黄 ${sig.yellow}`}>
                <SigBar counts={sig} />
                <LineDefs defs={lineDefs({ delegateMinN: DELEGATE_MIN_N, delegateMinRate: DELEGATE_MIN_RATE, redLineDays: extra.red?.lineDays ?? null })} />
                <TileGroups groups={tileGroups(cards)} />
              </NumbersDrawer>
            </div>
            {step.rest.length ? (
              <section className="kb-list" aria-label="ほかの自分の対応">
                <h2>
                  ほかの自分の対応
                  <small>
                    {step.left}件{applied.hidden ? `・あとでにした ${applied.hidden}件は明日の朝まで隠している` : ""}
                  </small>
                </h2>
                {step.rest.map((i) => (
                  <TurnRow key={i.id} item={i} buttons={buttonsOn} kpi={kpiTag(i)} />
                ))}
              </section>
            ) : applied.hidden ? (
              <p className="kb-quiet">あとでにした {applied.hidden}件は明日の朝まで隠している</p>
            ) : null}
            {others.length ? (
              <section className="kb-list is-tantou" aria-label="担当が持っている物">
                <h2>
                  担当が持っている赤・黄<small>{others.length}件・見るだけでよい</small>
                </h2>
                {others.map((i) => (
                  <TurnRow key={i.id} item={i} buttons={buttonsOn} kpi={kpiTag(i)} />
                ))}
              </section>
            ) : kName ? (
              <p className="kb-quiet">「{kName}」に紐付く、担当が持っている赤・黄はありません。</p>
            ) : null}
          </>
        ) : estate ? (
          <>
            <BusinessPlLinks refresh={mqRefresh} />
            <p className="kb-quiet">この枚は大きな数字だけです。札を押すと元の画面が開きます。{NO_SOURCE_NOTE}</p>
          </>
        ) : ask ? (
          <AskPanel input={ask.input} now={now}>
            <LinkProofPanel now={now} />
            <AskWeekPanel rows={ask.weeks} />
          </AskPanel>
        ) : tokens ? (
          <>
            {report ? <ReportAccuracy rows={report.rows} /> : null}
            <TokensPanel input={tokens.input} />
          </>
        ) : (
          <>
            {/* iPhone 幅では件数とリンクだけ（締めの分 C4）。広い画面では下の中身（.kb-wide）を出す */}
            <PhoneDigestCard digest={phoneDigest(board.id, items, boardBans(board.id, cards, items, bx), applied.hidden)} />
            <div className="kb-wide">
              {board.id === "value" ? <ValuePanel rows={value} /> : null}
              {board.id === "judge" ? <JudgePanels wait={extra.wait} vol={vol} /> : null}
              {board.id === "stuck" ? <StuckPanels red={extra.red} schedule={extra.schedule} backup={extra.backup} zaim={zaim} zaimOld={zaim ? zaimSnapshotOld(zaim.snapshot_at, now) : null} /> : null}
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
                    <TurnRow key={i.id} item={i} buttons={buttonsOn} />
                  ))}
                </section>
              ) : null}
            </div>
          </>
        )}
      </BoardFrame>
    </Shell>
  );
}
