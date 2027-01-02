import Shell from "@/components/Shell";
import Icon from "@/components/Icon";
import HomeUrgentCard, { type UrgentItem } from "@/components/HomeUrgentCard";
import EnqueueJobButton from "@/components/EnqueueJobButton";
import JobFailBanner from "@/components/JobFailBanner";
import { loadPortfolioSnapshots, staleSummary, valueBasis, type PortfolioSnapRow } from "@/lib/portfolioSnapshots";
import { createClient } from "@/lib/supabase/server";
import { fmtYen, fmtYenSigned } from "@/lib/format";
import { fetchAllPages } from "@/lib/fetchAllPages";
import {
  composeLifeplanBoard,
  type BoardBudgetRow,
  type BoardTxn,
} from "@/lib/lifeplanBoard";
import { composeReSteadyBoard } from "@/lib/reSteadyCf";
import type { PropertyUnitRow } from "@/lib/roiAssets";
import {
  annualNoticeCopy,
  isAnnualLifeplanWindow,
} from "@/lib/lifeplanNotices";
import {
  mqMonthCloseNotice,
  parseMqAutoRefresh,
  parseMqMonthCloseAck,
  previousCalendarMonth,
} from "@/lib/mqMonthCloseNotice";
import MqMonthCloseNoticeCard from "@/components/MqMonthCloseNoticeCard";
import { fmtRatePct, loadLiabilityRates } from "@/lib/liabilityRates";
import { liquidityStamp, loadLiquidityLatest, summarizeLiquidity, summaryNote } from "@/lib/liquidityLatest";
import {
  computeNextAction,
  countStalledQueued,
  failedSources,
  parseCardDebitWatch,
  parseWeeklySummary,
} from "@/lib/nextAction";
import {
  pickSendingStuckDeals,
  pickUnackedFailedInquiryJobs,
  USER_VISIBLE_FAIL_JOB_TYPES,
} from "@/lib/jobFailVisibility";
import {
  corporateCycle,
  personalCycle,
} from "@/lib/taxCycle";
import {
  completeMonthsElapsed,
  tokyoYmd,
} from "@/lib/reFinanceYtd";

export const dynamic = "force-dynamic";

function mondayOfIsoDate(d = new Date()): string {
  // Asia/Tokyo の暦日で月曜週初を返す
  const parts = new Intl.DateTimeFormat("en-CA", {
    timeZone: "Asia/Tokyo",
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
  }).formatToParts(d);
  const y = Number(parts.find((p) => p.type === "year")?.value);
  const m = Number(parts.find((p) => p.type === "month")?.value);
  const day = Number(parts.find((p) => p.type === "day")?.value);
  const local = new Date(Date.UTC(y, m - 1, day));
  const dow = (local.getUTCDay() + 6) % 7;
  local.setUTCDate(local.getUTCDate() - dow);
  return local.toISOString().slice(0, 10);
}

export default async function HomePage() {
  const supabase = await createClient();
  const {
    data: { user },
  } = await supabase.auth.getUser();

  const weekStart = mondayOfIsoDate();
  const personal = personalCycle();
  const corporate = corporateCycle();
  const { year: tokyoYear, month: tokyoMonth } = tokyoYmd();

  // 途中までの行で差を出すと「余裕」に見えるので、読めない時は計画も実績も出さない
  let boardUnread = false;
  const boardReadFailed = () => {
    boardUnread = true;
    return [];
  };

  const [
    { data: accounts },
    snaps,
    { data: themes },
    { data: consults },
    { data: annualDone },
    { data: planSnaps },
    { data: cashflow },
    liqLatest,
    { data: moneyOps },
    { data: syncMeta },
    { data: queuedJobs },
    { data: taxCase },
    { count: corporateEvidenceCount },
    { data: canonicalVersion },
    budgetRows,
    financeTxns,
    { data: reTxns },
    { data: unitRows },
    { data: dealStatuses },
    { data: buyPlanCanon },
    { data: inquiryFailJobs },
    { data: sendingDeals },
  ] = await Promise.all([
    supabase
      .from("portfolio_accounts")
      .select("id, name, kind")
      .eq("active", true),
    loadPortfolioSnapshots(supabase, 80),
    supabase
      .from("kurashift_themes")
      .select(
        "id, title, hypothesis, amount_jpy, funding_path, status, created_at"
      )
      .in("status", ["draft", "consulting", "approved", "executing"])
      .order("created_at", { ascending: false })
      .limit(8),
    supabase
      .from("kurashift_consultations")
      .select("id, title, lane, status, created_at")
      .eq("status", "open")
      .order("created_at", { ascending: false })
      .limit(5),
    supabase
      .from("kurashift_jobs")
      .select("id")
      .eq("job_type", "lifeplan_push_zaim")
      .eq("status", "succeeded")
      .gte("finished_at", `${tokyoYear}-01-01`)
      .limit(1),
    supabase
      .from("kurashift_plan_snapshots")
      .select("label, fiscal_year, snapshot_at, metrics")
      .order("snapshot_at", { ascending: false })
      .limit(1),
    supabase
      .from("cashflow_week_summaries")
      .select(
        "week_start, income_jpy, expense_jpy, credit_spend_jpy, note, source"
      )
      .eq("week_start", weekStart)
      .maybeSingle(),
    loadLiquidityLatest(supabase),
    supabase
      .from("kurashift_money_ops")
      .select("id, title, kind, amount_jpy, status, from_account, to_account")
      .in("status", ["draft", "consulting", "approved", "executing"])
      .order("created_at", { ascending: false })
      .limit(5),
    supabase
      .from("sync_meta")
      .select("key, value, updated_at")
      .in("key", [
        "portfolio_weekly_at",
        "portfolio_weekly_summary",
        "card_debit_watch_summary",
        "mq_month_close",
        "mq_monthly_refresh",
        "stock_watch_summary",
      ]),
    supabase
      .from("kurashift_jobs")
      .select("id, job_type, status, created_at")
      .eq("status", "queued")
      .order("created_at", { ascending: true })
      .limit(20),
    supabase
      .from("kurashift_tax_cases")
      .select("id, status, fiscal_year")
      .eq("scope", "personal")
      .eq("fiscal_year", personal.year)
      .maybeSingle(),
    supabase
      .from("kurashift_tax_evidence")
      .select("id", { count: "exact", head: true })
      .eq("scope", "corporate")
      .eq("fiscal_year", corporate.year),
    supabase
      .from("kurashift_lifeplan_versions")
      .select("id, label")
      .eq("is_canonical", true)
      .maybeSingle(),
    // 計画は全部の版の分、支出の明細は1年で数千行ある。1回の読み取りは1000行で切れるので全件読む
    fetchAllPages<BoardBudgetRow>((from, to) =>
      supabase
        .from("kurashift_lifeplan_budget_rows")
        .select(
          "version_id, plan_year, month, numbers_category, category_key, amount_yen"
        )
        .eq("plan_year", tokyoYear)
        .order("id")
        .range(from, to)
    ).catch(boardReadFailed),
    fetchAllPages<BoardTxn>((from, to) =>
      supabase
        .from("kurashift_finance_transactions")
        .select("category, txn_date, expense_jpy")
        .eq("fiscal_year", tokyoYear)
        .gt("expense_jpy", 0)
        .order("id")
        .range(from, to)
    ).catch(boardReadFailed),
    supabase
      .from("kurashift_finance_transactions")
        .select("category, subcategory, txn_date, income_jpy, expense_jpy, to_account")
      .eq("fiscal_year", tokyoYear)
      .or("category.ilike.%19%,category.ilike.%賃貸%,category.ilike.%家賃%")
      .limit(2500),
    supabase
      .from("property_units")
      .select("property_id, property_name, room, status, rent, note, payload"),
    supabase.from("kurashift_re_deals").select("status"),
    supabase
      .from("kurashift_buy_plan_versions")
      .select("id")
      .eq("is_canonical", true)
      .maybeSingle(),
    supabase
      .from("kurashift_jobs")
      .select("id, job_type, status, error_text, created_at, payload, result")
      .in("job_type", [...USER_VISIBLE_FAIL_JOB_TYPES])
      .order("created_at", { ascending: false })
      .limit(80),
    supabase
      .from("kurashift_re_deals")
      .select("id, title, inquiry_status, updated_at, summary_json")
      .eq("inquiry_status", "sending")
      .limit(40),
  ]);

  const dealIdsForBanner = new Set<string>();
  for (const d of sendingDeals ?? []) dealIdsForBanner.add(d.id);
  for (const j of inquiryFailJobs ?? []) {
    const p =
      j.payload && typeof j.payload === "object"
        ? (j.payload as Record<string, unknown>)
        : {};
    const r =
      j.result && typeof j.result === "object"
        ? (j.result as Record<string, unknown>)
        : {};
    const did =
      (typeof p.deal_id === "string" && p.deal_id) ||
      (typeof r.deal_id === "string" && r.deal_id) ||
      "";
    if (did) dealIdsForBanner.add(did);
  }
  const dealTitleById = new Map<string, string>();
  if (dealIdsForBanner.size > 0) {
    const { data: titleRows } = await supabase
      .from("kurashift_re_deals")
      .select("id, title")
      .in("id", [...dealIdsForBanner].slice(0, 80));
    for (const r of titleRows ?? []) {
      dealTitleById.set(r.id, r.title || r.id.slice(0, 8));
    }
  }
  const failBannerItems = pickUnackedFailedInquiryJobs(
    inquiryFailJobs ?? [],
    dealTitleById
  );
  const sendingStuckItems = pickSendingStuckDeals(sendingDeals ?? []);

  const metaMap = new Map((syncMeta ?? []).map((r) => [r.key, r]));
  const weeklySummary = parseWeeklySummary(
    metaMap.get("portfolio_weekly_summary")?.value ?? null
  );
  const cardDebit = parseCardDebitWatch(
    metaMap.get("card_debit_watch_summary")?.value ?? null
  );
  let stockWatchSignals: number | null = null;
  try {
    const sw = JSON.parse(
      metaMap.get("stock_watch_summary")?.value || "null"
    ) as { signals?: number } | null;
    if (sw && typeof sw.signals === "number") stockWatchSignals = sw.signals;
  } catch {
    stockWatchSignals = null;
  }
  const weeklyAt = metaMap.get("portfolio_weekly_at")?.value ?? null;

  let mqAck: Record<string, string> = {};
  const mqRaw = metaMap.get("mq_month_close")?.value ?? null;
  if (mqRaw) {
    try {
      const parsed =
        typeof mqRaw === "string" ? JSON.parse(mqRaw) : mqRaw;
      mqAck = parseMqMonthCloseAck(parsed);
    } catch {
      mqAck = {};
    }
  }
  let mqAutoRefresh = null as ReturnType<typeof parseMqAutoRefresh>;
  const mqRefreshRaw = metaMap.get("mq_monthly_refresh")?.value ?? null;
  if (mqRefreshRaw) {
    try {
      const parsed =
        typeof mqRefreshRaw === "string"
          ? JSON.parse(mqRefreshRaw)
          : mqRefreshRaw;
      mqAutoRefresh = parseMqAutoRefresh(parsed);
    } catch {
      mqAutoRefresh = null;
    }
  }
  const mqTarget = previousCalendarMonth();
  const { count: mqFactCount } = await supabase
    .from("kurashift_mq_period_facts")
    .select("id", { count: "exact", head: true })
    .eq("scenario_kind", "actual")
    .gte("period_month", `${mqTarget}-01`)
    .lt(
      "period_month",
      (() => {
        const [y, m] = mqTarget.split("-").map(Number);
        const n = new Date(Date.UTC(y, m, 1));
        return `${n.getUTCFullYear()}-${String(n.getUTCMonth() + 1).padStart(2, "0")}-01`;
      })()
    );
  const mqNotice = mqMonthCloseNotice({
    acked: mqAck,
    hasFacts: (mqFactCount ?? 0) > 0,
    autoRefresh: mqAutoRefresh,
  });

  const fails = failedSources(weeklySummary);
  const stalled = countStalledQueued(queuedJobs ?? []);
  const personalCsvReady = Boolean(
    taxCase &&
      (taxCase.status === "csv_ready" ||
        taxCase.status === "registered" ||
        taxCase.status === "closed")
  );
  const corporateIngested = (corporateEvidenceCount ?? 0) > 0;
  const next = computeNextAction({
    summary: weeklySummary,
    themes: (themes ?? []).map((t) => ({
      id: t.id,
      status: t.status,
      title: t.title,
    })),
    stalledQueued: stalled,
    annualWindow: isAnnualLifeplanWindow(),
    annualDone: (annualDone?.length ?? 0) > 0,
    personalTaxAlert: personal.window && !personalCsvReady,
    corporateTaxAlert: corporate.window && !corporateIngested,
    dealFunnel: {
      info: (dealStatuses ?? []).filter((d) => d.status === "info").length,
      viewing: (dealStatuses ?? []).filter((d) => d.status === "viewing").length,
    },
    buyPlanMissing: !buyPlanCanon?.id,
    cardDebit,
    stockWatchSignals,
  });
  const partialWarn = weeklySummary?.last_full_ok === false;

  const nameById = new Map((accounts ?? []).map((a) => [a.id, a.name]));
  const kindById = new Map((accounts ?? []).map((a) => [a.id, a.kind]));
  const latestByAccount = new Map<
    string,
    { as_of: string; value_jpy: number; source: string | null }
  >();
  const latestRows: PortfolioSnapRow[] = [];
  for (const row of snaps) {
    if (!latestByAccount.has(row.account_id)) {
      latestRows.push(row);
      latestByAccount.set(row.account_id, {
        as_of: row.as_of,
        value_jpy: Number(row.value_jpy),
        source: row.source,
      });
    }
  }

  const isLoanAccount = (id: string) =>
    id.includes("policy_loan") ||
    (kindById.get(id) || "").includes("loan");

  const weeklySourceById = weeklySummary?.sources ?? {};
  const assetAccountIds = (accounts ?? [])
    .map((a) => a.id)
    .filter((id) => !isLoanAccount(id));
  const basisById = new Map(latestRows.map((r) => [r.account_id, valueBasis(r).text]));
  // 口座マスタを正にし、スナップが無い口座も一覧に出す（合計は取得済みのみ）
  const assetRows = assetAccountIds
    .map((id) => {
      const snap = latestByAccount.get(id);
      return {
        id,
        name: nameById.get(id) || id,
        basisText: basisById.get(id) ?? null,
        value_jpy: snap?.value_jpy ?? null,
        source: snap?.source ?? null,
        weeklyStatus: weeklySourceById[id]?.status ?? null,
      };
    })
    .sort((a, b) => (b.value_jpy ?? -1) - (a.value_jpy ?? -1));
  const total = assetRows.reduce((s, r) => s + (r.value_jpy ?? 0), 0);
  const assetStaleNote = staleSummary(latestRows.filter((r) => assetAccountIds.includes(r.account_id)));
  const assetKnownCount = assetRows.filter((r) => r.value_jpy != null).length;

  const loanRows = [...latestByAccount.entries()]
    .filter(([id]) => isLoanAccount(id))
    .map(([id, v]) => ({
      id,
      name: nameById.get(id) || id,
      ...v,
    }))
    .sort((a, b) => b.value_jpy - a.value_jpy);
  const loanTotal = loanRows.reduce((s, r) => s + r.value_jpy, 0);
  const liabilityRates = loadLiabilityRates();
  const activeLoanRates = loanRows
    .filter((r) => r.value_jpy > 0)
    .map((r) => {
      const rate = liabilityRates.insurance[r.id];
      return `${r.name}: ${fmtRatePct(rate?.rate_pct ?? null)}`;
    });

  // 口座ごとの最新1行は view（liquidity_latest）から。view が無い間は従来の読み方（古さ・未決の表示は出ない）
  const bankRows = liqLatest.rows
    .filter((a) => (a.kind === "bank" || a.kind === "cash") && a.balance_jpy != null)
    .sort((a, b) => (b.balance_jpy ?? 0) - (a.balance_jpy ?? 0));
  const liqSummary = summarizeLiquidity(bankRows);
  const bankTotal = liqSummary.totalJpy;
  const bankNote = summaryNote(liqSummary, liqLatest.fromView);

  const notice = annualNoticeCopy();
  const showAnnualNotice =
    isAnnualLifeplanWindow() && !(annualDone && annualDone.length > 0);

  const actionable = (themes ?? []).filter((t) =>
    ["draft", "consulting", "approved"].includes(t.status)
  );

  const plan = planSnaps?.[0];
  const planLabel = plan
    ? `${plan.label}${plan.fiscal_year ? ` (${plan.fiscal_year})` : ""}`
    : "未整備";
  const CF_GOAL_MONTH = 500_000;
  const canonId = canonicalVersion?.id;
  const canonicalBudget = budgetRows.filter((r) =>
    canonId ? r.version_id === canonId : false
  );
  const lifeplanBoard = composeLifeplanBoard(
    boardUnread ? [] : canonicalBudget,
    boardUnread ? [] : financeTxns,
    tokyoYear,
    tokyoMonth
  );
  const reBoard = composeReSteadyBoard(
    reTxns ?? [],
    (unitRows ?? []) as PropertyUnitRow[],
    tokyoYear,
    completeMonthsElapsed()
  );


  // ---- 画面の並べ替え用（取得処理は変えない）----
  const urgentItems: UrgentItem[] = [];
  if (personal.window && !personalCsvReady) {
    urgentItems.push({
      key: "tax-personal",
      title: `個人の確定申告（${personal.label}）`,
      detail: personal.windowLabel,
      href: "/tax",
    });
  }
  if (corporate.window && !corporateIngested) {
    urgentItems.push({
      key: "tax-corporate",
      title: `法人の確定申告（${corporate.label}）`,
      detail: corporate.windowLabel,
      href: "/tax",
    });
  }
  if (showAnnualNotice) {
    urgentItems.push({
      key: "annual",
      title: notice.title,
      detail: notice.body,
      href: "/lifeplan?mode=annual",
    });
  }
  if (mqNotice.show) {
    urgentItems.push({
      key: "mq-close",
      title: mqNotice.title,
      detail: mqNotice.body,
      href: mqNotice.href,
    });
  }

  type ActionItem = {
    key: string;
    tag: string;
    title: string;
    detail?: string;
    href: string;
    warn?: boolean;
  };
  const actionItems: ActionItem[] = [];
  if (next.href !== "/") {
    actionItems.push({
      key: "next",
      tag: next.level === "warn" ? "要確認" : "いまやること",
      title: next.label,
      href: next.href,
      warn: next.level === "warn",
    });
  }
  if (fails.length > 0) {
    actionItems.push({
      key: "weekly-fail",
      tag: "要確認",
      title: `週次の取得に失敗 ${fails.length}件`,
      detail: fails.map((f) => f.label).slice(0, 3).join("・"),
      href: "/jobs",
      warn: true,
    });
  }
  if (stalled > 0) {
    actionItems.push({
      key: "stalled",
      tag: "要確認",
      title: `キュー滞留 ${stalled}件（30分超）`,
      href: "/jobs",
      warn: true,
    });
  }
  for (const t of actionable) {
    actionItems.push({
      key: `theme-${t.id}`,
      tag: "テーマ",
      title: t.title,
      detail:
        t.status === "consulting"
          ? "相談の内容確認 → 承認"
          : t.status === "draft"
            ? "相談中へ進める"
            : "完走アシスト",
      href: `/themes/${t.id}`,
    });
  }
  for (const o of moneyOps ?? []) {
    actionItems.push({
      key: `op-${o.id}`,
      tag: "資金移動",
      title: o.title,
      detail: o.amount_jpy != null ? fmtYen(Number(o.amount_jpy)) : undefined,
      href: "/money-ops",
    });
  }
  if ((consults?.length ?? 0) > 0) {
    actionItems.push({
      key: "consults",
      tag: "相談",
      title: `開いている相談 ${consults!.length}件`,
      href: "/consultations",
    });
  }
  const ACTION_SHOWN = 3;
  const actionHead = actionItems.slice(0, ACTION_SHOWN);
  const actionRest = actionItems.slice(ACTION_SHOWN);
  const renderAction = (it: ActionItem) => (
    <li key={it.key}>
      <a
        href={it.href}
        className={`hq-item hq-tap${it.warn ? " is-warn" : ""}`}
      >
        <span className="lvl">{it.tag}</span>
        <span className="hq-item-main">
          <strong>{it.title}</strong>
          {it.detail ? <span className="meta">{it.detail}</span> : null}
        </span>
        <span aria-hidden>›</span>
      </a>
    </li>
  );
  const paceLabel =
    lifeplanBoard.gapYtd == null
      ? null
      : lifeplanBoard.gapYtd > 0
        ? `ペース悪い ${fmtYenSigned(lifeplanBoard.gapYtd)}`
        : lifeplanBoard.gapYtd < 0
          ? `ペース良い ${fmtYenSigned(lifeplanBoard.gapYtd)}`
          : "計画どおり";

  return (
    <Shell active="/" email={user?.email ?? null}>
      <p className="page-kicker">HOME · HQ</p>
      <h1 className="hq-title">今週の暮らしと資産</h1>
      <p className="sub">
        締切 → 今月の要対応 → 資産の現在地。残りは「その他」を開いて。
      </p>

      <HomeUrgentCard items={urgentItems} />

      <section className="hq-band card" aria-label="今月の要対応">
        <div className="hq-band-head">
          <h2 className="hq-band-title">今月の要対応</h2>
          <p className="hq-band-sub">
            {actionItems.length > 0 ? `残り ${actionItems.length}件` : "なし"}
          </p>
        </div>
        <JobFailBanner failed={failBannerItems} sendingStuck={sendingStuckItems} />
        {actionItems.length === 0 ? (
          <p className="meta" style={{ margin: 0 }}>
            いま手を動かす案件はありません。
          </p>
        ) : (
          <ul className="hq-list">{actionHead.map(renderAction)}</ul>
        )}
        {actionRest.length > 0 ? (
          <details className="hq-all">
            <summary>すべて見る（{actionItems.length}件）</summary>
            <ul className="hq-list">{actionRest.map(renderAction)}</ul>
          </details>
        ) : null}
        {mqNotice.show ? (
          <details className="hq-all">
            <summary>月次まとめの確認（確認済みにする）</summary>
            <MqMonthCloseNoticeCard
              title={mqNotice.title}
              body={mqNotice.body}
              href={mqNotice.href}
              cashflowHref={mqNotice.cashflowHref}
              targetMonth={mqNotice.targetMonth}
              statusLabel={mqNotice.statusLabel}
            />
          </details>
        ) : null}
      </section>

      <section className="hq-band card" aria-label="資産の現在地">
        <div className="hq-band-head">
          <h2 className="hq-band-title">資産の現在地</h2>
          <a className="home-more hq-tap" href="/portfolio">
            資産の詳細 →
          </a>
        </div>
        <dl className="hq-board" style={{ marginTop: 0 }}>
          <div className="hq-board-row actual">
            <dt>
              資産合計（{assetKnownCount}/{assetRows.length}口座）
              {partialWarn ? " ⚠️一部未取得の可能性" : ""}
              {assetStaleNote ? ` ⚠️${assetStaleNote}` : ""}
            </dt>
            <dd>{fmtYen(total)}</dd>
          </div>
          <div className="hq-board-row">
            <dt>銀行・現金</dt>
            <dd>{fmtYen(bankTotal)}</dd>
          </div>
          <div className="hq-board-row">
            <dt>保険借入（負債・合計外）</dt>
            <dd>{fmtYen(loanTotal)}</dd>
          </div>
          {paceLabel ? (
            <div
              className={
                "hq-board-row" +
                (lifeplanBoard.gapYtd! > 0
                  ? " gap over"
                  : lifeplanBoard.gapYtd! < 0
                    ? " gap under"
                    : "")
              }
            >
              <dt>今年の家計（{lifeplanBoard.throughLabel}）</dt>
              <dd>{paceLabel}</dd>
            </div>
          ) : null}
          {reBoard.steadyCfMonth != null ? (
            <div className="hq-board-row">
              <dt>事業 定常CF</dt>
              <dd>{fmtYen(Math.round(reBoard.steadyCfMonth))}/月</dd>
            </div>
          ) : null}
        </dl>
        <p className="hq-links">
          <a className="hq-tap" href="/household-bs">家計B/S</a>
          <a className="hq-tap" href="/lifeplan">ライフプラン</a>
          <a className="hq-tap" href="/realestate">不動産賃貸</a>
          <a className="hq-tap" href="/tax">確定申告</a>
        </p>
        <details className="hq-all">
          <summary>3本の柱を開く（①資産 ②計画・実績 ③事業）</summary>
          <div className="grid" style={{ marginTop: 10 }}>
        <article className="card hq-pillar">
          <header>
            <span className="lvl">① 資産運用</span>
            <strong>{fmtYen(total)}</strong>
          </header>
          <p className="meta">
            合計 {fmtYen(total)} · 取得済み {assetKnownCount}/{assetRows.length}口座
            （契約者貸付は含めない）
            {partialWarn ? " · ⚠️ 一部未取得の可能性" : ""}
          </p>
          <ul className="meta" style={{ margin: "8px 0 0", paddingLeft: 18 }}>
            {assetRows.slice(0, 6).map((r) => (
              <li key={r.id}>
                {r.name}:{" "}
                {r.value_jpy != null ? fmtYen(r.value_jpy) : "未取得"}
              </li>
            ))}
            {assetRows.length > 6 ? (
              <li className="meta">ほか {assetRows.length - 6} 口座 → 下の一覧</li>
            ) : null}
          </ul>
          <p className="meta" style={{ marginTop: 8 }}>
            保険借入合計 {fmtYen(loanTotal)}
            {loanTotal > 0 ? "（頭金枠の把握用・負債）" : ""}
            {" · "}
            <a href="/household-bs">家計B/S（4象限）→</a>
          </p>
          {activeLoanRates.length > 0 ? (
            <p className="meta">
              貸付利率: {activeLoanRates.join(" / ")}
              {" · "}
              <a href="/portfolio">詳細 →</a>
            </p>
          ) : null}
          <a href="/portfolio">資産の詳細 →</a>
        </article>
        <article className="card hq-pillar">
          <header>
            <span className="lvl">② 計画・実績</span>
            <strong
              className={
                lifeplanBoard.gapYtd == null
                  ? undefined
                  : lifeplanBoard.gapYtd > 0
                    ? "hq-pace over"
                    : lifeplanBoard.gapYtd < 0
                      ? "hq-pace under"
                      : undefined
              }
            >
              {lifeplanBoard.gapYtd != null
                ? lifeplanBoard.gapYtd > 0
                  ? `ペース悪い ${fmtYenSigned(lifeplanBoard.gapYtd)}`
                  : lifeplanBoard.gapYtd < 0
                    ? `ペース良い ${fmtYenSigned(lifeplanBoard.gapYtd)}`
                    : `差 ${fmtYenSigned(lifeplanBoard.gapYtd)}`
                : lifeplanBoard.planAnnual > 0
                  ? `${lifeplanBoard.year}年 計画`
                  : planLabel}
            </strong>
          </header>
          {lifeplanBoard.planAnnual > 0 ? (
            <dl className="hq-board">
              <div className="hq-board-row plan">
                <dt>{lifeplanBoard.year}年 年間計画</dt>
                <dd>{fmtYen(lifeplanBoard.planAnnual)}</dd>
              </div>
              <div className="hq-board-row plan">
                <dt>{lifeplanBoard.throughLabel} 計画</dt>
                <dd>{fmtYen(lifeplanBoard.planYtd)}</dd>
              </div>
              <div className="hq-board-row actual">
                <dt>
                  {lifeplanBoard.actualThroughLabel ??
                    `${lifeplanBoard.throughLabel} 実績`}
                </dt>
                <dd>{fmtYen(lifeplanBoard.actualYtd)}</dd>
              </div>
              <div
                className={
                  "hq-board-row gap" +
                  (lifeplanBoard.gapYtd == null
                    ? ""
                    : lifeplanBoard.gapYtd > 0
                      ? " over"
                      : lifeplanBoard.gapYtd < 0
                        ? " under"
                        : "")
                }
              >
                <dt>
                  {lifeplanBoard.throughLabel} の差
                  {lifeplanBoard.gapYtd != null && lifeplanBoard.gapYtd > 0
                    ? "（使いすぎ・ペース悪い）"
                    : lifeplanBoard.gapYtd != null && lifeplanBoard.gapYtd < 0
                      ? "（余裕・ペース良い）"
                      : lifeplanBoard.gapYtd === 0
                        ? "（計画どおり）"
                        : ""}
                </dt>
                <dd>{fmtYenSigned(lifeplanBoard.gapYtd)}</dd>
              </div>
            </dl>
          ) : (
            <p className="meta">
              {boardUnread
                ? "計画か実績を読めませんでした。再読み込みしてください"
                : plan?.snapshot_at
                ? `直近プラン snap ${plan.snapshot_at}`
                : "ライフプラン正本の月別予算が未取込です"}
            </p>
          )}
          <p className="meta">
            差＝実績−計画。＋は使いすぎ（赤）、−は余裕（緑）。家計支出（表1）。不動産19系は③
            {canonicalVersion?.label ? ` · ${canonicalVersion.label}` : ""}
          </p>
          <a href="/lifeplan">ライフプラン →</a>
          {" · "}
          <a href="/tax">確定申告 →</a>
        </article>
        <article className="card hq-pillar">
          <header>
            <span className="lvl">③ 事業</span>
            <strong>
              {reBoard.steadyCfMonth != null
                ? `定常 ${fmtYen(Math.round(reBoard.steadyCfMonth))}/月`
                : "レーン"}
            </strong>
          </header>
          <dl className="hq-board">
            <div className="hq-board-row plan">
              <dt>想定CF（満室・家賃−返済）</dt>
              <dd>{fmtYen(Math.round(reBoard.assumedCfMonth))}/月</dd>
            </div>
            <div className="hq-board-row actual">
              <dt>実CF（定常・{reBoard.throughLabel}）</dt>
              <dd>
                {reBoard.steadyCfMonth != null
                  ? `${fmtYen(Math.round(reBoard.steadyCfMonth))}/月`
                  : "—"}
              </dd>
            </div>
            <div className="hq-board-row">
              <dt>家賃の差（想定−実）</dt>
              <dd>
                {reBoard.rentGapMonth != null
                  ? fmtYenSigned(Math.round(reBoard.rentGapMonth))
                  : "—"}
              </dd>
            </div>
            <div
              className={
                "hq-board-row gap" +
                (reBoard.coverShortfall != null && reBoard.coverShortfall > 0
                  ? " over"
                  : " under")
              }
            >
              <dt>
                特別支出のカバー
                {reBoard.coverRatio != null
                  ? `（年換算÷特別 ${Math.round(reBoard.coverRatio * 100)}%）`
                  : ""}
              </dt>
              <dd>
                {reBoard.coverShortfall == null
                  ? "—"
                  : reBoard.coverShortfall <= 0
                    ? "賄える"
                    : `不足 ${fmtYen(Math.round(reBoard.coverShortfall))}`}
              </dd>
            </div>
          </dl>
          <p className="meta">
            目標 月50万 · 想定ギャップ{" "}
            {fmtYen(Math.round(CF_GOAL_MONTH - reBoard.assumedCfMonth))}
            {reBoard.liveTotal > 0
              ? ` · 現況 ${reBoard.liveOccupied}/${reBoard.liveTotal}戸`
              : ""}
            {reBoard.accountingCfMonth != null
              ? ` · 会計生 ${fmtYen(Math.round(reBoard.accountingCfMonth))}/月（取得税・固都税・修繕込み）`
              : ""}
          </p>
          {reBoard.rentByBank.length > 0 ? (
            <p className="meta" style={{ marginTop: 6 }}>
              実家賃の入金（19.1・{reBoard.throughLabel}）:{" "}
              {reBoard.rentByBank
                .map((b) => `${b.label} ${fmtYen(Math.round(b.yen))}`)
                .join(" / ")}
              。LEAF は京都と PayPay の併用。
            </p>
          ) : null}
          <p className="meta">
            <a href="/realestate">不動産賃貸 →</a>
            {" · "}
            <a href="/mq">MQ会計評価 →</a>
            {" · "}
            <a href="/realestate/deals">買い進め →</a>
            {" · "}
            <a href="/roi">ROI →</a>
          </p>
        </article>
        <article className="card">
          <header>
            <span className="lvl">進行中</span>
            <strong>
              {(themes?.length ?? 0) + (moneyOps?.length ?? 0)}
            </strong>
          </header>
          <p className="meta">
            テーマ {themes?.length ?? 0} · 資金移動 {moneyOps?.length ?? 0} ·
            相談 {consults?.length ?? 0}
          </p>
          <a href="/themes">テーマ →</a>
          {" · "}
          <a href="/money-ops">資金移動 →</a>
        </article>
          </div>
        </details>
      </section>

      <details className="hq-rest">
        <summary>その他（データの鮮度・週次・テーマ表・口座一覧）</summary>

      <details className="card hq-fresh">
        <summary>
          <span className="lvl">データの鮮度</span>
          <strong>
            {weeklyAt
              ? `最終週次メタ ${weeklyAt}`
              : "週次メタ未取得（Mac 週次後に表示）"}
          </strong>
          <span className={`hq-fresh-state${fails.length > 0 ? " is-bad" : ""}`}>
            {fails.length > 0 ? `⚠ 失敗 ${fails.length}` : "✓ エラーなし"}
          </span>
        </summary>
        <p className="meta" style={{ marginTop: 6 }}>
          week={weeklySummary?.iso_week ?? "—"} · ok=
          {weeklySummary?.ok ?? "—"} · error={weeklySummary?.error ?? "—"} ·
          last_full_ok=
          {weeklySummary?.last_full_ok == null
            ? "—"
            : weeklySummary.last_full_ok
              ? "true"
              : "false"}
        </p>
        {fails.length > 0 ? (
          <ul className="meta" style={{ marginTop: 8, paddingLeft: 18 }}>
            {fails.map((f) => (
              <li key={f.id}>
                ⚠️ {f.label}
                {f.reason ? ` — ${f.reason}` : ""}
                {f.id === "bloomo_zaim" ? (
                  <>
                    {" "}
                    · 評価取得とは別工程（財務の差分登録）。手動ケア不要・週次が口座名を自動再試行します
                  </>
                ) : null}
              </li>
            ))}
          </ul>
        ) : (
          <p className="meta" style={{ marginTop: 8 }}>
            ✅ ソース別エラーなし（または未報告）
          </p>
        )}
        {stalled > 0 ? (
          <p className="meta" style={{ marginTop: 6 }}>
            ⚠️ キュー滞留 {stalled} 件（30分超）→ <a href="/jobs">ジョブ</a>
          </p>
        ) : null}
      </details>

      <div
        className="card"
        style={{
          marginTop: 12,
          background: "var(--card-soft)",
          borderStyle: "dashed",
        }}
      >
        <header>
          <span className="lvl">①-C</span>
          <strong>日常の短い回し方</strong>
        </header>
        <p className="meta" style={{ marginTop: 6 }}>
          ①資産運用の中身は{" "}
          <strong>A 把握</strong>／<strong>B 提案・相談・実行</strong>／
          <strong>C 日常回し</strong>。いまのホームは C を前面にしています。
          {" · "}
          <a href="/guide">構成ガイド（運用メニュー・記号の説明）→</a>
        </p>
        <ol className="meta" style={{ margin: "8px 0 0", paddingLeft: 20 }}>
          <li>
            <strong>週次は自動</strong>
            …日曜 09:10＋Mac起動時／朝オープン。上の「データの鮮度」で失敗を確認（①-A）
          </li>
          <li>
            <strong>いまやること</strong>
            …上の1行だけ押す（テーマ承認・失敗復旧など）
          </li>
          <li>
            <strong>大きな判断だけ承認</strong>
            …相談→内容確認→承認（①-B）。ライフプランは年数回でよい
          </li>
        </ol>
      </div>

      {showAnnualNotice ? (
        <div className="notice">
          <strong>{notice.title}</strong>
          <p style={{ margin: "6px 0 10px" }}>{notice.body}</p>
          <a className="btn primary" href="/lifeplan?mode=annual">
            ライフプラン更新へ
          </a>
        </div>
      ) : null}

      <h2 style={{ marginTop: 28, fontSize: "1.05rem" }}>
        その週の家計・銀行
      </h2>
      <div className="grid">
        <article className="card">
          <header>
            <span className="lvl">週次収支</span>
            <strong>
              {cashflow?.week_start ?? weekStart}
            </strong>
          </header>
          <p className="meta">
            収入{" "}
            {cashflow?.income_jpy != null
              ? fmtYen(Number(cashflow.income_jpy))
              : "—"}{" "}
            · 支出{" "}
            {cashflow?.expense_jpy != null
              ? fmtYen(Number(cashflow.expense_jpy))
              : "—"}{" "}
            · クレカ{" "}
            {cashflow?.credit_spend_jpy != null
              ? fmtYen(Number(cashflow.credit_spend_jpy))
              : "—"}
          </p>
          {cashflow?.note ? (
            <p className="meta">{cashflow.note}</p>
          ) : (
            <p className="meta">週次ジョブ未実行なら資産ステータス更新で取得</p>
          )}
        </article>
        <article className="card">
          <header>
            <span className="lvl">銀行・現金</span>
            <strong>{fmtYen(bankTotal)}</strong>
          </header>
          <p className="meta">
            Zaim 残高スポット（トップ）{bankNote ? `・${bankNote}` : ""}
          </p>
          <ul className="meta" style={{ margin: "8px 0 0", paddingLeft: 18 }}>
            {bankRows.slice(0, 6).map((r) => (
              <li key={r.account_id}>
                {r.name}: {fmtYen(r.balance_jpy)}
                <span className="meta"> ({liquidityStamp(r, liqLatest.fromView)})</span>
              </li>
            ))}
            {bankRows.length === 0 ? <li>未取得</li> : null}
          </ul>
        </article>
      </div>
      <p style={{ marginTop: 10 }}>
        <span className="meta">
          週次は日曜 09:10 と Mac 起動／朝オープンで自動実行。下のボタンは気になったときの手動用。
        </span>
      </p>
      <EnqueueJobButton
        jobType="portfolio_weekly"
        title="資産＋流動性週次をキュー（手動）"
        payload={{ force: true }}
        label="週次を今すぐ更新（手動）"
      />

      <h2 style={{ marginTop: 28, fontSize: "1.1rem" }}>
        資産運用の次アクション
      </h2>
      <p className="meta" style={{ marginBottom: 12 }}>
        分析→提案→<strong>相談で内容確認</strong>→承認→実行。資金移動は{" "}
        <a href="/money-ops">資金移動オペ</a>（提案→承認→手順アシスト）。
      </p>
      <EnqueueJobButton
        jobType="theme_propose_from_status"
        title="資産ステータスから提案を生成"
        payload={{ limit: 6 }}
        label="ステータスから提案を生成"
      />

      <div className="card">
        {(themes ?? []).length === 0 ? (
          <p className="meta">
            まだテーマカードがありません。提案候補: {actionable.length}
          </p>
        ) : (
          <table>
            <thead>
              <tr>
                <th>状態</th>
                <th>テーマ</th>
                <th>金額</th>
                <th>経路</th>
                <th></th>
              </tr>
            </thead>
            <tbody>
              {(themes ?? []).map((t) => (
                <tr key={t.id}>
                  <td>{t.status}</td>
                  <td>
                    <a href={`/themes/${t.id}`}>
                      <strong>{t.title}</strong>
                    </a>
                    <div className="meta">
                      {t.hypothesis}
                      {t.created_at
                        ? `（数字は ${String(t.created_at).slice(0, 10)} 作成時点）`
                        : ""}
                    </div>
                  </td>
                  <td>
                    {t.amount_jpy != null ? fmtYen(Number(t.amount_jpy)) : "—"}
                  </td>
                  <td className="meta">{t.funding_path ?? "—"}</td>
                  <td>
                    {t.status === "consulting" ? (
                      <a
                        className="btn primary"
                        href={`/themes/${t.id}`}
                        style={{ fontSize: 12, padding: "4px 8px" }}
                      >
                        次へ: 相談確認→承認
                      </a>
                    ) : t.status === "draft" ? (
                      <a
                        className="btn primary"
                        href="/themes"
                        style={{ fontSize: 12, padding: "4px 8px" }}
                      >
                        次へ: 相談中へ
                      </a>
                    ) : t.status === "approved" || t.status === "executing" ? (
                      <a
                        className="btn primary"
                        href="/themes"
                        style={{ fontSize: 12, padding: "4px 8px" }}
                      >
                        次へ: 完走アシスト
                      </a>
                    ) : (
                      <EnqueueJobButton
                        jobType="theme_preview"
                        title={`preview ${t.title}`}
                        payload={{ theme_id: t.id }}
                        label="プレビュー"
                      />
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
        <p style={{ marginTop: 12 }}>
          <a href="/themes">テーマ運用画面へ →</a>
        </p>
      </div>

      {(moneyOps ?? []).length > 0 ? (
        <div className="card" style={{ marginTop: 16 }}>
          <header>
            <span className="lvl">資金移動</span>
            <strong>{moneyOps!.length}</strong>
          </header>
          <table>
            <thead>
              <tr>
                <th>状態</th>
                <th>内容</th>
                <th>金額</th>
              </tr>
            </thead>
            <tbody>
              {moneyOps!.map((o) => (
                <tr key={o.id}>
                  <td>{o.status}</td>
                  <td>
                    <strong>{o.title}</strong>
                    <div className="meta">
                      {o.kind} · {o.from_account ?? "—"} → {o.to_account ?? "—"}
                    </div>
                  </td>
                  <td>
                    {o.amount_jpy != null ? fmtYen(Number(o.amount_jpy)) : "—"}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
          <p style={{ marginTop: 12 }}>
            <a href="/money-ops">資金移動オペへ →</a>
          </p>
        </div>
      ) : null}

      <h2 style={{ marginTop: 28, fontSize: "1.1rem" }}>
        他資産の一覧・合計
      </h2>
      <div className="card">
        <header>
          <span className="lvl">資産合計</span>
          <strong>{fmtYen(total)}</strong>
        </header>
        <p className="meta" style={{ marginTop: 6 }}>
          取得済み {assetKnownCount}/{assetRows.length}口座 · 契約者貸付は合計外
          {assetStaleNote ? ` · ⚠️ ${assetStaleNote}` : ""}
          {partialWarn ? " · ⚠️ 週次の一部ソース未完了の可能性" : ""}
        </p>
        <table style={{ marginTop: 10 }}>
          <thead>
            <tr>
              <th>口座</th>
              <th>評価</th>
              <th>日付</th>
              <th>週次</th>
              <th>ソース</th>
            </tr>
          </thead>
          <tbody>
            {assetRows.length === 0 ? (
              <tr>
                <td colSpan={5} className="meta">
                  口座がありません（週次を実行）
                </td>
              </tr>
            ) : (
              assetRows.map((r) => (
                <tr key={r.id}>
                  <td>{r.name}</td>
                  <td>
                    {r.value_jpy != null ? fmtYen(r.value_jpy) : "—"}
                  </td>
                  <td className="meta">{r.basisText ?? "—"}</td>
                  <td className="meta">
                    {r.weeklyStatus === "ok"
                      ? "✅"
                      : r.weeklyStatus === "error"
                        ? "⚠️"
                        : r.weeklyStatus === "skipped"
                          ? "skip"
                          : "—"}
                  </td>
                  <td className="meta">{r.source ?? "—"}</td>
                </tr>
              ))
            )}
          </tbody>
          {assetRows.length > 0 ? (
            <tfoot>
              <tr>
                <td>
                  <strong>合計</strong>
                </td>
                <td>
                  <strong>{fmtYen(total)}</strong>
                </td>
                <td colSpan={3} className="meta">
                  評価合計（未取得口座は含めない）
                </td>
              </tr>
            </tfoot>
          ) : null}
        </table>
        {loanRows.some((r) => r.value_jpy > 0) ? (
          <p className="meta" style={{ marginTop: 10 }}>
            参考・負債（合計外）: 保険借入 {fmtYen(loanTotal)}
            {activeLoanRates.length > 0
              ? ` · ${activeLoanRates.join(" / ")}`
              : ""}
          </p>
        ) : null}
        <p className="meta" style={{ marginTop: 10 }}>
          銀行・現金は上の「その週の家計・銀行」参照 · 詳細・内訳は{" "}
          <a href="/portfolio">資産</a>。
        </p>
      </div>
      </details>
    </Shell>
  );
}
