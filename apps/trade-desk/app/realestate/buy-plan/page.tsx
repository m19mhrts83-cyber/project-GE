import Shell from "@/components/Shell";
import EnqueueJobButton from "@/components/EnqueueJobButton";
import RealEstateLaneNav from "@/components/RealEstateLaneNav";
import BuyPlanYearEval from "@/components/BuyPlanYearEval";
import { createClient } from "@/lib/supabase/server";
import { fmtYen } from "@/lib/format";
import { buyPlanActionView } from "@/lib/buyPlanAction";
import {
  CF_GOAL_MONTH_YEN,
  buildBuyPlanPaceSummary,
} from "@/lib/buyPlanPace";
import { buildBRate4Rows } from "@/lib/bRate4";
import { RE_PROPERTY_MASTER } from "@/lib/rePropertyMaster";
import {
  BUY_PLAN_CHART_MAJOR_VERSIONS,
  buildPlanCfSeriesForVersion,
  defaultChartYears,
} from "@/lib/buyPlanCfSeries";
import { buildOpsCfSeries } from "@/lib/reOpsCfSeries";
import {
  completeMonthsElapsed,
  tokyoYmd,
} from "@/lib/reFinanceYtd";
import type { ReTxn } from "@/lib/reSteadyCf";
import type { PropertyUnitRow } from "@/lib/roiAssets";

export const dynamic = "force-dynamic";

type EventRow = {
  row_no: number;
  action: string | null;
  entity: string | null;
  location: string | null;
  structure: string | null;
  property_name: string | null;
  price_man: number | string | null;
  yield_pct: number | string | null;
  bank: string | null;
  loan_man: number | string | null;
  down_man: number | string | null;
  event_date: string | null;
  memo: string | null;
  sale_strategy: string | null;
};

function n(v: number | string | null | undefined): number | null {
  if (v == null || v === "") return null;
  const x = typeof v === "number" ? v : Number(v);
  return Number.isFinite(x) ? x : null;
}

function yearOf(d: string | null): string {
  if (!d) return "未定";
  return d.slice(0, 4);
}

export default async function BuyPlanPage() {
  const supabase = await createClient();
  const {
    data: { user },
  } = await supabase.auth.getUser();

  const { year: calendarYear } = tokyoYmd();
  const throughMonth = completeMonthsElapsed();
  const chartYears = defaultChartYears(2011, calendarYear + 8);
  const majorKeys = BUY_PLAN_CHART_MAJOR_VERSIONS.map((v) => v.versionKey);
  const opsYears = Array.from(
    { length: calendarYear - 2016 + 1 },
    (_, i) => 2016 + i
  );

  const { data: buyPlan } = await supabase
    .from("kurashift_buy_plan_versions")
    .select("id, version_key, label, as_of, metadata, source_filename")
    .eq("is_canonical", true)
    .maybeSingle();

  const vid = buyPlan?.id;

  const { data: majorVers } = await supabase
    .from("kurashift_buy_plan_versions")
    .select("id, version_key, label, as_of")
    .in("version_key", majorKeys);

  const [
    { data: events },
    { data: criteria },
    { data: constraints },
    { data: unitRows },
    { data: loanRows },
    { data: unitLive },
  ] = await Promise.all([
    vid
      ? supabase
          .from("kurashift_buy_plan_events")
          .select(
            "row_no, action, entity, location, structure, property_name, price_man, yield_pct, bank, loan_man, down_man, event_date, memo, sale_strategy"
          )
          .eq("version_id", vid)
          .order("event_date", { ascending: true, nullsFirst: false })
          .order("row_no", { ascending: true })
          .limit(200)
      : Promise.resolve({ data: [] as EventRow[] }),
    vid
      ? supabase
          .from("kurashift_buy_plan_criteria")
          .select("kind, raw_text, sort_order")
          .eq("version_id", vid)
          .order("sort_order", { ascending: true })
          .limit(60)
      : Promise.resolve({ data: [] }),
    vid
      ? supabase
          .from("kurashift_buy_plan_constraints")
          .select(
            "lender, collateral_type, limit_note, rate_term, prop_cond, geo_cond, attr_note"
          )
          .eq("version_id", vid)
          .order("row_no", { ascending: true })
          .limit(40)
      : Promise.resolve({ data: [] }),
    supabase.from("property_units").select("property_id, rent").limit(200),
    supabase
      .from("kurashift_loan_tracker_loans")
      .select(
        "id, name, lender, rate_pct, balance_jpy, monthly_payment_jpy, tags, payload"
      )
      .limit(80),
    supabase
      .from("property_units")
      .select("property_id, property_name, room, status, rent, note, payload")
      .limit(200),
  ]);

  const majorEventsEntries = await Promise.all(
    (majorVers || []).map(async (v) => {
      const { data: ev } = await supabase
        .from("kurashift_buy_plan_events")
        .select("action, property_name, price_man, yield_pct, event_date")
        .eq("version_id", v.id)
        .limit(300);
      return [v.version_key, ev || []] as const;
    })
  );
  const eventsByVersionKey = new Map(majorEventsEntries);

  const txnByYearEntries = await Promise.all(
    opsYears.map(async (fy) => {
      const { data: tx } = await supabase
        .from("kurashift_finance_transactions")
        .select(
          "category, subcategory, txn_date, income_jpy, expense_jpy, to_account"
        )
        .eq("fiscal_year", fy)
        .or("category.ilike.%19%,category.ilike.%賃貸%,category.ilike.%家賃%")
        .limit(8000);
      return [fy, (tx || []) as ReTxn[]] as const;
    })
  );
  const txnsByYear = new Map(txnByYearEntries);

  const rows = (events || []) as EventRow[];
  const byYear = new Map<string, EventRow[]>();
  for (const e of rows) {
    const y = yearOf(e.event_date);
    if (!byYear.has(y)) byYear.set(y, []);
    byYear.get(y)!.push(e);
  }
  const years = [...byYear.keys()].sort((a, b) => {
    if (a === "未定") return 1;
    if (b === "未定") return -1;
    return a.localeCompare(b);
  });

  const portfolioRent = (unitRows || []).reduce(
    (s, u) => s + (Number(u.rent) || 0),
    0
  );
  const bRate4 = buildBRate4Rows(loanRows || []);
  const masterIds = new Set(RE_PROPERTY_MASTER.map((p) => p.id));
  const portfolioPay = bRate4
    .filter((r) => masterIds.has(r.propertyId))
    .reduce((s, r) => s + (r.monthlyPaymentJpy || 0), 0);
  const currentCfYen = portfolioRent - portfolioPay;

  const pace = buildBuyPlanPaceSummary(rows, {
    currentCfYen,
    goalYen: CF_GOAL_MONTH_YEN,
  });

  const planSeries = BUY_PLAN_CHART_MAJOR_VERSIONS.map((meta) => {
    const ev = eventsByVersionKey.get(meta.versionKey) || [];
    const dbLabel = (majorVers || []).find(
      (v) => v.version_key === meta.versionKey
    );
    return buildPlanCfSeriesForVersion(
      {
        ...meta,
        label: meta.label,
        asOf: dbLabel?.as_of || meta.asOf,
      },
      ev,
      chartYears
    );
  });

  const opsSeries = buildOpsCfSeries(
    txnsByYear,
    (unitLive || []) as PropertyUnitRow[],
    chartYears,
    { currentYear: calendarYear, throughMonthCurrent: throughMonth }
  );
  const opsByYear = new Map(opsSeries.map((o) => [o.year, o]));

  const overlaySeries = [
    ...planSeries.map((s, i) => ({
      key: s.versionKey,
      label: s.label,
      values: chartYears.map(
        (y) => s.byYear.find((p) => p.year === y)?.cfYen ?? null
      ),
      emphasis: i === planSeries.length - 1,
    })),
    {
      key: "ops",
      label: "実際のキャッシュフロー（定常）",
      values: chartYears.map((y) => opsByYear.get(y)?.steadyCfMonth ?? null),
      emphasis: false,
    },
  ];

  const latestPlan = planSeries[planSeries.length - 1];
  const evalRows = chartYears
    .filter((y) => y <= calendarYear)
    .map((y) => {
      const plan = latestPlan?.byYear.find((p) => p.year === y)?.cfYen ?? null;
      const ops = opsByYear.get(y);
      return {
        year: y,
        planLatestYen: plan,
        opsYen: ops?.steadyCfMonth ?? null,
        specialYtd: ops?.specialYtd ?? 0,
      };
    })
    .filter((r) => r.planLatestYen != null || r.opsYen != null);

  const chartMarkers = BUY_PLAN_CHART_MAJOR_VERSIONS.filter((m) => m.asOf).map(
    (m) => ({
      year: Number(m.asOf!.slice(0, 4)),
      label: m.label.replace("計画 ", ""),
    })
  );

  const areas = (criteria || []).filter((c) => c.kind === "area");
  const rules = (criteria || []).filter((c) => c.kind === "purchase_rule");
  const otherCrit = (criteria || []).filter(
    (c) => c.kind !== "area" && c.kind !== "purchase_rule"
  );

  const focusHints = [
    "戸建中心・築古OK",
    "想定利回り 20%以上",
    "購入価格 300万以下",
    "土地値 60%以上",
    "ハザード原則除外（高利回りは例外可）",
    "エリア: 愛知（岡崎・碧南・知多・安城・豊田・瀬戸・春日井・犬山・一宮）／岐阜（各務原・岐阜・大垣）／三重（桑名・四日市・津・鈴鹿・海沿除外）／大阪・門真",
  ];

  const buyN = pace.futureBuysPersonal + pace.futureBuysCorporate;
  const personalBuyShare = buyN
    ? Math.round((pace.futureBuysPersonal / buyN) * 100)
    : 0;
  const corpBuyShare = buyN ? 100 - personalBuyShare : 0;

  return (
    <Shell active="/realestate" email={user?.email ?? null}>
      <RealEstateLaneNav active="b-plan" />
      <p className="page-kicker">③-B · 長期プラン</p>
      <h1>買い進めプラン</h1>
      <p className="sub">
        トップダウン（目標CFから逆算）。正本は買い進め Excel → DB
        投影。ライフプランと同じく「年表」で見る。
        {" · "}
        <a href="/lifeplan?mode=re_purchase">LP 物件購入モード →</a>
        {" · "}
        <a href="/realestate/deals">千三つ（実行）→</a>
      </p>

      <div className="card notice">
        <header>
          <span className="lvl">Canonical</span>
          <strong>
            {buyPlan
              ? `${buyPlan.label || buyPlan.version_key}`
              : "未取込"}
          </strong>
        </header>
        <p className="meta" style={{ marginTop: 8 }}>
          {buyPlan
            ? `as_of ${buyPlan.as_of} · ${buyPlan.source_filename || ""} · events ${rows.length}`
            : "OneDrive の ★プランニングシートを ingest してください"}
        </p>
        <p style={{ marginTop: 10, display: "flex", flexWrap: "wrap", gap: 8 }}>
          <EnqueueJobButton
            jobType="buy_plan_ingest"
            title="買い進めExcel再取込"
            label="Excel再取込"
            payload={{}}
          />
          <EnqueueJobButton
            jobType="buy_plan_export"
            title="STEP3互換Excelをexport"
            label="STEP3 export"
            payload={{}}
          />
        </p>
      </div>

      <div className="card">
        <header>
          <span className="lvl">改訂モード</span>
          <strong>評価／年次反映／運営相談</strong>
        </header>
        <p className="meta" style={{ marginTop: 6 }}>
          画面は評価が本線。Excel・Numbers への自動上書きはしません。年1の実績反映と運営相談は下のチェックリスト＋ジョブで進めます。
        </p>
        <div
          style={{
            display: "grid",
            gap: 12,
            marginTop: 12,
            gridTemplateColumns: "repeat(auto-fit, minmax(220px, 1fr))",
          }}
        >
          <div>
            <strong style={{ fontSize: 14 }}>① 評価（いま）</strong>
            <p className="meta" style={{ marginTop: 4 }}>
              KPI・年表・想定vs実績チャートを見るだけ。読取専用。
            </p>
          </div>
          <div>
            <strong style={{ fontSize: 14 }}>② 年次実績反映</strong>
            <ol className="meta" style={{ marginTop: 4, paddingLeft: 18 }}>
              <li>Zaim／財務年次が揃っているか確認</li>
              <li>Excel を手で直す（Jarvisは書かない）</li>
              <li>「Excel再取込」で DB 投影</li>
              <li>必要なら STEP3 export で手元確認</li>
            </ol>
            <p style={{ marginTop: 8 }}>
              <EnqueueJobButton
                jobType="buy_plan_ingest"
                title="年次反映後のExcel再取込"
                label="② 再取込キュー"
                payload={{ reason: "annual_actuals" }}
              />
            </p>
          </div>
          <div>
            <strong style={{ fontSize: 14 }}>③ 運営相談</strong>
            <p className="meta" style={{ marginTop: 4 }}>
              神大家運営メモ／相談経緯を取り込み、千三つと突合。
            </p>
            <p style={{ marginTop: 8, display: "flex", flexWrap: "wrap", gap: 8 }}>
              <EnqueueJobButton
                jobType="ops_consult_ingest"
                title="運営相談メモ取込"
                label="運営経緯を更新"
                payload={{}}
              />
              <a className="btn" href="/realestate/deals">
                千三つへ
              </a>
            </p>
          </div>
        </div>
      </div>

      <div className="card">
        <header>
          <span className="lvl">KPI</span>
          <strong>スピード感 · CF 月50万への道のり</strong>
        </header>
        <p className="meta" style={{ marginTop: 6 }}>
          いま＝保有物件の家賃−ローン返済。プラン積み上げ＝今後の購入行の利回り×価格から見た想定月家賃（粗・返済控除なし）。価格合計より「いつ・どれくらいの速さで」を見る。
        </p>
        <table style={{ marginTop: 8 }}>
          <tbody>
            <tr>
              <td>目標</td>
              <td>
                <strong>CF {fmtYen(pace.goalYen)}／月</strong>
              </td>
            </tr>
            <tr>
              <td>いま（家賃−返済）</td>
              <td>
                <strong>{fmtYen(Math.round(currentCfYen))}</strong>
                <span className="meta">
                  {" "}
                  · <a href="/realestate">運用Aで詳細 →</a>
                </span>
              </td>
            </tr>
            <tr>
              <td>ギャップ</td>
              <td>
                <strong>
                  {pace.gapYen != null ? fmtYen(pace.gapYen) : "—"}
                </strong>
                {pace.gapYen === 0 ? (
                  <span className="meta"> · 目標到達済み（簡易）</span>
                ) : null}
              </td>
            </tr>
            <tr>
              <td>プランの購入ペース</td>
              <td>
                <strong>
                  {pace.buysPerYear != null
                    ? `約 ${pace.buysPerYear} 件／年`
                    : "—"}
                </strong>
                <span className="meta">
                  {pace.spanYears != null
                    ? ` · 今後 ${pace.spanYears} 年分の利回り付き購入`
                    : ""}
                </span>
              </td>
            </tr>
            <tr>
              <td>想定CF積み上げペース</td>
              <td>
                <strong>
                  {pace.cfAddPerYearYen != null
                    ? `${fmtYen(pace.cfAddPerYearYen)}／年`
                    : "—"}
                </strong>
                <span className="meta">
                  {" "}
                  · 累計粗{" "}
                  {pace.futureCfAddYen ? fmtYen(pace.futureCfAddYen) : "—"}
                </span>
              </td>
            </tr>
            <tr>
              <td>ギャップ解消の目安</td>
              <td>
                {pace.gapYen === 0 ? (
                  <strong>いま（到達済み）</strong>
                ) : pace.reachYear != null && pace.yearsToCloseGap != null ? (
                  <>
                    <strong>
                      今から約 {pace.yearsToCloseGap} 年後（{pace.reachYear}年）
                    </strong>
                    <span className="meta"> · プランどおりのとき</span>
                  </>
                ) : (
                  <span className="meta">
                    利回り付きの今後購入が足りない／未設定
                  </span>
                )}
              </td>
            </tr>
          </tbody>
        </table>

        {pace.trajectory.length > 1 ? (
          <>
            <h2 style={{ fontSize: 15, margin: "16px 0 8px" }}>
              推移：いま → CF 月50万
            </h2>
            <p className="meta" style={{ marginBottom: 8 }}>
              各年末の「想定CF」＝いま（家賃−返済）＋それまでにプランで積む想定月家賃（粗）。目標到達行を強調。
            </p>
            <table>
              <thead>
                <tr>
                  <th>時点</th>
                  <th className="num">何年後</th>
                  <th className="num">その年の積み上げ</th>
                  <th className="num">想定CF（月）</th>
                  <th className="num">目標まで</th>
                  <th className="num">進捗</th>
                  <th></th>
                </tr>
              </thead>
              <tbody>
                {pace.trajectory.map((row) => {
                  const pct = Math.min(
                    100,
                    Math.max(
                      0,
                      Math.round((row.projectedCfYen / pace.goalYen) * 100)
                    )
                  );
                  return (
                    <tr
                      key={`${row.label}-${row.year}`}
                      style={
                        row.reachedGoal
                          ? { background: "color-mix(in srgb, var(--ok) 8%, transparent)" }
                          : undefined
                      }
                    >
                      <td>
                        <strong>{row.label}</strong>
                        {row.buys > 0 ? (
                          <span className="meta"> · 購入{row.buys}件</span>
                        ) : null}
                      </td>
                      <td className="num">
                        {row.yearsFromNow === 0
                          ? "—"
                          : `${row.yearsFromNow}年後`}
                      </td>
                      <td className="num meta">
                        {row.addYen > 0 ? `+${fmtYen(row.addYen)}` : "—"}
                      </td>
                      <td className="num">
                        <strong>{fmtYen(row.projectedCfYen)}</strong>
                      </td>
                      <td className="num meta">
                        {row.remainingYen > 0
                          ? fmtYen(row.remainingYen)
                          : "0"}
                      </td>
                      <td className="num" style={{ minWidth: 88 }}>
                        <div
                          style={{
                            height: 8,
                            background: "var(--border)",
                            borderRadius: 4,
                            overflow: "hidden",
                          }}
                          title={`${pct}%`}
                        >
                          <div
                            style={{
                              width: `${pct}%`,
                              height: "100%",
                              background: row.reachedGoal
                                ? "var(--accent)"
                                : "var(--chart-3)",
                            }}
                          />
                        </div>
                        <span className="meta">{pct}%</span>
                      </td>
                      <td className="meta">
                        {row.reachedGoal ? "到達" : ""}
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </>
        ) : null}
      </div>

      <div className="card">
        <header>
          <span className="lvl">名義</span>
          <strong>個人と法人の取り組み（今後）</strong>
        </header>
        <p className="meta" style={{ marginTop: 6 }}>
          Excel の
          entity（個人／法人）。購入・調達・売却の件数と、利回り付き購入の想定CF寄与。
        </p>
        <table style={{ marginTop: 8 }}>
          <thead>
            <tr>
              <th></th>
              <th className="num">個人</th>
              <th className="num">法人</th>
            </tr>
          </thead>
          <tbody>
            <tr>
              <td>今後の購入（件数）</td>
              <td className="num">
                <strong>{pace.futureBuysPersonal}</strong>
              </td>
              <td className="num">
                <strong>{pace.futureBuysCorporate}</strong>
              </td>
            </tr>
            <tr>
              <td>うち利回り付き（CF算出可）</td>
              <td className="num meta" colSpan={2}>
                {pace.futureBuysWithCf} 件がペース計算に使用
              </td>
            </tr>
            <tr>
              <td>想定月家賃積み上げ（粗）</td>
              <td className="num">{fmtYen(pace.futureCfPersonalYen)}</td>
              <td className="num">{fmtYen(pace.futureCfCorporateYen)}</td>
            </tr>
            <tr>
              <td>今後の資金調達</td>
              <td className="num">{pace.financePersonal}</td>
              <td className="num">{pace.financeCorporate}</td>
            </tr>
            <tr>
              <td>今後の売却</td>
              <td className="num">{pace.salePersonal}</td>
              <td className="num">{pace.saleCorporate}</td>
            </tr>
          </tbody>
        </table>
        <div style={{ marginTop: 12 }}>
          <div className="meta" style={{ marginBottom: 4 }}>
            今後購入の名義バランス（件数）
          </div>
          <div
            style={{
              display: "flex",
              height: 10,
              borderRadius: 5,
              overflow: "hidden",
              background: "var(--border)",
            }}
            title={`個人 ${personalBuyShare}% / 法人 ${corpBuyShare}%`}
          >
            <div
              style={{
                width: `${personalBuyShare}%`,
                background: "var(--chart-3)",
              }}
            />
            <div
              style={{
                width: `${corpBuyShare}%`,
                background: "var(--chart-4)",
              }}
            />
          </div>
          <p className="meta" style={{ marginTop: 6 }}>
            個人 {personalBuyShare}% · 法人 {corpBuyShare}%
          </p>
        </div>
        <p className="meta" style={{ marginTop: 8 }}>
          神大家
          STEP3: トップダウン・戸建売却で資金回復・フリー／運転は原資部品。カードローンは禁じ手。
        </p>
      </div>

      <BuyPlanYearEval
        years={chartYears}
        series={overlaySeries}
        rows={evalRows}
        markers={chartMarkers}
      />

      <div className="card">
        <header>
          <span className="lvl">Focus</span>
          <strong>今狙う物件（条件フォーカス）</strong>
        </header>
        <p className="meta" style={{ marginTop: 8 }}>
          Notion「物件買い進め条件」＋ Excel
          criteria。ここに合わない提案は断る（勝ち続けるプランニング）。
        </p>
        <ul className="meta" style={{ paddingLeft: 18, marginTop: 8 }}>
          {focusHints.map((h) => (
            <li key={h}>{h}</li>
          ))}
        </ul>
        {areas.length > 0 || rules.length > 0 ? (
          <div className="card-grid" style={{ marginTop: 12 }}>
            <div>
              <strong className="meta">エリア（Excel）</strong>
              <ul className="meta" style={{ paddingLeft: 18 }}>
                {areas.slice(0, 12).map((c, i) => (
                  <li key={i}>{c.raw_text}</li>
                ))}
              </ul>
            </div>
            <div>
              <strong className="meta">購入ルール（Excel）</strong>
              <ul className="meta" style={{ paddingLeft: 18 }}>
                {rules.slice(0, 12).map((c, i) => (
                  <li key={i}>{c.raw_text}</li>
                ))}
                {otherCrit.slice(0, 6).map((c, i) => (
                  <li key={`o-${i}`}>{c.raw_text}</li>
                ))}
              </ul>
            </div>
          </div>
        ) : null}
        <p style={{ marginTop: 12 }}>
          <a className="btn" href="/realestate/deals">
            この条件で千三つ（候補・内見）へ →
          </a>
        </p>
      </div>

      {(constraints || []).length > 0 ? (
        <div className="card">
          <header>
            <span className="lvl">銀行枠</span>
            <strong>プランニング制約</strong>
          </header>
          <table style={{ marginTop: 8 }}>
            <thead>
              <tr>
                <th>金融機関</th>
                <th>担保</th>
                <th>枠・条件</th>
                <th>金利・期間</th>
                <th>物件・地理</th>
              </tr>
            </thead>
            <tbody>
              {(constraints || []).map((c, i) => (
                <tr key={i}>
                  <td>{c.lender || "—"}</td>
                  <td className="meta">{c.collateral_type || "—"}</td>
                  <td className="meta">
                    {c.limit_note || c.attr_note || "—"}
                  </td>
                  <td className="meta">{c.rate_term || "—"}</td>
                  <td className="meta">
                    {[c.prop_cond, c.geo_cond].filter(Boolean).join(" / ") ||
                      "—"}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ) : null}

      <div className="card">
        <header>
          <span className="lvl">Timeline</span>
          <strong>長期年表（購入・売却・調達）</strong>
        </header>
        <p className="meta" style={{ marginTop: 8 }}>
          STEP3
          シートのイベント行。日付が無い行は「未定」。ライフプランの年次感で読む。
        </p>
        {years.length === 0 ? (
          <p className="meta" style={{ marginTop: 8 }}>
            イベントがありません。Excel 再取込を実行してください。
          </p>
        ) : (
          years.map((y) => (
            <div key={y} style={{ marginTop: 16 }}>
              <h2 style={{ fontSize: 16, margin: "0 0 8px" }}>{y}年</h2>
              <table>
                <thead>
                  <tr>
                    <th>日付</th>
                    <th>種別</th>
                    <th>名義</th>
                    <th>物件・場所</th>
                    <th className="num">価格万</th>
                    <th className="num">利回</th>
                    <th>銀行</th>
                    <th className="num">借入万</th>
                  </tr>
                </thead>
                <tbody>
                  {(byYear.get(y) || []).map((e) => {
                    const act = buyPlanActionView(e.action);
                    const yld = n(e.yield_pct);
                    return (
                      <tr key={`${y}-${e.row_no}`}>
                        <td className="meta">
                          {e.event_date ? e.event_date.slice(0, 10) : "—"}
                        </td>
                        <td>
                          <span
                            title={e.action || ""}
                            style={{
                              display: "inline-block",
                              padding: "2px 8px",
                              borderRadius: 4,
                              fontSize: 12,
                              background: act.bg,
                              color: act.fg,
                              fontWeight: 600,
                            }}
                          >
                            {act.label}
                          </span>
                        </td>
                        <td className="meta">{e.entity || "—"}</td>
                        <td>
                          {e.property_name || e.location || "—"}
                          {e.structure ? (
                            <span className="meta"> · {e.structure}</span>
                          ) : null}
                        </td>
                        <td className="num meta">
                          {n(e.price_man) != null ? n(e.price_man) : "—"}
                        </td>
                        <td className="num meta">
                          {yld != null
                            ? `${Math.round(yld * 1000) / 10}%`
                            : "—"}
                        </td>
                        <td className="meta">{e.bank || "—"}</td>
                        <td className="num meta">
                          {n(e.loan_man) != null ? n(e.loan_man) : "—"}
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          ))
        )}
      </div>
    </Shell>
  );
}
