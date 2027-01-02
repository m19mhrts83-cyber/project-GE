import Shell from "@/components/Shell";
import { cardFor } from "@/lib/hoshitori";
import { loadHoshitoriForDeal } from "@/lib/hoshitoriLoad";
import { starRow, type StarRow } from "@/lib/hoshitoriSummary";
import EnqueueJobButton from "@/components/EnqueueJobButton";
import DealsDrawerHost from "@/components/DealsDrawerHost";
import DealsListTable, { type DealsListRow } from "@/components/DealsListTable";
import DealReviewActions from "@/components/DealReviewActions";
import RealEstateLaneNav from "@/components/RealEstateLaneNav";
import { createClient } from "@/lib/supabase/server";
import { formatJstDateTime, fmtYen } from "@/lib/format";
import { readMacWatchStatus } from "@/lib/macWatchStatus";
import {
  DEAL_STATUS_LABEL,
  SOURCE_BADGE,
  dealGmailUrl,
  dealOriginChip,
  formatLandValuePct,
  grokOneLine,
  inquiryPhase,
  lastActivityLine,
  parseDealsTab,
  type DealsTabId,
} from "@/lib/rePipelineUi";
import {
  evaluateInquiryCandidate,
  type ReDealForInquiry,
} from "@/lib/reInquiryCandidate";
import { loadInquiryAutoConfig } from "@/lib/reInquiryAutoConfig";
import { getTier2QueueSummary } from "@/lib/reInquiryTier2Queue";
import { dedupeAndPrioritizeDeals } from "@/lib/reDealDedupe";
import {
  RECENT_DEAL_SORT_COLUMNS,
  RECENT_DEALS_DAYS,
  RECENT_DEALS_LIMIT,
  pickRecentDeals,
} from "@/lib/reDealRecent";
import {
  filterBuyPushDeals,
  filterDetailedInvestigationDeals,
  filterInProgressDeals,
} from "@/lib/reDealPursue";
import DetailedInvestigatedDealsSection from "@/components/DetailedInvestigatedDealsSection";
import MovingDealsSection from "@/components/MovingDealsSection";
import ViewingBoardSection from "@/components/ViewingBoardSection";
import {
  acquisitionNextStep,
  filterViewingBoardDeals,
  getAcquisition,
} from "@/lib/reDealStages";
import {
  formatMatchScore,
  scoreBand,
  scoreBandLabel,
  scoreCellStyle,
  scoreHitsPreview,
} from "@/lib/reDealScoreUi";
import PropertyNoTags from "@/components/PropertyNoTags";
import { loadPropertyNumbers } from "@/lib/propertyNumberLoad";
import { rowNumbers, tagMatches, tagView, type TagView } from "@/lib/propertyNumberTags";
import Link from "next/link";
import { Suspense } from "react";

export const dynamic = "force-dynamic";

const FUNNEL = ["info", "viewing", "offer", "loan", "purchased"] as const;

const TAB_LINKS: { id: DealsTabId; label: string }[] = [
  { id: "candidates", label: "候補" },
  { id: "all", label: "全ファネル" },
  { id: "passed", label: "見送り" },
];

function inquiryChipStyle(status: string): Record<string, string | number> {
  const base = {
    display: "inline-block",
    padding: "2px 8px",
    borderRadius: 4,
    fontSize: "var(--deals-sub)",
    fontWeight: 600,
    border: "1px solid var(--border)",
  };
  if (status === "has_reply")
    return { ...base, background: "var(--ok-soft)", borderColor: "var(--ok-line)" };
  if (
    status === "awaiting_reply" ||
    status === "sent" ||
    status === "sending" ||
    status === "awaiting_grok"
  )
    return { ...base, background: "var(--info-soft)", borderColor: "var(--info-line)" };
  if (status === "awaiting_first_inquiry")
    return { ...base, background: "var(--info-soft)", borderColor: "var(--info-line)", color: "var(--info)" };
  // none / draft = 未問合せ
  return { ...base, background: "var(--warn-soft)", borderColor: "var(--warn-line)", color: "var(--med)" };
}

export default async function RealEstateDealsPage({
  searchParams,
}: {
  searchParams?: Promise<{
    deal?: string;
    tab?: string;
    vendor?: string;
    inquiry?: string;
    no?: string;
  }>;
}) {
  const sp = (await searchParams) || {};
  const highlightDeal = (sp.deal || "").trim();
  const tab = parseDealsTab(sp.tab);
  const vendorFilter = (sp.vendor || "").trim();
  const inquiryFilter = (sp.inquiry || "").trim();
  const noQuery = (sp.no || "").slice(0, 40).trim();

  const supabase = await createClient();
  const {
    data: { user },
  } = await supabase.auth.getUser();
  // 物件の番号（読むだけ・サーバーの鍵。ログインした人の画面の裏でだけ読む）。読めなければ null＝「番号を読めませんでした」
  const numbers = user ? await loadPropertyNumbers() : null;
  const tags = numbers?.tags ?? null;
  const numberView = (id: string): TagView => tagView(tags, [id]);
  // 番号で探す（一覧に出ない見送りの行も、番号で当たれば出す）。当たる行は番号の表にある行だけ
  let noHits: { id: string; title: string | null; status: string }[] = [];
  let noHitsError = "";
  if (noQuery && tags) {
    const ids = [...tags.keys()].filter((id) => tagMatches(noQuery, null, [id], numberView(id)));
    for (let i = 0; i < ids.length && !noHitsError; i += 150) {
      const { data, error } = await supabase.from("kurashift_re_deals").select("id,title,status").in("id", ids.slice(i, i + 150));
      if (error) noHitsError = error.message;
      noHits.push(...((data || []) as typeof noHits));
    }
    const order = new Map(ids.map((id, i) => [id, i]));
    noHits = noHits.sort((a, b) => (order.get(a.id) ?? 0) - (order.get(b.id) ?? 0));
  }
  // 物件ページの星取1行（判定は lib/hoshitori.ts。読めなければ undefined＝「読めませんでした」と出す）
  let hoshitoriRow: StarRow | null | undefined = null;
  if (highlightDeal) {
    try {
      const card = cardFor(await loadHoshitoriForDeal(supabase, highlightDeal), highlightDeal);
      hoshitoriRow = card ? starRow(card) : null;
    } catch (e) {
      // 0件（null）と区別し、画面には失敗と出す。原因はサーバーのログに残す（ページのほかの部分は続ける）
      console.error("[hoshitori] 物件ページの星取を読めませんでした:", e instanceof Error ? e.message : String(e));
      hoshitoriRow = undefined;
    }
  }

  const DEAL_COLUMNS =
    "id, title, status, source, area, structure, price_man, yield_pct, match_score, created_at, updated_at, stage, stage_updated_at, advice_json, summary_json, inquiry_status, inquiry_thread_id, inquiry_sent_at";
  // 上位200件（match_score 順）だけだと、スコアの低い新着（[117調査]・[Grok調査] など）が一覧に出ない。
  // 直近14日の候補（情報・内見）を別に読み、重ならない分だけ足す（2026-12-06）。
  // 直近は、作成日・段階の日付・最後にメールが届いた日時の新しいほうで見る（アイテム613）。
  const recentSinceMs = Date.now() - RECENT_DEALS_DAYS * 24 * 60 * 60 * 1000;
  const recentSince = new Date(recentSinceMs).toISOString();
  const [
    { data: topDeals },
    recentLists,
    { data: criteria },
    { data: ops },
    { data: buyPlan },
  ] =
    await Promise.all([
      supabase
        .from("kurashift_re_deals")
        .select(DEAL_COLUMNS)
        .order("match_score", { ascending: false, nullsFirst: false })
        .order("updated_at", { ascending: false })
        .limit(200),
      Promise.all(
        RECENT_DEAL_SORT_COLUMNS.map((col) =>
          supabase
            .from("kurashift_re_deals")
            .select(DEAL_COLUMNS)
            .in("status", ["info", "viewing"])
            .gte(col, recentSince)
            .order(col, { ascending: false })
            .limit(RECENT_DEALS_LIMIT)
        )
      ),
      supabase
        .from("kurashift_buy_plan_criteria")
        .select("kind, raw_text, sort_order, version_id")
        .order("sort_order", { ascending: true })
        .limit(40),
      supabase
        .from("kurashift_ops_consult_events")
        .select("occurred_at, subject, tags, snippet")
        .order("occurred_at", { ascending: false })
        .limit(8),
      supabase
        .from("kurashift_buy_plan_versions")
        .select("id, version_key, label")
        .eq("is_canonical", true)
        .maybeSingle(),
    ]);

  const topIds = new Set((topDeals || []).map((d) => d.id));
  const recentDeals = pickRecentDeals(
    recentLists.map((r) => r.data),
    recentSinceMs
  );
  const deals = [
    ...(topDeals || []),
    ...recentDeals.filter((d) => !topIds.has(d.id)),
  ];

  const watch = await readMacWatchStatus(120);
  const inquiryConfig = loadInquiryAutoConfig();

  function inquiryEval(d: ReDealForInquiry) {
    return evaluateInquiryCandidate(d, inquiryConfig);
  }

  let visibleDeals = (deals || []).filter((d) => {
    if (vendorFilter) {
      const sj =
        d.summary_json && typeof d.summary_json === "object"
          ? (d.summary_json as { vendor_id?: string })
          : {};
      if (sj.vendor_id !== vendorFilter) return false;
    }
    if (inquiryFilter === "has_reply") {
      const inq =
        d.inquiry_status ||
        (d.summary_json &&
        typeof d.summary_json === "object" &&
        typeof (d.summary_json as { inquiry_status?: string }).inquiry_status ===
          "string"
          ? (d.summary_json as { inquiry_status: string }).inquiry_status
          : "none");
      if (inq !== "has_reply") return false;
    }
    if (inquiryFilter === "ready") {
      if (!inquiryEval(d).tier1) return false;
      return true;
    }
    if (tab === "candidates") {
      if (d.status !== "info" && d.status !== "viewing") return false;
      // 受付終了メールは候補から外す（見送り反映前の保険）
      const title = String(d.title || "");
      if (
        title.includes("※受付終了※") ||
        title.includes("＊受付終了＊") ||
        title.includes("*受付終了*")
      ) {
        return false;
      }
      return true;
    }
    if (tab === "passed") return d.status === "passed";
    return d.status !== "archived";
  });

  const dedupedVisible = dedupeAndPrioritizeDeals(visibleDeals, {
    preferId: highlightDeal,
  });
  visibleDeals = dedupedVisible.deals;
  const dedupeHiddenCount = dedupedVisible.hiddenCount;

  const allDealIds = (deals || []).map((d) => d.id);

  const [{ data: dealMessages }, { data: dealEvents }] = await Promise.all([
      allDealIds.length > 0
        ? supabase
            .from("kurashift_re_deal_messages")
            .select(
              "deal_id, direction, kind, subject, from_email, occurred_at, body_text"
            )
            .in("deal_id", allDealIds)
            .order("occurred_at", { ascending: true })
            .limit(500)
        : Promise.resolve({ data: [] as Array<{ deal_id: string }> }),
      allDealIds.length > 0
        ? supabase
            .from("kurashift_re_deal_events")
            .select("deal_id, event_type, summary, occurred_at")
            .in("deal_id", allDealIds)
            .order("occurred_at", { ascending: false })
            .limit(400)
        : Promise.resolve({ data: [] as Array<{ deal_id: string }> }),
    ]);

  const messagesByDeal = new Map<
    string,
    Array<{
      direction?: string;
      subject?: string;
      occurred_at?: string;
      body_text?: string;
    }>
  >();
  for (const m of dealMessages || []) {
    const row = m as {
      deal_id: string;
      direction?: string;
      subject?: string;
      occurred_at?: string;
      body_text?: string;
    };
    const list = messagesByDeal.get(row.deal_id) || [];
    list.push(row);
    messagesByDeal.set(row.deal_id, list);
  }

  const eventsByDeal = new Map<
    string,
    Array<{ event_type?: string; summary?: string; occurred_at?: string }>
  >();
  for (const e of dealEvents || []) {
    const row = e as {
      deal_id: string;
      event_type?: string;
      summary?: string;
      occurred_at?: string;
    };
    const list = eventsByDeal.get(row.deal_id) || [];
    list.push(row);
    eventsByDeal.set(row.deal_id, list);
  }

  const candidateDeals = dedupeAndPrioritizeDeals(
    (deals || []).filter((d) => d.status === "info" || d.status === "viewing")
  ).deals;
  let needReply = 0;
  let grokPending = 0;
  let inquiryNone = 0;
  let inquiryReady = 0;
  let viewingCount = 0;
  let awaitingGrok = 0;
  let awaitingReply = 0;
  let hasReplyNoS3 = 0;
  for (const d of candidateDeals) {
    if (d.status === "viewing") viewingCount++;
    const inq = d.inquiry_status || "none";
    if (inq === "has_reply") needReply++;
    if (inq === "awaiting_grok") awaitingGrok++;
    if (inq === "awaiting_reply") awaitingReply++;
    if (inq === "none" || inq === "draft" || inq === "awaiting_first_inquiry")
      inquiryNone++;
    if (d.source !== "mail_grok") grokPending++;
    const sj =
      d.summary_json && typeof d.summary_json === "object"
        ? (d.summary_json as Record<string, unknown>)
        : {};
    const hasS3 =
      sj.s3_investigation != null && typeof sj.s3_investigation === "object";
    if (inq === "has_reply" && !hasS3) hasReplyNoS3++;
  }
  for (const d of candidateDeals) {
    if (inquiryEval(d).tier1) inquiryReady++;
  }

  const { data: pickSyncMeta } = await supabase
    .from("sync_meta")
    .select("value, updated_at")
    .eq("key", "kurashift_obsidian_pick_sync")
    .maybeSingle();
  const pickSyncVal =
    pickSyncMeta?.value && typeof pickSyncMeta.value === "object"
      ? (pickSyncMeta.value as Record<string, unknown>)
      : null;
  const pickSyncAt =
    typeof pickSyncVal?.at === "string"
      ? pickSyncVal.at
      : pickSyncMeta?.updated_at || null;
  const pickSyncMatched =
    typeof pickSyncVal?.matched === "number" ? pickSyncVal.matched : null;
  const pickSyncNewest =
    typeof pickSyncVal?.newest_file === "string"
      ? pickSyncVal.newest_file
      : null;

  const tier2Summary = await getTier2QueueSummary(supabase);
  const tier2Count = tier2Summary.queue.length;

  const dedupedDealsList = dedupeAndPrioritizeDeals(deals || []).deals;
  const detailedInvestigatedDeals = filterDetailedInvestigationDeals(
    dedupedDealsList
  );
  const detailedCount = detailedInvestigatedDeals.length;
  const inProgressDeals = filterInProgressDeals(
    dedupedDealsList
  );
  const buyPushDeals = filterBuyPushDeals(
    dedupedDealsList
  );
  const viewingBoardDeals = filterViewingBoardDeals(dedupedDealsList).map(
    (d) => ({ ...d, href: openDealHref(d.id) })
  );

  const counts: Record<string, number> = {};
  for (const s of Object.keys(DEAL_STATUS_LABEL)) counts[s] = 0;
  for (const d of deals || []) {
    counts[d.status] = (counts[d.status] || 0) + 1;
  }

  const canonId = buyPlan?.id;
  const criteriaLines = (criteria || []).filter(
    (c) => !canonId || c.version_id === canonId
  );

  const slimTable = tab === "candidates";

  function tabHref(nextTab: DealsTabId) {
    const q = new URLSearchParams();
    q.set("tab", nextTab);
    if (highlightDeal) q.set("deal", highlightDeal);
    if (vendorFilter) q.set("vendor", vendorFilter);
    if (inquiryFilter) q.set("inquiry", inquiryFilter);
    return `/realestate/deals?${q.toString()}`;
  }

  function openDealHref(dealId: string) {
    const q = new URLSearchParams();
    q.set("tab", tab);
    q.set("deal", dealId);
    if (vendorFilter) q.set("vendor", vendorFilter);
    if (inquiryFilter) q.set("inquiry", inquiryFilter);
    return `/realestate/deals?${q.toString()}`;
  }

  const listRows: DealsListRow[] = visibleDeals.map((d) => {
    const sj =
      d.summary_json && typeof d.summary_json === "object"
        ? (d.summary_json as Record<string, unknown>)
        : {};
    const grok =
      sj.grok && typeof sj.grok === "object"
        ? (sj.grok as Record<string, unknown>)
        : null;
    const inquiryStatus =
      d.inquiry_status ||
      (typeof sj.inquiry_status === "string" ? sj.inquiry_status : "none");
    const evalInq = inquiryEval(d);
    const fromRaw = typeof sj.from === "string" ? sj.from : null;
    const msgs = messagesByDeal.get(d.id) || [];
    const evs = eventsByDeal.get(d.id) || [];
    const activity = lastActivityLine(msgs, evs);
    const band = scoreBand(d.match_score);
    return {
      id: d.id,
      title: d.title || "",
      status: d.status,
      statusLabel: DEAL_STATUS_LABEL[d.status] || d.status,
      sourceBadge: slimTable
        ? SOURCE_BADGE[d.source] || d.source
        : d.source,
      originChip: dealOriginChip({
        title: d.title,
        source: d.source,
        summaryJson: sj,
      }),
      area: d.area || "—",
      priceLabel:
        d.price_man != null ? fmtYen(Number(d.price_man) * 10000) : "—",
      grokLine: grokOneLine(grok),
      inquiryStatus,
      activityLine: activity.at
        ? `${formatJstDateTime(activity.at).slice(0, 10)} ${activity.text.slice(0, 32)}`
        : "—",
      scoreLabel: formatMatchScore(d.match_score),
      scoreBand: band,
      hitsPreview: scoreHitsPreview(sj.hits),
      inProgress: inProgressDeals.some((p) => p.id === d.id),
      buyPush: buyPushDeals.some((p) => p.id === d.id),
      pursuing:
        inProgressDeals.some((p) => p.id === d.id) ||
        buyPushDeals.some((p) => p.id === d.id) ||
        detailedInvestigatedDeals.some((p) => p.id === d.id),
      highlighted: highlightDeal === d.id,
      numbers: numberView(d.id),
      badges: evalInq.badges,
      openHref: openDealHref(d.id),
      review: {
        gmailId: typeof sj.gmail_id === "string" ? sj.gmail_id : null,
        gmailUrl: dealGmailUrl(sj, d.source),
        gmailReadAt:
          typeof sj.gmail_read_at === "string" ? sj.gmail_read_at : null,
        fromRaw,
        inquiryReady: evalInq.tier1,
        inquiryHasTo: evalInq.hasTo,
        inquiryBadges: evalInq.badges,
        inquiryChannel: evalInq.inquiryChannel,
      },
    };
  });

  return (
    <Shell active="/realestate" email={user?.email ?? null}>
      <RealEstateLaneNav active="b-funnel" />
      <div className="deals-read">
      <p className="page-kicker">③-B · 実行</p>
      <h1>千三つファネル</h1>
      <p className="sub">
        基本線: 仕分け（確認した／見送り）→ 詳細問合せ → 内見 → 価格交渉 → 買い進め（買付・融資）。
        「確認した」は内見ではありません。早期フォローは「進行中」、買付以降が「買い進め」。
        進行中には「未問合せ」と「問合せ済」が混在します（問合せ列で区別）。
        行の「開く」で返信・判断履歴・第一問合せ。表示は同一案件を1件にまとめ、優先はメール問合せ → Grok（Webフォーム）の順。
        「評価スコア」は買い進め条件との一致度（数値＋高/中/低）。
        業者開拓は <a href="/realestate/vendors">業者開拓ウォッチ</a>。
      </p>
      {vendorFilter ? (
        <p className="meta">
          業者フィルタ: {vendorFilter}{" "}
          <Link href={`/realestate/deals?tab=${tab}`}>解除</Link>
        </p>
      ) : null}
      {inquiryFilter === "has_reply" ? (
        <p className="meta">
          問合せフィルタ: 要返信のみ{" "}
          <Link href={`/realestate/deals?tab=${tab}`}>解除</Link>
        </p>
      ) : null}
      {inquiryFilter === "ready" ? (
        <p className="meta">
          問合せフィルタ: 問合せ候補（Tier1）{" "}
          <Link href={`/realestate/deals?tab=${tab}`}>解除</Link>
        </p>
      ) : null}
      <p className="meta" style={{ marginBottom: 12 }}>
        {watch.label} · <a href="/jobs">ジョブ一覧</a>
      </p>

      <div className="card" id="no-search">
        <form method="get" className="pn-search" role="search" action="/realestate/deals#no-search">
          <input type="hidden" name="tab" value={tab} />
          <label className="meta">
            番号で探す（物件の番号 KD-0076・元の番号 No.336・行の頭8桁・「保留」）。見送りの行も出ます
            <br />
            <input name="no" defaultValue={noQuery} inputMode="search" aria-label="番号で探す" />
          </label>
          <button type="submit" className="btn">
            探す
          </button>
          {noQuery ? (
            <Link href={`/realestate/deals?tab=${tab}`} className="meta">
              解除
            </Link>
          ) : null}
        </form>
        {!tags ? <p className="hs-error">番号の表を読めませんでした（番号が無いのではありません）。</p> : null}
        {noQuery && tags ? (
          noHitsError ? (
            <p className="hs-error">行を読めませんでした（0件ではありません）: {noHitsError}</p>
          ) : noHits.length ? (
            <div style={{ overflowX: "auto" }}>
              <p className="pn-count">「{noQuery}」で当たった行 {noHits.length} 件</p>
              <table>
                <thead>
                  <tr>
                    <th className="rowno">#</th>
                    <th>番号・状態・物件</th>
                    <th>詳細</th>
                  </tr>
                </thead>
                <tbody>
                  {rowNumbers(noHits).map(({ n, row: d }) => (
                    <tr key={d.id}>
                      <td className="rowno">{n}</td>
                      <td>
                        <PropertyNoTags view={numberView(d.id)} status={DEAL_STATUS_LABEL[d.status] || d.status} />
                        {d.title || d.id.slice(0, 8)}
                      </td>
                      <td>
                        <Link href={`${openDealHref(d.id)}&no=${encodeURIComponent(noQuery)}`} className="btn">
                          開く
                        </Link>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          ) : (
            <p className="meta">「{noQuery}」に当たる行はありませんでした。</p>
          )
        ) : null}
      </div>

      <Suspense fallback={<div className="card mv-card">動いている物件を読んでいます…</div>}>
        <MovingDealsSection />
      </Suspense>

      {/* ☀️ 最上部：第一問合せ状況 ＆ Tier2/Tier3 サマリーカード */}
      <div
        className="card"
        style={{
          marginBottom: 20,
          borderColor: "var(--info-line)",
          background: "linear-gradient(135deg, var(--info-soft) 0%, var(--card-soft) 100%)",
          padding: "16px 20px",
          borderRadius: 8,
          boxShadow: "0 2px 4px rgba(0,0,0,0.04)",
        }}
      >
        <div
          style={{
            display: "flex",
            flexWrap: "wrap",
            alignItems: "center",
            justifyContent: "space-between",
            gap: 12,
            marginBottom: 10,
          }}
        >
          <div>
            <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
              <span
                style={{
                  background: "var(--accent)",
                  color: "#fff",
                  fontSize: "var(--deals-sub)",
                  fontWeight: 700,
                  padding: "2px 8px",
                  borderRadius: 4,
                  whiteSpace: "nowrap",
                }}
              >
                CLOUD TIER3
              </span>
              <strong style={{ fontSize: 16, color: "var(--ink)" }}>
                ☀️ 第一問合せ（資料請求）自動化ステータス
              </strong>
            </div>
            <p className="meta" style={{ marginTop: 4, marginBottom: 0, color: "var(--muted)" }}>
              朝07:30にGitHub Actionsが完全自走で優良物件に最速問合せ（上限5件）。夕方18:00にGrokBotが返信を詳細調査します。
            </p>
          </div>

          <div style={{ display: "flex", gap: 10, flexWrap: "wrap", alignItems: "center" }}>
            <Link
              href="/realestate/deals/tier2"
              className="btn"
              style={{
                background: "var(--accent)",
                color: "#fff",
                fontWeight: 600,
                fontSize: 13,
                padding: "8px 14px",
                border: "none",
                display: "inline-flex",
                alignItems: "center",
                gap: 6,
                textDecoration: "none",
              }}
            >
              <span>
                <span style={{ display: "inline-block" }}>⚡️ 送信待ち一覧（Tier2）を</span>
                <span style={{ display: "inline-block" }}>確認・一括送信</span>
              </span>
              <span
                style={{
                  background: "var(--accent)",
                  padding: "1px 7px",
                  borderRadius: 10,
                  fontSize: "var(--deals-sub)",
                }}
              >
                {tier2Count}件
              </span>
            </Link>
          </div>
        </div>

        <div
          style={{
            display: "grid",
            gridTemplateColumns: "repeat(auto-fit, minmax(180px, 1fr))",
            gap: 12,
            marginTop: 12,
            paddingTop: 12,
            borderTop: "1px solid var(--info-line)",
          }}
        >
          <div style={{ background: "var(--card)", padding: "10px 14px", borderRadius: 6, border: "1px solid var(--info-line)" }}>
            <div className="meta" style={{ fontSize: "var(--deals-sub)" }}>本日送信実績</div>
            <div style={{ fontSize: 20, fontWeight: 700, color: "var(--info)" }}>
              {tier2Summary.sent_today}{" "}
              <span style={{ fontSize: 13, fontWeight: 400, color: "var(--muted)" }}>
                / {tier2Summary.daily_cap} 件 (残 {tier2Summary.remaining} 件)
              </span>
            </div>
          </div>

          <div style={{ background: "var(--card)", padding: "10px 14px", borderRadius: 6, border: "1px solid var(--info-line)" }}>
            <div className="meta" style={{ fontSize: "var(--deals-sub)" }}>本日送信待ち（Tier2）</div>
            <div style={{ fontSize: 20, fontWeight: 700, color: tier2Count > 0 ? "var(--med)" : "var(--info)" }}>
              {tier2Count}{" "}
              <span style={{ fontSize: 13, fontWeight: 400, color: "var(--muted)" }}>件</span>
            </div>
          </div>

          <div style={{ background: "var(--card)", padding: "10px 14px", borderRadius: 6, border: "1px solid var(--info-line)" }}>
            <div className="meta" style={{ fontSize: "var(--deals-sub)" }}>安全ガード装備</div>
            <div style={{ fontSize: "var(--deals-sub)", fontWeight: 600, color: "var(--ok)", marginTop: 4 }}>
              ✅ 1社1通最高スコア選定<br />
              ✅ 即死KW除外（再建築不可等）<br />
              ✅ スパム防止ジッター (60-120秒)
            </div>
          </div>

          <div style={{ background: "var(--card)", padding: "10px 14px", borderRadius: 6, border: "1px solid var(--info-line)" }}>
            <div className="meta" style={{ fontSize: "var(--deals-sub)" }}>自動化設定</div>
            <div style={{ fontSize: "var(--deals-sub)", fontWeight: 600, color: "var(--ink)", marginTop: 4 }}>
              稼働状態: <span style={{ color: "var(--ok)" }}>完全クラウド自走 (有効)</span><br />
              実行定刻: 毎朝 07:30 JST<br />
              レポート: 専用LINE ＆ Jarvis Box
            </div>
          </div>
        </div>
      </div>

      <ViewingBoardSection deals={viewingBoardDeals} />

      {buyPushDeals.length > 0 ? (
        <div
          className="card"
          style={{
            marginBottom: 16,
            borderColor: "var(--ok-line)",
            background: "var(--ok-soft)",
          }}
        >
          <header>
            <span className="lvl">Buy</span>
            <strong>買い進め中・買付・融資（{buyPushDeals.length}）</strong>
          </header>
          <p className="meta" style={{ marginTop: 6, marginBottom: 8 }}>
            買付準備 → 買付提出 → 買付通過 → 融資申込 → 融資承認 → 売買契約 → 決済 → 引渡し。各案件の「開く」で段階・日付・チェックを記録。長期プランは{" "}
            <Link href="/realestate/buy-plan">買い進めプラン</Link>。
            問合せ列で未問合せ／問合せ済を区別できます。
          </p>
          <div style={{ overflowX: "auto" }}>
            <table>
              <thead>
                <tr>
                  <th className="rowno">#</th>
                  <th>段階</th>
                  <th>問合せ</th>
                  <th>評価スコア</th>
                  <th>物件</th>
                  <th>エリア</th>
                  <th>価格</th>
                  <th>土地値%</th>
                  <th>Grok</th>
                  <th>詳細</th>
                </tr>
              </thead>
              <tbody>
                {buyPushDeals.map((d, i) => {
                  const sj =
                    d.summary_json && typeof d.summary_json === "object"
                      ? (d.summary_json as Record<string, unknown>)
                      : {};
                  const grok =
                    sj.grok && typeof sj.grok === "object"
                      ? (sj.grok as Record<string, unknown>)
                      : null;
                  const inq =
                    d.inquiry_status ||
                    (typeof sj.inquiry_status === "string"
                      ? sj.inquiry_status
                      : "none");
                  const phase = inquiryPhase(inq);
                  const band = scoreBand(d.match_score);
                  const hits = scoreHitsPreview(sj.hits);
                  return (
                    <tr key={`buy-${d.id}`} id={`buy-${d.id}`}>
                      <td className="rowno">{i + 1}</td>
                      <td>
                        <strong>
                          {DEAL_STATUS_LABEL[d.status] || d.status}
                        </strong>
                        {(() => {
                          const nx = acquisitionNextStep(d);
                          const dates = getAcquisition(d).dates || {};
                          const last = Object.values(dates).filter(Boolean).sort().pop();
                          return (
                            <div className="meta" style={{ fontSize: "var(--deals-sub)" }}>
                              {nx.stageLabel}
                              {last ? ` · ${last}` : ""}
                              <br />▶ {nx.label}
                            </div>
                          );
                        })()}
                      </td>
                      <td>
                        <span style={inquiryChipStyle(inq)}>
                          {phase.label}
                        </span>
                      </td>
                      <td>
                        <div style={scoreCellStyle(band)}>
                          {formatMatchScore(d.match_score)}
                          {band !== "none" ? (
                            <span className="meta" style={{ marginLeft: 6 }}>
                              {scoreBandLabel(band)}
                            </span>
                          ) : null}
                        </div>
                        {hits ? (
                          <div className="meta" style={{ fontSize: "var(--deals-sub)" }}>
                            {hits}
                          </div>
                        ) : null}
                      </td>
                      <td>
                        <PropertyNoTags view={numberView(d.id)} />
                        {d.title}
                      </td>
                      <td className="meta">{d.area || "—"}</td>
                      <td className="meta">
                        {d.price_man != null
                          ? fmtYen(Number(d.price_man) * 10000)
                          : "—"}
                      </td>
                      <td className="meta" style={{ fontWeight: 600 }}>
                        {formatLandValuePct(grok)}
                      </td>
                      <td className="meta">{grokOneLine(grok)}</td>
                      <td>
                        <Link href={openDealHref(d.id)} className="btn">
                          開く
                        </Link>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        </div>
      ) : null}

      <DetailedInvestigatedDealsSection
        deals={detailedInvestigatedDeals}
        currentTab={tab}
      />

      {inProgressDeals.length > 0 ? (
        <div
          className="card"
          style={{
            marginBottom: 16,
            borderColor: "var(--info-line)",
            background: "var(--info-soft)",
          }}
        >
          <header
            style={{
              display: "flex",
              flexWrap: "wrap",
              alignItems: "baseline",
              gap: 8,
              justifyContent: "space-between",
            }}
          >
            <div>
              <span className="lvl">In progress</span>
              <strong>進行中・詳細問合せ中（{inProgressDeals.length}）</strong>
            </div>
            <a href="#deals-list" className="meta" style={{ fontSize: "var(--deals-sub)" }}>
              候補一覧へ ↓
            </a>
          </header>
          <p className="meta" style={{ marginTop: 6, marginBottom: 8 }}>
            仲介業者へ詳細問合せ中（返信待ち等）の案件です。
            返信後にGrok botで精査・ペルソナ分析された案件は上の<strong>「詳細調査済・内見＆相談検討」</strong>に昇格します。
            件数が多いときは枠内スクロールです。
          </p>
          <div
            style={{
              maxHeight: "min(42vh, 320px)",
              overflow: "auto",
              border: "1px solid var(--info-line)",
              borderRadius: 6,
              background: "var(--card)",
            }}
          >
            <table style={{ margin: 0 }}>
              <thead>
                <tr>
                  <th
                    className="rowno"
                    style={{
                      position: "sticky",
                      top: 0,
                      background: "var(--info-soft)",
                      zIndex: 1,
                    }}
                  >
                    #
                  </th>
                  <th
                    style={{
                      position: "sticky",
                      top: 0,
                      background: "var(--info-soft)",
                      zIndex: 1,
                    }}
                  >
                    段階
                  </th>
                  <th
                    style={{
                      position: "sticky",
                      top: 0,
                      background: "var(--info-soft)",
                      zIndex: 1,
                    }}
                  >
                    問合せ
                  </th>
                  <th
                    style={{
                      position: "sticky",
                      top: 0,
                      background: "var(--info-soft)",
                      zIndex: 1,
                    }}
                  >
                    評価スコア
                  </th>
                  <th
                    style={{
                      position: "sticky",
                      top: 0,
                      background: "var(--info-soft)",
                      zIndex: 1,
                    }}
                  >
                    物件
                  </th>
                  <th
                    style={{
                      position: "sticky",
                      top: 0,
                      background: "var(--info-soft)",
                      zIndex: 1,
                    }}
                  >
                    エリア
                  </th>
                  <th
                    style={{
                      position: "sticky",
                      top: 0,
                      background: "var(--info-soft)",
                      zIndex: 1,
                    }}
                  >
                    価格
                  </th>
                  <th
                    style={{
                      position: "sticky",
                      top: 0,
                      background: "var(--info-soft)",
                      zIndex: 1,
                    }}
                  >
                    土地値%
                  </th>
                  <th
                    style={{
                      position: "sticky",
                      top: 0,
                      background: "var(--info-soft)",
                      zIndex: 1,
                    }}
                  >
                    Grok
                  </th>
                  <th
                    style={{
                      position: "sticky",
                      top: 0,
                      background: "var(--info-soft)",
                      zIndex: 1,
                    }}
                  >
                    操作
                  </th>
                  <th
                    style={{
                      position: "sticky",
                      top: 0,
                      background: "var(--info-soft)",
                      zIndex: 1,
                    }}
                  >
                    詳細
                  </th>
                </tr>
              </thead>
              <tbody>
                {inProgressDeals.map((d, i) => {
                  const sj =
                    d.summary_json && typeof d.summary_json === "object"
                      ? (d.summary_json as Record<string, unknown>)
                      : {};
                  const grok =
                    sj.grok && typeof sj.grok === "object"
                      ? (sj.grok as Record<string, unknown>)
                      : null;
                  const inq =
                    d.inquiry_status ||
                    (typeof sj.inquiry_status === "string"
                      ? sj.inquiry_status
                      : "none");
                  const phase = inquiryPhase(inq);
                  const band = scoreBand(d.match_score);
                  const hits = scoreHitsPreview(sj.hits);
                  return (
                    <tr key={`prog-${d.id}`} id={`prog-${d.id}`}>
                      <td className="rowno">{i + 1}</td>
                      <td>
                        <strong>
                          {DEAL_STATUS_LABEL[d.status] || d.status}
                        </strong>
                      </td>
                      <td>
                        <span style={inquiryChipStyle(inq)}>
                          {phase.label}
                        </span>
                      </td>
                      <td>
                        <div style={scoreCellStyle(band)}>
                          {formatMatchScore(d.match_score)}
                          {band !== "none" ? (
                            <span className="meta" style={{ marginLeft: 6 }}>
                              {scoreBandLabel(band)}
                            </span>
                          ) : null}
                        </div>
                        {hits ? (
                          <div className="meta" style={{ fontSize: "var(--deals-sub)" }}>
                            {hits}
                          </div>
                        ) : null}
                      </td>
                      <td>
                        <PropertyNoTags view={numberView(d.id)} />
                        {d.title}
                      </td>
                      <td className="meta">{d.area || "—"}</td>
                      <td className="meta">
                        {d.price_man != null
                          ? fmtYen(Number(d.price_man) * 10000)
                          : "—"}
                      </td>
                      <td className="meta" style={{ fontWeight: 600 }}>
                        {formatLandValuePct(grok)}
                      </td>
                      <td className="meta">{grokOneLine(grok)}</td>
                      <td>
                        <DealReviewActions
                          dealId={d.id}
                          status={d.status}
                          compactPursue
                          inProgress
                        />
                      </td>
                      <td>
                        <Link href={openDealHref(d.id)} className="btn">
                          開く
                        </Link>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        </div>
      ) : buyPushDeals.length === 0 ? (
        <div className="card" style={{ marginBottom: 16 }}>
          <header>
            <span className="lvl">Funnel</span>
            <strong>進行中・買い進め</strong>
          </header>
          <p className="meta" style={{ marginTop: 8 }}>
            まだ進行中・買付案件はありません。候補で仕分け→詳細問合せ→「内見にする」→「買付へ」の順が基本です。
          </p>
        </div>
      ) : null}

      <div
        id="deals-list"
        style={{
          display: "flex",
          flexWrap: "wrap",
          gap: 8,
          marginBottom: 16,
          scrollMarginTop: 12,
        }}
      >
        {TAB_LINKS.map((t) => {
          const on = tab === t.id;
          return (
            <Link
              key={t.id}
              href={tabHref(t.id)}
              className={on ? "btn" : undefined}
              style={
                on
                  ? undefined
                  : {
                      padding: "4px 10px",
                      border: "1px solid var(--border)",
                      borderRadius: 6,
                      textDecoration: "none",
                      fontSize: 13,
                    }
              }
            >
              {t.label}
            </Link>
          );
        })}
      </div>

      {tab === "candidates" ? (
        <div className="card" style={{ marginBottom: 16 }}>
          <header>
            <span className="lvl">候補</span>
            <strong>パイプライン・ステータス（Grok × Jarvis）</strong>
          </header>
          <div
            style={{
              display: "grid",
              gridTemplateColumns: "repeat(auto-fit, minmax(140px, 1fr))",
              gap: 8,
              marginTop: 10,
            }}
          >
            {[
              {
                label: "詳細調査済",
                value: detailedCount,
                hint: "Obsidian S3 → KURASHIFT（本線の内見検討）",
                href: "#detailed-investigated",
              },
              {
                label: "返信あり・S3待ち",
                value: hasReplyNoS3,
                hint: "仲介返信済だが詳細調査未反映",
              },
              {
                label: "Grok依頼中",
                value: awaitingGrok,
                hint: "inquiry=awaiting_grok（S3未着）",
              },
              {
                label: "仲介返信待ち",
                value: awaitingReply,
                hint: "第一問合せ後の返信待ち",
              },
              {
                label: "要返信",
                value: needReply,
                hint: "has_reply",
                href: "/realestate/deals?tab=candidates&inquiry=has_reply",
              },
              {
                label: "問合せ候補",
                value: inquiryReady,
                hint: "Tier1 ready",
                href: "/realestate/deals?tab=candidates&inquiry=ready",
              },
            ].map((c) => (
              <div
                key={c.label}
                style={{
                  border: "1px solid var(--border)",
                  borderRadius: 8,
                  padding: "8px 10px",
                  background: "var(--card-soft)",
                }}
              >
                <div className="meta" style={{ fontSize: "var(--deals-sub)" }}>
                  {c.label}
                </div>
                <div style={{ fontSize: 22, fontWeight: 700, lineHeight: 1.2 }}>
                  {c.href ? (
                    <Link href={c.href} style={{ textDecoration: "none" }}>
                      {c.value}
                    </Link>
                  ) : (
                    c.value
                  )}
                </div>
                <div className="meta" style={{ fontSize: "var(--deals-sub)", marginTop: 2 }}>
                  {c.hint}
                </div>
              </div>
            ))}
          </div>
          <p className="meta" style={{ marginTop: 10 }}>
            参考: status=内見 {viewingCount}
            （メールスコア自動昇格含む・詳細調査済とは別） · Grok未調査ラベル{" "}
            {grokPending} · 第一問合せ未送 {inquiryNone}
            {tier2Summary.enabled && tier2Count > 0 ? (
              <>
                {" "}
                ·{" "}
                <Link href="/realestate/deals/tier2">
                  送信待ち Tier2（{tier2Count}件）
                </Link>
              </>
            ) : null}
            {tier2Summary.enabled ? (
              <span className="meta">
                {" "}
                · 本日送信 {tier2Summary.sent_today}/{tier2Summary.daily_cap}
              </span>
            ) : null}
          </p>
          <p className="meta" style={{ marginTop: 6 }}>
            Jarvis pick_sync:{" "}
            {pickSyncAt ? formatJstDateTime(pickSyncAt) : "未記録"}
            {pickSyncMatched != null ? ` · マッチ ${pickSyncMatched}件` : null}
            {pickSyncNewest ? ` · 最新S3 ${pickSyncNewest}` : null}
            {" · "}
            増えないときは Grok が ☆Real_Estate_Pick に *_S3.md を書いていないことが多いです（同期自体は15分ごと）。
          </p>
        </div>
      ) : null}

      <div className="card">
        <header>
          <span className="lvl">Jobs</span>
          <strong>候補の更新（Mac 常駐）</strong>
        </header>
        <p style={{ marginTop: 10, display: "flex", flexWrap: "wrap", gap: 8 }}>
          <EnqueueJobButton
            jobType="re_mail_match"
            title="物件メール候補を取り込む"
            label="メール候補を更新"
            payload={{ apply: true, days: 120, limit: 40 }}
          />
          <EnqueueJobButton
            jobType="re_deal_advice"
            title="案件にQ&A助言を付与"
            label="助言を更新"
            payload={{ apply: true }}
          />
          <EnqueueJobButton
            jobType="re_deal_inquiry_poll"
            title="第一問い合わせの返信を取込"
            label="返信取込"
            payload={{}}
          />
        </p>
      </div>

      {tab === "all" ? (
        <div className="card">
          <header>
            <span className="lvl">Funnel</span>
            <strong>件数</strong>
          </header>
          <p className="meta" style={{ marginTop: 8 }}>
            {FUNNEL.map((s) => (
              <span key={s} style={{ marginRight: 12 }}>
                {DEAL_STATUS_LABEL[s]} <strong>{counts[s] || 0}</strong>
              </span>
            ))}
            <span style={{ marginRight: 12 }}>
              見送り <strong>{counts.passed || 0}</strong>
            </span>
          </p>
        </div>
      ) : null}

      {tab === "all" ? (
        <>
          <div className="card">
            <header>
              <span className="lvl">Focus</span>
              <strong>今狙う条件（要約）</strong>
            </header>
            <ul className="meta" style={{ paddingLeft: 18, marginTop: 8 }}>
              {criteriaLines.length === 0 ? (
                <li>条件未取込</li>
              ) : (
                criteriaLines.slice(0, 6).map((c, i) => (
                  <li key={`${c.sort_order}-${i}`}>{c.raw_text}</li>
                ))
              )}
            </ul>
          </div>
          <div className="card">
            <header>
              <span className="lvl">運営経緯</span>
              <strong>809 ヒット（直近）</strong>
            </header>
            <ul className="meta" style={{ paddingLeft: 18, marginTop: 8 }}>
              {(ops || []).length === 0 ? (
                <li>まだ無し</li>
              ) : (
                (ops || []).map((e, i) => (
                  <li key={i}>
                    {(e.occurred_at || "").slice(0, 10)} · {e.subject}
                  </li>
                ))
              )}
            </ul>
          </div>
        </>
      ) : null}

      <DealsListTable
        variant={slimTable ? "slim" : "full"}
        rows={listRows}
        dedupeHiddenCount={dedupeHiddenCount}
      />

      </div>

      <Suspense fallback={null}>
        <DealsDrawerHost dealId={highlightDeal || null} hoshitori={hoshitoriRow} numbers={highlightDeal ? numberView(highlightDeal) : null} />
      </Suspense>
    </Shell>
  );
}
