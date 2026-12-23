import Shell from "@/components/Shell";
import KpiSpark from "@/components/kpi/KpiSpark";
import FlowChart from "@/components/kpi/FlowChart";
import { createServiceClient } from "@/lib/supabase/admin";
import { createClient } from "@/lib/supabase/server";
import { formatJstYmdHm } from "@/lib/formatJst";
import { parseAiUsage, viewRows } from "@/lib/aiUsage";
import changesData from "@/data/agentTeamChanges.json";
import { deskWorthy } from "@/lib/deskWorthy";
import {
  BACKUP_TARGETS,
  backupHealth,
  backupWeekly,
  buyFunnelFromCounts,
  DEAL_KEPT_FILTER,
  limitHitsWeekly,
  WAIT_ALL_METRIC,
  waitPrev,
  weekRangesJst,
  waitDays,
  ageSnapshotDays,
  waitStats,
  type HeartbeatLite,
  CF_PATH_TARGET_YEARS,
  CHECKIN_AREAS,
  type CheckinRow,
  cfPath,
  checkinShares,
  spaceStepStreak,
} from "@/lib/kpiExtra";
import {
  ENTRY_LABEL as OWNER_ENTRY_LABEL,
  ENTRY_ORDER,
  DELEGATE_MIN_N,
  DELEGATE_MIN_RATE,
  WAIT_LIMIT_DAYS,
  askSeries,
  dailyDecisions,
  delegationCandidates,
  lastDays,
  parseVolumeMeta,
  recRate,
  sumAsks,
  sumDecisions,
  weekBuckets,
  type AskDay,
  type AskSum,
  type DayDecisions,
  type DecisionSum,
  type VolumeMeta,
} from "@/lib/kpiDecisionVolume";
import {
  NET_LIMIT_7D,
  WHO_LABEL,
  netLine,
  parseTodoistMeta,
  sumTodoist,
  sumWho,
  todoistSeries,
  type TodoistDay,
  type TodoistMeta,
  type Who,
} from "@/lib/kpiTodoist";
import { appRegionLine, appRows } from "@/lib/uiuxByApp";
import { REGION_LABEL, type Region, goalAt, history as uiuxHistory, scorecard as uiuxScorecard, todayJst } from "@/lib/uiuxScorecard";
import {
  SIGNAL_LABEL,
  STATE_LABEL,
  achievement,
  ageLabel,
  deltaInfo,
  deltaLine,
  diaryAverage,
  diaryScore,
  sortBySignal,
  worseningStreak,
  type KpiSignal,
  decisionWeekly,
  deltaText,
  diaryDays,
  lastWeeks,
  monthlyCf,
  paceWeekly,
  parseZaimKpi,
  parsePortabilityKpi,
  PORTABILITY_GOAL,
  PORTABILITY_KIND_LABEL,
  type PortabilityKpi,
  projectEta,
  scheduleHealth,
  splitGraduated,
  splitLowered,
  valueDaysAgo,
  weeklyLast,
  type ActivityMetricRow,
  type ChangeWeek,
  type CfRow,
  type DecisionRow,
  type IntegrityRow,
  type KpiCard,
  type ProjectProgress,
  type ZaimKpi,
  ZAIM_STATUS_LABEL,
  zaimState,
  flowJudgeWeek,
  flowMet,
  flowOut,
  flowSeries,
  type FlowRow,
  type FlowWeek,
} from "@/lib/kpi";
import {
  cardNumbers as redCardNumbers,
  jstToday,
  parseLineDays as parseRedLineDays,
  viewSignal as viewRedSignal,
  type MetricRow as RedMetricRow,
  type RedSignalRow,
  type StageRow as RedStageRow,
} from "@/lib/redStreaks";
import {
  dailyGreenRate,
  isStale as swIsStale,
  parseMeta as parseSwMeta,
  summaryLine,
} from "@/lib/scheduleWatch";

export const dynamic = "force-dynamic";

/** 大家業の目標（月 CF）。松野さんの言葉「月 CF 50万円」 */
const CF_TARGET_YEN = 500_000;
const DAY = 86_400_000;

type Sb = NonNullable<ReturnType<typeof createServiceClient>> | Awaited<ReturnType<typeof createClient>>;

async function fetchDecisions(sb: Sb, sinceIso: string): Promise<{ rows: DecisionRow[]; error?: string }> {
  const rows: DecisionRow[] = [];
  for (let page = 0; page < 15; page++) {
    const { data, error } = await sb
      .from("owner_decisions")
      .select("decided_at,source,surface,employee,psrc:payload->>source,by:payload->>decided_by,sd:payload->>source_detail,pkind:payload->>kind,origin:payload->>origin")
      .gte("decided_at", sinceIso)
      .order("decided_at", { ascending: true })
      .order("id", { ascending: true }) // 同じ時刻の行がページの境目で重複・欠けしないように
      .range(page * 1000, page * 1000 + 999);
    if (error) return { rows, error: error.message };
    rows.push(...((data || []) as DecisionRow[]));
    if (!data || data.length < 1000) return { rows };
  }
  // 15ページ（1.5万行）で読み切れなかった: 数が欠けるので黙って出さない
  return { rows, error: "行が多すぎて途中までしか読めません（15,000行）" };
}

/**
 * 買い進めの手数: 週ごとの件数だけを数える（count=exact・head）。
 * 行を読むと Supabase の1回の上限（1000行）で途中までしか読めず、週ごとの数が壊れていた（アイテム457 の土曜の見直し）。
 */
async function fetchDealWeekly(sb: Sb, weeks: string[]) {
  const errors: string[] = [];
  const cnt = async (col: "created_at" | "inquiry_sent_at", from: string, to: string | null, kept = false) => {
    let q = sb.from("kurashift_re_deals").select("id", { count: "exact", head: true }).gte(col, from);
    if (to) q = q.lt(col, to);
    if (kept) q = q.or(DEAL_KEPT_FILTER);
    const { count, error } = await q;
    if (error) errors.push(error.message);
    return error ? null : (count ?? 0);
  };
  const counts = await Promise.all(
    weekRangesJst(weeks).map(async (r) => {
      const [all, kept, inq] = await Promise.all([cnt("created_at", r.from, r.to), cnt("created_at", r.from, r.to, true), cnt("inquiry_sent_at", r.from, r.to)]);
      return { all, kept, inq };
    }),
  );
  return { ...buyFunnelFromCounts(counts), error: errors[0] ?? null };
}

function yen(n: number) {
  return `${Math.round(n).toLocaleString("ja-JP")}円`;
}

function fmtNum(n: number, unit = "", digits = 0) {
  if (unit === "円") return yen(n);
  return `${n.toLocaleString("ja-JP", { minimumFractionDigits: digits, maximumFractionDigits: digits })}${unit}`;
}

/** 推移。2点以上はグラフ（KpiSpark）、1点以下は線を描かない */
function Spark({ c }: { c: KpiCard }) {
  const values = c.spark;
  const nums = values.filter((v): v is number => v != null && Number.isFinite(v));
  if (nums.length < 2)
    return <p className="kpi-spark-empty">{nums.length ? "推移はまだ1回分（次の記録から線になります）" : "推移の記録はまだありません"}</p>;
  const digits = c.digits ?? (c.unit === "%" ? 1 : 0);
  const goal = c.goal != null && Number.isFinite(c.goal) ? c.goal : null;
  return (
    <KpiSpark
      values={values}
      labels={values.map((_, i) => c.sparkDates?.[i] || "")}
      texts={values.map((v) => (v == null || !Number.isFinite(v) ? "—" : fmtNum(v, c.unit, digits)))}
      goal={goal}
      goalText={goal != null ? fmtNum(goal, c.unit) : null}
      better={c.better}
      caption={c.sparkLabel}
    />
  );
}

/** 判断ログの入口の内部名を、画面で読む名前に */
const ENTRY_LABEL: Record<string, string> = {
  orca_chat: "Orca チャット",
  orca_item: "Orca アイテム",
  commute_voice: "車の音声",
  slack: "Slack",
  loopware: "ループウェア",
  dashboard: "ダッシュボード",
  kurashift: "KURASHIFT",
};
function entryLabel(raw: string) {
  const k = raw.replace(/\*$/, "");
  return ENTRY_LABEL[k] || "その他の入口";
}

function signalReason(c: KpiCard, sig: KpiSignal): string | null {
  if (sig === "none") return c.state === "unconnected" ? "未接続" : c.state === "preparing" ? "準備中" : "目標未定";
  if (c.needsOwner) return "判断・操作待ち";
  const streak = worseningStreak(c.spark, c.better);
  const parts: string[] = [];
  if (c.state === "behind") {
    const a = achievement(c.num, c.goal, c.better);
    parts.push(a != null && a < 50 ? "目標の半分未満" : "目標割れ");
  } else if (c.issue) parts.push("数字は達成・ほかの条件が未達");
  if (streak >= 2) parts.push(`${streak}回続けて悪化`);
  return parts.join("・") || null;
}

function Card({ c }: { c: KpiCard & { signal: KpiSignal; graduatedOn?: string } }) {
  const sig = SIGNAL_LABEL[c.signal];
  const reason = signalReason(c, c.signal);
  const noData = c.state === "unconnected" || c.state === "preparing" || c.num == null;
  const d = noData ? null : deltaLine(c);
  const a = noData ? null : achievement(c.num, c.goal, c.better);
  // 目標までの残り（増える物は 目標−今、減る物は 今−目標）。届いていれば null
  const rest =
    noData || c.goal == null || c.num == null
      ? null
      : c.better === "down"
        ? c.num > c.goal ? c.num - c.goal : null
        : c.num < c.goal ? c.goal - c.num : null;
  const restText = rest != null ? `あと ${fmtNum(rest, c.unit, c.digits ?? 0)}` : null;
  const gap = a == null && restText && c.goal != null ? `目標 ${fmtNum(c.goal, c.unit)} まで ${restText}` : null;
  const longDetail = !!c.detail && c.detail.length > 70;
  return (
    <article className={`kpi-card sig-${c.signal}`} id={`kpi-${c.id}`}>
      <header className="kpi-card-head">
        <span className={`kpi-sig sig-${c.signal}`}>
          {sig.mark} {c.signal === "none" ? reason : sig.text}
          {c.signal !== "none" && reason ? <small>（{reason}）</small> : null}
        </span>
        <h3>{c.name}</h3>
      </header>
      <div className={`kpi-hero${noData ? " is-empty" : ""}`}>
        <span className="kpi-big">{c.value}</span>
        {d ? <span className={`kpi-delta j${d.judge ?? "n"}`}>{d.text}</span> : !noData && c.deltaNote ? <span className="kpi-delta jn">（{c.deltaNote}）</span> : null}
      </div>
      {c.valueLabel ? <p className="kpi-value-label">{c.valueLabel}</p> : null}
      {a != null ? (
        <div className="kpi-meter" role="img" aria-label={`達成度 ${a}%`}>
          <div className="kpi-meter-track">
            <div className={`kpi-meter-fill sig-${c.signal}`} style={{ width: `${Math.min(100, Math.max(0, a))}%` }} />
          </div>
          <span className="kpi-meter-text">
            達成度 <strong>{a < 0 ? "0%未満" : `${a}%`}</strong>
            <span className="meta">
              （目標 {c.goal != null ? fmtNum(c.goal, c.unit) : "—"}
              {restText ? `・${restText}` : ""}）
            </span>
          </span>
        </div>
      ) : gap ? (
        <p className="kpi-gap">{gap}</p>
      ) : null}
      {c.issue ? <p className="kpi-issue">⚠ あわせて見る条件: {c.issue}</p> : null}
      {c.needsOwner ? (
        c.href ? (
          <a className="kpi-owner" href={c.href}>
            {c.needsOwner} →
          </a>
        ) : (
          <p className="kpi-owner">{c.needsOwner}</p>
        )
      ) : null}
      {c.state === "unconnected" || c.state === "preparing" ? null : <Spark c={c} />}
      {c.detail && !longDetail ? <p className="kpi-detail">{c.detail}</p> : null}
      <dl className="kpi-facts">
        <div>
          <dt>目標</dt>
          <dd>
            {c.target}
            {c.draft ? <span className="kpi-draft">定義案</span> : null}
          </dd>
        </div>
        <div>
          <dt>鮮度</dt>
          <dd className={c.stale ? "kpi-stale" : ""}>{c.freshness}</dd>
        </div>
      </dl>
      <details className="kpi-def">
        <summary>{longDetail ? "内訳・定義とデータ元" : "定義とデータ元"}</summary>
        {longDetail ? <p>{c.detail}</p> : null}
        <p>{c.definition}</p>
        <p className="meta">データ元: {c.source}</p>
      </details>
      {c.href ? (
        <a className="kpi-more" href={c.href}>
          詳しい画面へ →
        </a>
      ) : null}
    </article>
  );
}

/* ---------- 仕事の流れ（12/9 追加） ---------- */

type FlowMeta = {
  generated_at?: string;
  orca?: { ok?: boolean; error?: string; items_seen?: number };
  todoist?: { ok?: boolean; error?: string; tracked_from?: string };
};

type FlowView = {
  entity: "orca" | "todoist";
  label: string;
  source: string;
  definition: string;
  series: (FlowWeek | null)[];
  error: string | null;
};

const FLOW_SOURCES: Omit<FlowView, "series" | "error">[] = [
  {
    entity: "orca",
    label: "Orca のアイテム（全ボット）",
    source: "Orca のアイテム（orca bot list の全ボット・scripts/jarvis_kpi_work_flow.py）→ metrics kpi_flow_week（entity=orca）",
    definition:
      "イン＝その週に作られたアイテム、アウト＝その週に閉じたアイテム（済み＝done、取りやめ＝canceled）、残数＝週末時点で閉じていないアイテム（今週は今）。大佐・隊長・スペシャリストの全ボット分（同じアイテムは1回）。過去の週は作成日・閉じた日から逆算。送り方: Mac の scripts/jarvis_kpi_work_flow.py --push（毎日1回）。",
  },
  {
    entity: "todoist",
    label: "Todoist の残タスク",
    source: "Todoist API（/tasks・/tasks/completed・/activities）→ metrics kpi_flow_week（entity=todoist）",
    definition:
      "イン＝その週に追加したタスク、アウト＝その週に完了したタスク（済み）と削除したタスク（取りやめ）、残数＝週末時点の未完了（今週は今）。繰り返しタスクの完了は残るので数えない。削除は活動ログが直近7日ほどしか読めないため、集計を始めた週から数える（それより前は「記録前」）。過去の週の残数は今の残り＋その後に済んだ物から逆算（消したタスクは入らない）、毎日の実測がある週は実測。送り方: Mac の scripts/jarvis_kpi_work_flow.py --push（毎日1回）。",
  },
];

/**
 * 今週の大きい数字。イン・アウトは今週が途中なので、前週（7日分）との差は色を付けずに出す。
 * 残数は「今」と「前週末」で比べられるので、良し悪しの色を付ける。
 */
function FlowTile({ label, cur, prev, better, warn, partialSum }: { label: string; cur: number | null; prev: number | null; better?: "up" | "down"; warn?: boolean; partialSum?: boolean }) {
  const d = cur != null && prev != null ? deltaInfo({ num: cur, prev, unit: "件", better }) : null;
  const judge = partialSum || !better ? "n" : d?.judge ?? "n";
  return (
    <div className={`kpi-flow-tile${warn ? " is-warn" : ""}`}>
      <span className="kpi-flow-tile-label">{label}</span>
      <strong className="kpi-flow-tile-num">{cur == null ? "—" : cur}</strong>
      {d ? (
        <span className={`kpi-delta j${judge}`}>
          {partialSum ? "前週（7日分）" : "前週末"} {prev}（{d.text} {d.arrow}）
        </span>
      ) : null}
    </div>
  );
}

function FlowPanel({ f, weeks9 }: { f: FlowView; weeks9: string[] }) {
  const cur = f.series[f.series.length - 1];
  const prev = f.series[f.series.length - 2];
  const judge = flowJudgeWeek(f.series);
  const met = flowMet(judge);
  const curBehind = cur ? flowOut(cur) < cur.in : false;
  const label = (w: string) => w.slice(5).replace("-", "/");
  const points = weeks9.map((w, i) => {
    const s = f.series[i];
    return { label: label(w), in: s?.in ?? null, done: s?.out_done ?? null, canceled: s ? s.out_canceled : null, open: s?.open_end ?? null, partial: !!s?.partial };
  });
  const openVals = f.series.map((w) => w?.open_end ?? null);
  const openN = openVals.filter((v) => v != null).length;
  const bots = cur?.by_bot
    ? Object.entries(cur.by_bot)
        .map(([name, c]) => ({ name, c, p: prev?.by_bot?.[name] }))
        .filter((x) => x.c.open_end || x.c.in || flowOut(x.c) || (x.p && (x.p.in || flowOut(x.p))))
        .sort((a, b) => b.c.open_end - a.c.open_end)
    : [];
  return (
    <article className={`kpi-flow-panel${met === false ? " is-behind" : met ? " is-ok" : ""}`} id={`flow-${f.entity}`}>
      <header className="kpi-flow-head">
        <h3>{f.label}</h3>
        {met == null ? (
          <span className="kpi-sig sig-none">⚪ {cur ? "判定する週がまだ無い" : "未接続"}</span>
        ) : met ? (
          <span className="kpi-sig sig-green">🟢 先週はアウト ≧ イン</span>
        ) : (
          <span className="kpi-sig sig-yellow">🟡 先週はアウト &lt; イン（残が増えた）</span>
        )}
      </header>
      {!cur ? (
        <p className="meta">{f.error ? `読めませんでした（${f.error.slice(0, 80)}）。` : "まだ集計が届いていません。"}Mac で scripts/jarvis_kpi_work_flow.py --push を実行すると出ます。</p>
      ) : (
        <>
          <p className="kpi-flow-week">今週（{label(cur.week_start)}〜・途中）</p>
          <div className="kpi-flow-tiles">
            <FlowTile label="イン（増えた）" cur={cur.in} prev={prev?.in ?? null} partialSum={cur.partial} />
            <FlowTile label="アウト（閉じた）" cur={flowOut(cur)} prev={prev ? flowOut(prev) : null} better="up" warn={curBehind} partialSum={cur.partial} />
            <FlowTile label="残数" cur={cur.open_end} prev={prev?.open_end ?? null} better="down" />
          </div>
          <p className="meta">
            アウトの内訳: 済 {cur.out_done}・取りやめ {cur.out_canceled ?? "記録前"}
            {cur.recurring_done ? `（繰り返しの完了 ${cur.recurring_done}件は数えない）` : ""}。イン・アウトの前週は7日分なので色は付けない（今週は途中）。黄色はアウトがインに届いていない印。
          </p>
          <FlowChart points={points} caption="週ごとのイン・アウト（最後は今週・途中）" />
          {openN >= 2 ? (
            <KpiSpark
              values={openVals}
              labels={weeks9.map((w, i) => (i === weeks9.length - 1 ? "今" : `${label(w)}の週末`))}
              texts={openVals.map((v) => (v == null ? "—" : `${v}件`))}
              goal={null}
              goalText={null}
              better="down"
              caption="残数の推移（週末時点）"
            />
          ) : (
            <p className="kpi-spark-empty">残数の推移はまだ1点だけ</p>
          )}
          {bots.length ? (
            <details className="kpi-flow-bots">
              <summary>ボット別の内訳（{bots.length}体）</summary>
              <table className="prop-event-table">
                <thead>
                  <tr>
                    <th>ボット</th>
                    <th>今週 イン／アウト</th>
                    <th>先週 イン／アウト</th>
                    <th>残</th>
                  </tr>
                </thead>
                <tbody>
                  {bots.map(({ name, c, p }) => (
                    <tr key={name} className={p && flowOut(p) < p.in ? "is-behind" : undefined}>
                      <td>{name}</td>
                      <td>
                        {c.in}／{flowOut(c)}
                      </td>
                      <td>{p ? `${p.in}／${flowOut(p)}` : "—"}</td>
                      <td>{c.open_end}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
              <p className="meta">先週アウトがインに届かなかったボットは色付き。</p>
            </details>
          ) : null}
        </>
      )}
      <p className="meta">
        データ元: {f.source}
        {cur?.open_method === "reconstructed" ? "（今週の残数は逆算）" : ""}
      </p>
    </article>
  );
}

/* ---------- Todoist の件数（アイテム591） ---------- */

type TodoistView = {
  days: string[];
  series: (TodoistDay | null)[];
  meta: TodoistMeta | null;
  s7: ReturnType<typeof sumTodoist>;
  p7: ReturnType<typeof sumTodoist>;
  s30: ReturnType<typeof sumTodoist>;
  error: string | null;
};

function TodoistCountsSection({ v }: { v: TodoistView }) {
  const label = (d: string) => d.slice(5).replace("-", "/");
  const t = v.series[v.series.length - 1];
  const rows = v.days.map((d, i) => ({ d, x: v.series[i] })).slice(-14).reverse();
  const byWho = (s: NonNullable<TodoistView["s30"]>) => (Object.keys(WHO_LABEL) as (keyof Who)[]).map((k) => `${WHO_LABEL[k]} ${s.byWho[k]}`).join("・");
  const projects = t?.by_project ? Object.entries(t.by_project).sort((a, b) => b[1] - a[1]) : [];
  return (
    <section className="kpi-flow" id="todoist-counts" aria-labelledby="kpi-td-h">
      <h2 id="kpi-td-h">Todoist の件数（残り・新規・処置）</h2>
      <p className="meta">
        タスクの進み具合を見る数。新規−処置が＋なら残りが増えている。線は<strong>仮</strong>（土曜の KPI 見直しで決める）。過去の残りは activity からのさかのぼり（近似）。
      </p>
      {v.error ? <p className="meta">読めませんでした（{v.error.slice(0, 80)}）。</p> : null}
      {!v.series.some(Boolean) ? (
        <p className="meta">まだ記録がありません。Mac で scripts/jarvis_kpi_todoist_daily.py --push を実行すると出ます（朝の Mac 更新で毎日）。{v.meta?.last_error?.error ? `直近の失敗: ${v.meta.last_error.error.slice(0, 80)}` : ""}</p>
      ) : (
        <div className="kpi-flow-grid">
          <article className="kpi-flow-panel">
            <header className="kpi-flow-head">
              <h3>今日と推移</h3>
              <span className="meta">{v.meta?.generated_at ? `集計 ${formatJstYmdHm(v.meta.generated_at)}` : ""}</span>
            </header>
            <div className="kpi-flow-tiles">
              <VolTile label="残り" cur={t?.remaining ?? null} prev={v.series[v.series.length - 8]?.remaining ?? null} />
              <VolTile label="今日の新規" cur={t?.added ?? null} />
              <VolTile label="今日の完了" cur={t ? sumWho(t.completed) : null} />
              <VolTile label="今日の削除" cur={t ? sumWho(t.deleted) : null} />
              <VolTile label="期日切れ" cur={t?.overdue ?? null} />
              <VolTile label="30日動きなし" cur={t?.stale30 ?? null} />
            </div>
            <p className="kpi-flow-week">{netLine(v.s7, "7日")}</p>
            <p className="kpi-flow-week">{netLine(v.s30, "30日")}</p>
            {v.s7 ? <p className="meta">7日の処置 {v.s7.closed}件（完了 {v.s7.completed}・削除 {v.s7.deleted}）の誰が: {byWho(v.s7)}</p> : null}
            {v.s30 ? <p className="meta">30日の処置 {v.s30.closed}件（完了 {v.s30.completed}・削除 {v.s30.deleted}）の誰が: {byWho(v.s30)}</p> : null}
          </article>
          <article className="kpi-flow-panel">
            <header className="kpi-flow-head">
              <h3>日ごと（直近14日）</h3>
            </header>
            <table className="prop-event-table">
              <thead>
                <tr>
                  <th>日</th>
                  <th>残り</th>
                  <th>新規</th>
                  <th>完了</th>
                  <th>削除</th>
                </tr>
              </thead>
              <tbody>
                {rows.map(({ d, x }) => (
                  <tr key={d}>
                    <td>{label(d)}</td>
                    <td>
                      {x?.remaining ?? "—"}
                      {x?.backfilled ? "＊" : ""}
                    </td>
                    <td>{x ? x.added : "—"}</td>
                    <td>{x ? sumWho(x.completed) : "—"}</td>
                    <td>{x ? sumWho(x.deleted) : "—"}</td>
                  </tr>
                ))}
              </tbody>
            </table>
            <p className="meta">＊ さかのぼりの値（その日に実数を観測していない）。</p>
            {projects.length ? (
              <details className="kpi-flow-bots">
                <summary>プロジェクト別の残り（今日）</summary>
                <table className="prop-event-table">
                  <tbody>
                    {projects.map(([k, n]) => (
                      <tr key={k}>
                        <td>{k}</td>
                        <td>{n}件</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </details>
            ) : null}
          </article>
        </div>
      )}
    </section>
  );
}

/* ---------- 判断の量（アイテム580） ---------- */

const VOL_DAYS = 30;

type VolView = {
  days: string[];
  daily: DayDecisions[];
  asks: (AskDay | null)[];
  meta: VolumeMeta | null;
  cur: DecisionSum;
  prev: DecisionSum;
  all: DecisionSum;
  askCur: AskSum | null;
  askPrev: AskSum | null;
  weeks: { week: string; idx: number[] }[];
  askError: string | null;
};

function VolTile({ label, cur, prev, unit = "件", warn }: { label: string; cur: number | null | undefined; prev?: number | null; unit?: string; warn?: boolean }) {
  return (
    <div className={`kpi-flow-tile${warn ? " is-warn" : ""}`}>
      <span className="kpi-flow-tile-label">{label}</span>
      <strong className="kpi-flow-tile-num">{cur == null ? "—" : `${cur}${unit === "件" ? "" : unit}`}</strong>
      {prev !== undefined ? <span className="kpi-delta jn">前の7日 {prev == null ? "—" : `${prev}${unit === "件" ? "件" : unit}`}</span> : null}
    </div>
  );
}

function DecisionVolumeSection({ v, decError }: { v: VolView; decError?: string }) {
  const o = v.meta?.orca;
  const pend = o?.pending;
  const orcaErr = o && o.ok === false ? o.error || "読めない" : v.meta?.last_error?.error || v.askError;
  const label = (d: string) => d.slice(5).replace("-", "/");
  const cands = delegationCandidates(o?.rec30?.kind);
  const botCands = delegationCandidates(o?.rec30?.bot);
  const aiTop = Object.entries(v.all.byAi).sort((a, b) => b[1] - a[1]);
  const ownerDaily = v.daily.map((d) => d.owner);
  const askDaily = v.asks.map((a) => (a ? a.asked : null));
  return (
    <section className="kpi-flow" id="decision-volume" aria-labelledby="kpi-vol-h">
      <h2 id="kpi-vol-h">判断の量（松野さん／AI・日ごと）</h2>
      <p className="meta">
        多いほど良い数ではない。①松野さんの判断が要る所で答えられているか（答えた数・待ちの数と日数）②どれくらい対応しているか を見て、AI に任せる範囲を決める材料にする。目標・色の線は<strong>仮</strong>（土曜の KPI 見直しで決める）。
      </p>
      {decError ? <p className="meta">判断ログを読めませんでした（{decError.slice(0, 80)}）。</p> : null}
      <div className="kpi-flow-grid">
        <article className="kpi-flow-panel">
          <header className="kpi-flow-head">
            <h3>直近7日</h3>
            <span className="meta">{label(v.days[v.days.length - 7])}〜{label(v.days[v.days.length - 1])}（今日は途中）</span>
          </header>
          <p className="kpi-flow-week">判断（判断ログ owner_decisions）</p>
          <div className="kpi-flow-tiles">
            <VolTile label="① 松野さんの判断" cur={v.cur.owner} prev={v.prev.owner} />
            <VolTile label="② AI が決めて事後報告" cur={v.cur.ai} prev={v.prev.ai} />
            <VolTile label="④ 松野さんの割合" cur={v.cur.share} prev={v.prev.share} unit="%" />
          </div>
          <p className="kpi-flow-week">聞いた・答えた（Orca アイテムのボタン付きの問い）</p>
          {v.askCur ? (
            <div className="kpi-flow-tiles">
              <VolTile label="③ 聞いた" cur={v.askCur.asked} prev={v.askPrev?.asked ?? null} />
              <VolTile label="③ 答えた" cur={v.askCur.answered} prev={v.askPrev?.answered ?? null} />
              <VolTile label="答えるまで（中央値）" cur={v.askCur.latencyMedianH} prev={v.askPrev?.latencyMedianH ?? null} unit="時間" />
              <VolTile label="今の待ち（Needs you）" cur={pend?.n ?? null} />
              <VolTile label={`一番古い待ち（仮の線 ${WAIT_LIMIT_DAYS}日）`} cur={pend?.oldest_days ?? null} unit="日" warn={(pend?.oldest_days ?? 0) > WAIT_LIMIT_DAYS} />
              <VolTile label="答える前に次の問い" cur={v.askCur.superseded} prev={v.askPrev?.superseded ?? null} />
            </div>
          ) : (
            <p className="meta">
              {orcaErr ? `Orca の集計を読めませんでした（${String(orcaErr).slice(0, 80)}）。` : "Orca の集計がまだ届いていません。"}Mac で scripts/jarvis_kpi_decision_volume.py --push を実行すると出ます（朝の Mac 更新で毎日）。
            </p>
          )}
          {v.askCur ? (
            <p className="meta">
              答えた内訳: ボタン {v.askCur.button}・文 {v.askCur.text}・見送り {v.askCur.skipped}。おすすめ通り {v.askCur.recHit}/{v.askCur.recN}（ボタンで答えた問いのうち、おすすめがある物）。
            </p>
          ) : null}
          <KpiSpark
            values={ownerDaily}
            labels={v.days.map(label)}
            texts={ownerDaily.map((x) => `${x}件`)}
            goal={null}
            goalText={null}
            caption="① 松野さんの判断（日ごと・30日）"
          />
          {askDaily.filter((x) => x != null).length >= 2 ? (
            <KpiSpark
              values={askDaily}
              labels={v.days.map(label)}
              texts={askDaily.map((x) => (x == null ? "記録なし" : `${x}件`))}
              goal={null}
              goalText={null}
              caption="③ 聞いた数（日ごと・30日）"
            />
          ) : null}
        </article>

        <article className="kpi-flow-panel">
          <header className="kpi-flow-head">
            <h3>入口別・週の合計</h3>
          </header>
          <table className="prop-event-table">
            <thead>
              <tr>
                <th>① 松野さんの入口</th>
                <th>7日</th>
                <th>前の7日</th>
                <th>30日</th>
              </tr>
            </thead>
            <tbody>
              {ENTRY_ORDER.filter((k) => k !== "other" || v.all.byEntry.other > 0).map((k) => (
                <tr key={k}>
                  <td>{OWNER_ENTRY_LABEL[k]}</td>
                  <td>{v.cur.byEntry[k]}</td>
                  <td>{v.prev.byEntry[k]}</td>
                  <td>{v.all.byEntry[k]}</td>
                </tr>
              ))}
            </tbody>
          </table>
          <p className="meta">
            未接続: Slack・チャットで<strong>聞いた</strong>数（答えは数えているが、問いの記録が無い）／ボットが自分で決めた事後報告は 611（AI 使用率の見張り）と Todoist 片付け等のスクリプトだけが書いていて、ほかのボットは未接続。
          </p>
          <table className="prop-event-table">
            <thead>
              <tr>
                <th>週（月曜〜）</th>
                <th>松野さん</th>
                <th>AI</th>
                <th>割合</th>
                <th>聞いた／答えた</th>
                <th>答えるまで</th>
              </tr>
            </thead>
            <tbody>
              {v.weeks.map((w) => {
                const d = sumDecisions(w.idx.map((i) => v.daily[i]));
                const a = sumAsks(w.idx.map((i) => v.asks[i]));
                const part = w.idx.length < 7;
                return (
                  <tr key={w.week}>
                    <td>
                      {label(w.week)}
                      {part ? `（${w.idx.length}日分）` : ""}
                    </td>
                    <td>{d.owner}</td>
                    <td>{d.ai}</td>
                    <td>{d.share == null ? "—" : `${d.share}%`}</td>
                    <td>{a ? `${a.asked}／${a.answered}${a.days < w.idx.length ? `（${a.days}日分）` : ""}` : "記録なし"}</td>
                    <td>{a?.latencyMedianH == null ? "—" : `${a.latencyMedianH}時間`}</td>
                  </tr>
                );
              })}
            </tbody>
          </table>
          {aiTop.length ? (
            <details className="kpi-flow-bots">
              <summary>② AI の事後報告の主（30日・{aiTop.length}）</summary>
              <table className="prop-event-table">
                <tbody>
                  {aiTop.map(([k, n]) => (
                    <tr key={k}>
                      <td>{k}</td>
                      <td>{n}件</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </details>
          ) : null}
        </article>

        <article className="kpi-flow-panel">
          <header className="kpi-flow-head">
            <h3>⑤ 任せる候補（仮）</h3>
          </header>
          <p className="meta">
            30日のうち、問いの種類ごとに「おすすめの通りに選ばれた率」。件数 {DELEGATE_MIN_N}件以上・率 {DELEGATE_MIN_RATE}%以上（仮の線）を候補にする。候補を出すだけで、任せるかは松野さんが決める（お金・送信・削除など必ず松野さんが決める物は残す）。
          </p>
          {!o?.rec30 ? (
            <p className="meta">Orca の集計がまだ届いていません（未接続）。</p>
          ) : cands.length ? (
            <ol>
              {cands.map((c) => (
                <li key={c.key}>
                  <strong>{c.key}</strong> {c.rate}%（{c.hit}/{c.n}）
                </li>
              ))}
            </ol>
          ) : (
            <p className="meta">線を超える種類はまだありません。</p>
          )}
          {o?.rec30 ? (
            <details className="kpi-flow-bots">
              <summary>種類別・ボット別の全部</summary>
              <table className="prop-event-table">
                <thead>
                  <tr>
                    <th>種類</th>
                    <th>おすすめ通り</th>
                  </tr>
                </thead>
                <tbody>
                  {(o.rec30.kind || []).map((g) => (
                    <tr key={g.key}>
                      <td>{g.key}</td>
                      <td>
                        {recRate(g) ?? "—"}%（{g.hit}/{g.n}）
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
              <table className="prop-event-table">
                <thead>
                  <tr>
                    <th>ボット</th>
                    <th>おすすめ通り</th>
                  </tr>
                </thead>
                <tbody>
                  {(o.rec30.bot || []).map((g) => (
                    <tr key={g.key} className={botCands.some((c) => c.key === g.key) ? "is-ok" : undefined}>
                      <td>{g.key}</td>
                      <td>
                        {recRate(g) ?? "—"}%（{g.hit}/{g.n}）
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
              <p className="meta">種類は問いの文言の型で分ける（scripts/jarvis_kpi_decision_volume.py の KIND_RULES）。「その他」は型が決まらないので候補にしない。</p>
            </details>
          ) : null}
          <p className="meta">データ元: Orca アイテムの問い（recommended）と松野さんの答え。{v.meta?.generated_at ? `集計 ${formatJstYmdHm(v.meta.generated_at)}` : ""}</p>
        </article>
      </div>
    </section>
  );
}

const SIGNALS: KpiSignal[] = ["red", "yellow", "green", "none"];

export default async function KpiPage({ searchParams }: { searchParams: Promise<{ sig?: string; zaim?: string }> }) {
  const sp = await searchParams;
  const filter = SIGNALS.includes(sp.sig as KpiSignal) ? (sp.sig as KpiSignal) : null;
  const zaimOpen = sp.zaim === "open";
  const sb: Sb = createServiceClient() || (await createClient());
  const now = Date.now();
  const weeks9 = lastWeeks(now, 9); // 最後は今週（途中）
  const weeks = weeks9.slice(0, 8); // 済んだ8週
  const since = new Date(Date.parse(`${weeks9[0]}T00:00:00+09:00`)).toISOString();

  const [dec, metaRes, zaimHist, activity, cf, lineHist, integ, voice, flowRes, portHist, hbRes, dealRes, deskRes, extraMetRes, checkinRes, dueRes, repayRes, askRes, todoistRes] = await Promise.all([
    fetchDecisions(sb, since),
    sb.from("sync_meta").select("key,value,updated_at").in("key", ["ai_usage_now", "kpi_zaim_link", "kpi_mac_sources", "finance_pushed_at", "kpi_work_flow", "schedule_watch_meta", "kpi_portability", "kpi_cf_path_settings", "kpi_decision_volume", "kpi_todoist_daily"]),
    sb
      .from("metrics")
      .select("recorded_at,value,payload")
      .eq("metric", "kpi_zaim_link_ok_ratio")
      .eq("entity", "zaim")
      .gte("recorded_at", weeks9[0])
      .order("recorded_at", { ascending: true }),
    sb
      .from("metrics")
      .select("recorded_at,entity,payload")
      .eq("metric", "agent_weekly_activity")
      .gte("recorded_at", new Date(now - 70 * DAY).toISOString().slice(0, 10))
      .limit(1000),
    sb
      .from("metrics")
      .select("recorded_at,entity,value")
      .eq("metric", "cashflow")
      .gte("recorded_at", new Date(now - 220 * DAY).toISOString().slice(0, 10))
      .limit(200),
    sb
      .from("metrics")
      .select("recorded_at,value")
      .eq("metric", "kpi_line_textual_rate")
      .eq("entity", "chrline")
      .gte("recorded_at", weeks9[0])
      .order("recorded_at", { ascending: true }),
    sb
      .from("integrity_checks")
      .select("check_date,check_name,status,created_at,metrics")
      .gte("check_date", new Date(now - 30 * DAY).toISOString().slice(0, 10))
      .order("created_at", { ascending: false })
      .limit(1000),
    sb.from("voice_corrections").select("id", { count: "exact", head: true }).eq("status", "proposed"),
    sb
      .from("metrics")
      .select("recorded_at,entity,payload")
      .eq("metric", "kpi_flow_week")
      .in("entity", ["orca", "todoist"])
      .gte("recorded_at", weeks9[0])
      .order("recorded_at", { ascending: true }),
    sb
      .from("metrics")
      .select("recorded_at,value")
      .eq("metric", "kpi_portability_score")
      .eq("entity", "score")
      .gte("recorded_at", weeks9[0])
      .order("recorded_at", { ascending: true }),
    // アイテム457: 追加の5つの元。バックアップの最終成功（定時の見張り）・買い進めの手数・デスクの確認待ち・Mac から届く値の履歴
    sb
      .from("schedule_heartbeats")
      .select("job_id,day,state,last_result,last_run_at")
      .in("job_id", BACKUP_TARGETS.map((t) => t.id))
      .neq("source", "writer")
      .gte("day", weeks9[0])
      .limit(500),
    fetchDealWeekly(sb, weeks9),
    sb
      .from("triage_items")
      .select("id,lane,kind,subject,from_email,original_body,payload,created_at")
      .eq("status", "pending")
      .in("lane", ["partner", "general"])
      .limit(1000),
    sb
      .from("metrics")
      .select("metric,entity,recorded_at,value")
      .in("metric", ["kpi_wait_median_days", WAIT_ALL_METRIC, "kpi_todoist_overdue", "ai_usage_limit_hits"])
      .gte("recorded_at", weeks9[0])
      .order("recorded_at", { ascending: true }),
    // アイテム458: 週1の1問・見直し待ちの判断の数・全体の返済比率（月1・最新の1件）
    sb.from("owner_weekly_checkin").select("week_start,alloc,space_step").gte("week_start", weeks9[0]).order("week_start", { ascending: true }).limit(40),
    sb
      .from("owner_decisions")
      .select("id", { count: "exact", head: true })
      .lte("review_on", new Date(now + 9 * 3_600_000).toISOString().slice(0, 10))
      .is("reviewed_on", null),
    sb.from("metrics").select("recorded_at,value").eq("metric", "kpi_repayment_ratio").eq("entity", "all").order("recorded_at", { ascending: false }).limit(1),
    // アイテム580 判断の量: Orca の問い・答え（日ごと・Mac の scripts/jarvis_kpi_decision_volume.py）
    sb
      .from("metrics")
      .select("recorded_at,payload")
      .eq("metric", "kpi_decision_ask_day")
      .eq("entity", "orca")
      .gte("recorded_at", lastDays(now, VOL_DAYS)[0])
      .order("recorded_at", { ascending: true })
      .limit(100),
    // アイテム591 Todoist の件数: 残り・新規・処置・期日切れ・30日動きなし（日ごと・Mac の scripts/jarvis_kpi_todoist_daily.py）
    sb
      .from("metrics")
      .select("recorded_at,payload")
      .eq("metric", "kpi_todoist_day")
      .eq("entity", "todoist")
      .gte("recorded_at", lastDays(now, VOL_DAYS)[0])
      .order("recorded_at", { ascending: true })
      .limit(100),
  ]);
  const meta = new Map((metaRes.data || []).map((m) => [m.key as string, m as { value: string; updated_at: string | null }]));

  const cards: KpiCard[] = [];

  /* 1. 判断の割合 */
  {
    const w = decisionWeekly(dec.rows, weeks9);
    const i = weeks.length - 1;
    const lastAt = dec.rows.length ? dec.rows[dec.rows.length - 1].decided_at : null;
    const age = ageLabel(lastAt, now);
    cards.push({
      id: "decision_share",
      name: "判断の割合（松野さん／ボット事後報告）",
      value: dec.error ? "読めない" : w.share[i] == null ? "判断なし" : `${w.share[i]}%`,
      valueLabel: dec.error ? undefined : `ボットが決めて事後報告した割合（先週 ${weeks[i].slice(5).replace("-", "/")}〜）`,
      num: dec.error ? null : w.share[i],
      prev: w.share[i - 1],
      unit: "%",
      better: "up",
      sparkDates: weeks.map((x) => `${x.slice(5).replace("-", "/")}〜`),
      detail: dec.error
        ? `owner_decisions を読めませんでした（${dec.error.slice(0, 60)}）`
        : `松野さん ${w.owner[i]}件・ボット ${w.bot[i]}件`,
      target: "松野さんの判断は舵取りだけに寄せ、聞くまでもない確認を減らす（数の目標は未定）",
      draft: true,
      state: dec.error ? "unconnected" : "draft",
      delta: deltaText(w.share[i], w.share[i - 1], "pt"),
      spark: w.share.slice(0, 8),
      sparkLabel: "ボット事後報告の割合（8週）",
      freshness: dec.error ? "読めない" : `最新の判断 ${age.text}`,
      source: "Supabase owner_decisions（全 surface）",
      definition:
        "ボット＝payload.decided_by が bot か source_detail が script_…。松野さん＝payload の decided_by／source／source_detail が owner（Orca のアイテム・チャット・Slack での答え）、または人が押す入口（slack・loopware・dashboard・kurashift）。どちらとも言えない行（DB トリガー等）は数えない。「時間のうち判断の割合」「聞くまでもない確認の割合」は時間・確認の種類の記録がまだ無く、測れない。",
    });
  }

  /* A. 判断ログの取りこぼし率 */
  {
    const integRows = (integ.data || []) as (IntegrityRow & { metrics?: Record<string, number> })[];
    const un = integRows.filter((r) => r.check_name === "orca_item:unrecorded").sort((a, b) => b.check_date.localeCompare(a.check_date));
    const cur = un[0];
    const prev = un.find((r) => cur && r.check_date <= new Date(Date.parse(`${cur.check_date}T00:00:00Z`) - 7 * DAY).toISOString().slice(0, 10));
    const rate = (r?: { metrics?: Record<string, number> }) => {
      const a = Number(r?.metrics?.answers);
      const u = Number(r?.metrics?.unrecorded);
      return a > 0 && Number.isFinite(u) ? Math.round((1000 * (a - u)) / a) / 10 : null;
    };
    const v = rate(cur);
    const zero = integRows.filter((r) => r.check_date === cur?.check_date && r.check_name.startsWith("owner_decisions:") && r.status !== "ok");
    const daysAsc = [...un].reverse().slice(-14);
    cards.push({
      id: "decision_capture",
      name: "判断ログの取りこぼし率",
      value: v == null ? "未接続" : `${v}%`,
      valueLabel: v == null ? undefined : "アイテムの答えが判断ログに残った割合",
      num: v,
      prev: rate(prev),
      unit: "%",
      digits: 1,
      better: "up",
      goal: 100,
      sparkDates: daysAsc.map((r) => r.check_date.slice(5).replace("-", "/")),
      detail: cur
        ? `${cur.check_date} の点検: 答え ${cur.metrics?.answers ?? "—"}件・未記録 ${cur.metrics?.unrecorded ?? "—"}件。` +
          (zero.length ? ` 判断ログが0件の入口: ${zero.map((z) => entryLabel(z.check_name.replace("owner_decisions:", ""))).join("・")}` : "")
        : "アイテムの答えの点検結果がまだありません",
      target: "取りこぼし 0（記録率 100%）。Slack・Orca チャットの分とボット別は未接続",
      draft: true,
      state: v == null ? "unconnected" : v >= 100 ? "ok" : "behind",
      issue: v != null && zero.length ? `判断ログが0件の入口が ${zero.length}つ（取りこぼしの疑い）` : null,
      delta: deltaText(v, rate(prev), "pt", 1),
      spark: daysAsc.map((r) => rate(r)),
      sparkLabel: "アイテムの答えの記録率（日ごと）",
      freshness: cur ? `点検 ${cur.check_date}` : "点検なし",
      stale: !cur || Date.parse(`${cur.check_date}T00:00:00+09:00`) < now - 2 * DAY,
      source: "Supabase integrity_checks（scripts/jarvis_record_health_watch.py・毎朝）",
      definition:
        `入口の内部名: ${zero.map((z) => z.check_name.replace("owner_decisions:", "")).join("・") || "—"}（integrity_checks の owner_decisions:〈入口〉）。` +
        "Orca アイテムでの松野さんの答えのうち、判断ログ（owner_decisions）に残った割合。目標割れ／達成はこの記録率だけで決め、入口ごとの0件は「あわせて見る条件」として 🟡 注意にする。Slack・Orca チャットでの判断は分母（下した判断の数）がまだ数えられず未接続。入口ごとに判断ログが0件の日は「取りこぼしの疑い」として横に出す。全ボット・スペシャリスト別は、答えの記録にボット名を足してから。安定したら卒業の印（lib/kpi.ts の GRADUATED）で外し、記録は続ける。",
      href: "/agent-team",
    });
  }

  /* C. 判断の量（アイテム580） */
  const vol = (() => {
    const days = lastDays(now, VOL_DAYS);
    const daily = dailyDecisions(dec.rows, days);
    const asks = askSeries((askRes.data || []) as { recorded_at: string; payload: AskDay | null }[], days);
    return {
      days,
      daily,
      asks,
      meta: parseVolumeMeta(meta.get("kpi_decision_volume")?.value),
      cur: sumDecisions(daily.slice(-7)),
      prev: sumDecisions(daily.slice(-14, -7)),
      all: sumDecisions(daily),
      askCur: sumAsks(asks.slice(-7)),
      askPrev: sumAsks(asks.slice(-14, -7)),
      weeks: weekBuckets(days),
      askError: askRes.error?.message ?? null,
    };
  })();
  {
    const pend = vol.meta?.orca?.pending;
    const orcaOk = vol.meta?.orca?.ok !== false && !!vol.meta?.orca;
    const age = ageLabel(vol.meta?.generated_at ?? null, now);
    const a = vol.askCur;
    cards.push({
      id: "decision_volume",
      name: "判断の量（松野さん／AI・直近7日）",
      value: dec.error ? "読めない" : `${vol.cur.owner}件`,
      valueLabel: dec.error ? undefined : "松野さんの判断（直近7日・全入口）",
      num: dec.error ? null : vol.cur.owner,
      prev: dec.error ? null : vol.prev.owner,
      unit: "件",
      sparkDates: vol.days.map((d) => d.slice(5).replace("-", "/")),
      spark: dec.error ? [] : vol.daily.map((d) => d.owner),
      sparkLabel: "松野さんの判断（日ごと・30日）",
      detail: dec.error
        ? `owner_decisions を読めませんでした（${dec.error.slice(0, 60)}）`
        : `AI の事後報告 ${vol.cur.ai}件・松野さんの割合 ${vol.cur.share ?? "—"}%。` +
          (a ? `聞いた ${a.asked}・答えた ${a.answered}・答えるまで中央値 ${a.latencyMedianH ?? "—"}時間。` : "聞いた数は未接続。") +
          (pend ? `今の待ち ${pend.n}件（一番古い ${pend.oldest_days ?? "—"}日）` : ""),
      target: `仮: 待ち ${WAIT_LIMIT_DAYS}日超 0件・答えるまで中央値 24時間以内。数の多さは良し悪しにしない（土曜の KPI 見直しで決める）`,
      draft: true,
      state: dec.error ? "unconnected" : "draft",
      issue: pend && pend.over3 > 0 ? `${WAIT_LIMIT_DAYS}日を超えた待ち ${pend.over3}件（一番古い ${pend.oldest_days}日）` : null,
      delta: dec.error ? null : deltaText(vol.cur.owner, vol.prev.owner, "件"),
      deltaLabel: "前の7日比",
      freshness: orcaOk ? `Orca の集計 ${age.text}` : "Orca の集計なし",
      stale: !orcaOk || (age.hours ?? 99) > 36,
      source: "Supabase owner_decisions（全入口）＋ metrics kpi_decision_ask_day／sync_meta kpi_decision_volume（Mac の scripts/jarvis_kpi_decision_volume.py・朝の Mac 更新）",
      definition:
        "多いほど良い数ではない。松野さんの判断＝判断ログで松野さんの答えと分かる行（入口: アイテムのボタン・アイテムの文・Slack／Watch DM・チャット・画面のボタン）。AI の事後報告＝decided_by が bot か source_detail が script_… の行（主は社員番号・出どころ）。どちらとも言えない行は数えない。聞いた＝Orca アイテムでボットが出したボタン付きの問い（Slack・チャットで聞いた分は未接続）。待ち＝今 Needs you のアイテム。内訳と任せる候補は下の「判断の量」。",
      href: "/kpi#decision-volume",
    });
  }

  /* C2. Todoist の件数（アイテム591） */
  const tdv = (() => {
    const days = lastDays(now, VOL_DAYS);
    const series = todoistSeries((todoistRes.data || []) as { recorded_at: string; payload: TodoistDay | null }[], days);
    return {
      days,
      series,
      meta: parseTodoistMeta(meta.get("kpi_todoist_daily")?.value),
      s7: sumTodoist(series.slice(-7)),
      p7: sumTodoist(series.slice(-14, -7)),
      s30: sumTodoist(series),
      error: todoistRes.error?.message ?? null,
    };
  })();
  {
    const t = tdv.series[tdv.series.length - 1];
    const age = ageLabel(tdv.meta?.generated_at ?? null, now);
    const rem = tdv.series.map((x) => (x ? x.remaining : null));
    const cur = t?.remaining ?? tdv.meta?.today?.remaining ?? null;
    cards.push({
      id: "todoist_counts",
      name: "Todoist の件数（残り・新規・処置）",
      value: tdv.error ? "読めない" : cur == null ? "未接続" : `${cur}件`,
      valueLabel: cur == null ? undefined : "開いているタスク（残り）",
      num: cur,
      prev: tdv.series.length > 7 ? (tdv.series[tdv.series.length - 8]?.remaining ?? null) : null,
      unit: "件",
      better: "down",
      sparkDates: tdv.days.map((d) => d.slice(5).replace("-", "/")),
      spark: rem,
      sparkLabel: "残り（日ごと・30日。過去の日はさかのぼり）",
      detail: tdv.error
        ? `読めませんでした（${tdv.error.slice(0, 60)}）`
        : (t ? `今日: 新規 ${t.added}・完了 ${sumWho(t.completed)}・削除 ${sumWho(t.deleted)}・期日切れ ${t.overdue ?? "—"}・30日動きなし ${t.stale30 ?? "—"}。` : "今日の記録なし。") + netLine(tdv.s7, "7日"),
      target: `仮: 7日で 新規−処置 が ${NET_LIMIT_7D} 以下（残りを増やさない）。線は土曜の KPI 見直しで決める`,
      draft: true,
      state: tdv.error || cur == null ? "unconnected" : "draft",
      issue: tdv.s7 && tdv.s7.net > NET_LIMIT_7D ? `7日で残りが ${tdv.s7.net}件 増えた` : null,
      delta: tdv.s7 ? deltaText(tdv.s7.net, tdv.p7?.net ?? null, "件") : null,
      deltaLabel: "新規−処置（7日・前の7日比）",
      freshness: tdv.meta?.generated_at ? `集計 ${age.text}` : "集計なし",
      stale: !tdv.meta?.generated_at || (age.hours ?? 99) > 36,
      source: "metrics kpi_todoist_day／sync_meta kpi_todoist_daily（Mac の scripts/jarvis_kpi_todoist_daily.py・朝の Mac 更新。Todoist API v1 の読み取りだけ）",
      definition:
        "残り＝開いているタスク（サブタスク含む・全プロジェクト）。今日は API の実数、過去の日は「今の実数 − その後の新規 ＋ その後の処置」でさかのぼった値（プロジェクト間の移動は反映されない近似）。新規＝その日に入った数。処置＝完了と削除を分け、誰が閉じたか（本人の画面・松野さんのトークンのスクリプト・Jarvis 分身のトークン）も分ける。期日切れ＝期日が今日より前。30日動きなし＝最後の更新が30日より前（今日の値だけ）。題名などの中身は保存しない。",
      href: "/kpi#todoist-counts",
    });
  }

  /* B. 停滞（アイテム362 で協議中） */
  cards.push({
    id: "stall",
    name: "停滞：気づいてから解決までの日数",
    value: "準備中",
    detail:
      "型ごとに分けて出す予定: ①AI が調べて解決できた ②何度も言われていたのに気づけなかった ③松野さん本人がやっているが進まない。ずっと止まっている物は別枠。",
    target: "型ごとの日数を下げる（数はアイテム362 の4者協議で決める）",
    draft: true,
    state: "preparing",
    delta: null,
    spark: [],
    freshness: "—",
    source: "未定（アイテム362 で判断ログと合わせて決める）",
    definition:
      "仮の定義: 気づいた日＝最初に話題・アイテム・判断ログに出た日、解決＝アイテム完了か判断ログの take。①②③の分け方と「ずっと止まっている」の線（例: 30日動きなし）はアイテム362 で決まり次第差し替える。",
  });

  /* 3. 社員づくりのペース */
  {
    const pw = paceWeekly((changesData as { weeks: ChangeWeek[] }).weeks, 8);
    const last = pw[pw.length - 1];
    const prev = pw[pw.length - 2];
    const sum = last ? last.created + last.promoted : null;
    cards.push({
      id: "agent_pace",
      name: "社員づくりのペース",
      value: last ? `${last.created + last.promoted}件` : "読めない",
      valueLabel: last ? `新規 ${last.created}体＋運用格上げ ${last.promoted}件（${last.week.slice(5).replace("-", "/")}〜${last.end.slice(5).replace("-", "/")}）` : undefined,
      num: last ? last.created + last.promoted : null,
      prev: prev ? prev.created + prev.promoted : null,
      unit: "件",
      better: "up",
      goal: 2,
      sparkDates: pw.map((x) => `${x.week.slice(5).replace("-", "/")}〜`),
      target: "週に新規1体・運用格上げ1件",
      state: sum == null ? "unconnected" : sum >= 2 ? "ok" : "behind",
      issue: last && sum != null && sum >= 2 && (last.created < 1 || last.promoted < 1) ? `${last.created < 1 ? "新規" : "運用格上げ"}が 0件（目標は両方 1件以上）` : null,
      delta: last && prev ? `新規 ${deltaText(last.created, prev.created) ?? "—"}・格上げ ${deltaText(last.promoted, prev.promoted) ?? "—"}` : null,
      detail: last && prev ? `前週比の内訳: 新規 ${deltaText(last.created, prev.created) ?? "—"}・格上げ ${deltaText(last.promoted, prev.promoted) ?? "—"}` : undefined,
      spark: pw.map((w) => w.created + w.promoted),
      sparkLabel: "新規＋格上げ（週）",
      freshness: last ? `${last.end} までの週` : "—",
      source: "data/agentTeamChanges.json（agents_registry.yaml と config/orca_bots.json の週ごとの差・scripts/agent_team_weekly_changes.py）",
      definition:
        "新規＝registry に社員が増えた数＋Orca のボット（大佐・隊長・スペシャリスト）が増えた数（config/orca_bots.json の履歴）。運用格上げ＝段階が「運用確認」か「運用」へ上がった数（定義案）。週は月曜始まり（日本時間）。",
      href: "/agent-team",
    });
  }

  /* 追加の5つの共通の元（アイテム457） */
  const extraMet = (extraMetRes.data || []) as { metric: string; entity: string; recorded_at: string; value: number }[];
  const sparkDatesW = weeks9.map((x) => `${x.slice(5).replace("-", "/")}の週`);

  /* 4. AI 使用量 */
  {
    const m = meta.get("ai_usage_now");
    const p = parseAiUsage(m?.value);
    if (!p) {
      cards.push({
        id: "ai_usage",
        name: "AI 使用量",
        value: "未接続",
        target: "取得失敗・古い値 0",
        state: "unconnected",
        delta: null,
        spark: [],
        freshness: "値なし",
        source: "sync_meta.ai_usage_now",
        definition: "Mac の scripts/jarvis_ai_usage_snapshot.py --push が写す値。",
        href: "/ai-usage",
      });
    } else {
      const rows = viewRows(p, now);
      const failed = rows.filter((r) => r.used_percent == null).length;
      const stale = rows.filter((r) => r.used_percent != null && r.stale).length;
      const main: Record<string, string> = { claude: "weekly", codex: "weekly", cursor: "monthly" };
      const mains = rows.filter((r) => main[r.agent] === r.window && r.used_percent != null);
      // 上限に当たった回数（Claude Code・直近7日・metrics ai_usage_limit_hits＝scripts/jarvis_ai_usage_weekly.py）。新カードにせずここへ足す
      const hitWeeks = limitHitsWeekly(extraMet.filter((r) => r.metric === "ai_usage_limit_hits").map((r) => ({ recorded_at: r.recorded_at, value: r.value })), weeks9);
      const hitNow = hitWeeks[hitWeeks.length - 1] ?? hitWeeks.slice(0, -1).reverse().find((v) => v != null) ?? null;
      const hitText = extraMetRes.error
        ? "上限に当たった回数: 取得失敗"
        : hitNow == null
          ? "上限に当たった回数: 記録なし"
          : `上限に当たった回数（Claude Code・直近7日）: ${hitNow}回。週ごと: ${hitWeeks.map((v, i) => `${sparkDatesW[i].slice(0, -2)} ${v ?? "—"}`).slice(-4).join("・")}`;
      cards.push({
        id: "ai_usage",
        name: "AI 使用量",
        value: `${failed + stale}枠`,
        valueLabel: `読めない・古い枠（全${rows.length}枠中。読めない ${failed}・古い ${stale}）`,
        num: failed + stale,
        unit: "枠",
        better: "down",
        goal: 0,
        detail: `今の使用率: ${mains.map((r) => `${r.agent_label} ${Math.round(r.used_percent as number)}%${r.stale ? "（古い）" : ""}`).join("・")}。${hitText}`,
        issue: typeof hitNow === "number" && hitNow > 0 ? `使用量の上限に当たった ${hitNow}回（直近7日・目標 0）` : null,
        target: "取得失敗・古い値 0。使用率とペースは AI 使用量の画面の判断どおり",
        state: failed + stale === 0 ? "ok" : "behind",
        delta: null,
        // 読めない枠の数は今の値しか残らない。別の物差し（使用率）の線は混ぜない
        spark: [],
        freshness: `写し ${formatJstYmdHm(p.generated_at)}`,
        stale: ageLabel(p.generated_at, now).hours != null && (ageLabel(p.generated_at, now).hours as number) > 6,
        source: "sync_meta.ai_usage_now（scripts/jarvis_ai_usage_snapshot.py）",
        definition: "4者の枠ごとの使用率。値が無い枠＝取得失敗、3時間より古い値＝古い。前週比は週枠の最大で /ai-usage を見る。上限に当たった回数＝Claude Code が5時間・7日の枠に当たった回数（直近7日・目標 0・当たった時は 🟡）。他の3者は回数をまだ数えていない。",
        href: "/ai-usage",
      });
    }
  }

  /* 5. 定時実行の健全さ — 出どころは「定時の見張り」（sync_meta.schedule_watch_meta・30分ごと）。まだ記録が無い時だけ、下の週1回の数え方で出す */
  const swMeta = parseSwMeta(meta.get("schedule_watch_meta")?.value);
  const swDaily = dailyGreenRate(swMeta.daily);
  if (swDaily.length) {
    const daily = swDaily;
    const today = daily[daily.length - 1];
    const prevDay = daily[daily.length - 2];
    const c = today.counts;
    const swStale = swIsStale(swMeta.collected_at, now);
    const bad = c.black + c.red;
    cards.push({
      id: "schedule_health",
      name: "定時実行の健全さ",
      value: swStale ? "収集が停止" : today.rate != null ? `${today.rate}%` : "—",
      valueLabel: swStale ? undefined : "見張っている定時のうち 🟢 の割合",
      num: swStale ? null : today.rate,
      prev: prevDay?.rate ?? null,
      unit: "%",
      digits: 1,
      better: "up",
      goal: 95,
      sparkDates: daily.map((x) => x.day.slice(5).replace("-", "/")),
      detail: summaryLine(c),
      target: "⚫止まり 0・🔴異常 0（🟢 95%以上）",
      draft: true,
      state: swStale ? "unconnected" : bad === 0 && (today.rate ?? 0) >= 95 ? "ok" : "behind",
      issue: swStale
        ? "Mac の収集が2時間以上止まっています"
        : bad || c.yellow
          ? `⚫止まり ${c.black}本・🔴異常 ${c.red}本・🟡空振りの疑い ${c.yellow}本`
          : null,
      delta: prevDay && today.rate != null && prevDay.rate != null ? deltaText(today.rate, prevDay.rate, "pt", 1) : null,
      deltaLabel: "前日比",
      spark: daily.map((x) => x.rate),
      sparkLabel: "🟢 の割合（日）",
      freshness: swMeta.collected_at ? `収集 ${formatJstYmdHm(swMeta.collected_at)}` : "—",
      stale: swStale,
      source: "sync_meta.schedule_watch_meta と schedule_heartbeats（Mac が30分ごとに Orca 定時・GitHub・launchd を外から集める scripts/jarvis_schedule_watch.py）",
      definition:
        "全室の定時を1本ずつ 🟢異常なし／🟡空振りの疑い／🔴異常・失敗／⚫止まり／⚪見張りなし に分ける。割合は ⚪ を除いた本数のうちの 🟢。押すと定時ごとの一覧。",
      href: "/schedule-watch",
    });
  } else {
    const h = scheduleHealth((activity.data || []) as ActivityMetricRow[]);
    const last = h[h.length - 1];
    const prev = h[h.length - 2];
    const ok = last && last.rate != null && last.rate >= 95 && last.fail === 0 && last.missed === 0;
    cards.push({
      id: "schedule_health",
      name: "定時実行の健全さ",
      value: last ? `${last.rate ?? "—"}%` : "未接続",
      valueLabel: last ? "予定どおり走った割合" : undefined,
      num: last?.rate ?? null,
      prev: prev?.rate ?? null,
      unit: "%",
      digits: 1,
      better: "up",
      goal: 95,
      sparkDates: h.map((x) => `${x.day.slice(5).replace("-", "/")}まで`),
      detail: last ? `予定がある社員 ${last.agents}体・予定 ${last.exp}回のうち ${last.ran}回（${last.day} までの1週）` : undefined,
      target: "走った割合 95%以上・失敗 0・走らなかった社員 0",
      draft: true,
      state: !last || last.rate == null ? "unconnected" : last.rate >= 95 ? "ok" : "behind",
      issue: last && !ok && (last.fail || last.missed) ? `失敗 ${last.fail}回・走らなかった社員 ${last.missed}体（目標は 0）` : null,
      delta: last && prev ? deltaText(last.rate, prev.rate, "pt", 1) : null,
      spark: h.map((x) => x.rate),
      sparkLabel: "走った割合（週）",
      freshness: last ? `集計 ${last.day}` : "—",
      stale: !last || Date.parse(`${last.day}T00:00:00+09:00`) < now - 9 * DAY,
      source: "metrics agent_weekly_activity（土曜の scripts/jarvis_agent_weekly_activity.py。GHA・launchd・Slack を数える）",
      definition:
        "予定回数（expected）がある社員だけで、走った割合＝Σmin(実行,予定)÷Σ予定、失敗＝Σfail、走らなかった＝予定があるのに実行0の社員数。Orca automations の runs と jarvis_ops_fail_watch の失敗はまだ入っていない。",
      href: "/agent-team",
    });
  }

  /* 6. 通勤ブリーフ */
  cards.push({
    id: "commute_brief",
    name: "通勤ブリーフ：話した件数÷載せた件数",
    value: "未接続",
    target: "未定",
    draft: true,
    state: "unconnected",
    delta: null,
    spark: [],
    freshness: "—",
    source: "未接続（Slack のまとめ行に「載せた件数・話した件数」が数字で残っていない）",
    definition: "ブリーフに載せた件数と、車で実際に話した件数（判断ログ commute_voice か要約）を毎日残せば出せる。",
  });

  /* C. 車で話したデイリーログ */
  {
    const days = diaryDays((integ.data || []) as IntegrityRow[], now, 14);
    const have = days.filter((d) => diaryScore(d) != null);
    const avg = diaryAverage(days);
    const miss = days.filter((d) => d.mac === "miss" || d.drive === "miss");
    const none = days.length - have.length;
    cards.push({
      id: "daily_log",
      name: "車で話したデイリーログ",
      value: avg != null ? `${avg}%` : "未接続",
      valueLabel: avg != null ? `直近14日の1日平均（両方に残った日 ${have.length - miss.length}/${have.length}日）` : undefined,
      num: avg,
      unit: "%",
      digits: 0,
      better: "up",
      goal: 100,
      sparkDates: days.map((x) => x.day.slice(5).replace("-", "/")),
      detail:
        `直近14日でログがあった日 ${have.length}日・無かった日 ${none}日。` +
        (miss.length ? ` 欠け: ${miss.map((d) => `${d.day.slice(5)}（${d.mac === "miss" ? "Mac" : ""}${d.drive === "miss" ? " Drive" : ""}）`).join("・")}` : ""),
      target: "話した日は毎日 Mac（Obsidian）に残り、Drive 経由で iPhone から見られる",
      draft: true,
      state: !have.length ? "unconnected" : miss.length ? "behind" : "ok",
      delta: null,
      // 大きな数字はこの線の平均（同じ物差し・%）
      spark: days.map(diaryScore),
      sparkLabel: "日ごと（100＝Mac と iPhone 両方・50＝片方・0＝どちらも無し）",
      freshness: have.length ? `最新のログ ${have[have.length - 1].day}` : "—",
      source: "Supabase integrity_checks の diary:〈日〉:mac／:drive（scripts/jarvis_record_health_watch.py）",
      definition:
        "Mac＝Obsidian の保管庫に日記ファイルがある（Obsidian に入った）。iPhone で見られる＝Google Drive 同期（OGD）の索引に載っている。点検の行が無い日は「ログ無し」で平均に入れない。大きい数字は日ごとの点（両方=100%・片方=50%・どちらも無し=0%）の直近14日の平均。話したのに残らなかった日と、話していない日はまだ区別できない。",
    });
  }

  /* 7. 大家業 CF */
  {
    const mon = monthlyCf((cf.data || []) as CfRow[], now, 6);
    const last = mon[mon.length - 1];
    const prev = mon[mon.length - 2];
    const fin = meta.get("finance_pushed_at");
    // 目標への道筋（アイテム458 B）。1件あたりの CF の目安は設定値（Supabase の sync_meta）。公開リポには書かない
    const perDeal = (() => {
      try {
        const v = meta.get("kpi_cf_path_settings")?.value;
        const n = v ? Number((JSON.parse(v) as { per_deal_cf_yen?: number }).per_deal_cf_yen) : NaN;
        return Number.isFinite(n) && n > 0 ? n : null;
      } catch {
        return null;
      }
    })();
    const path = cfPath(mon.map((x) => x.sum), last?.ym ?? null, CF_TARGET_YEN, perDeal);
    const etaText =
      path.kind === "reached"
        ? "目標に届いています"
        : path.kind === "eta"
          ? `今のペース（直近${mon.length}か月の傾き）だと ${path.eta}ごろ。目標は ${CF_PATH_TARGET_YEARS}（3〜4年）`
          : path.kind === "flat"
            ? `今のペースでは届かない（直近${mon.length}か月が横ばい〜下向き）。目標は ${CF_PATH_TARGET_YEARS}`
            : "見込みは出せない（済んだ月が3か月に満たない）";
    const dealsText = path.kind === "reached" ? "" : path.deals != null ? `・あと ${path.deals}件（足りない ${yen(path.gap as number)}÷1件の目安）` : "・あと何件: 1件あたりの目安が未設定";
    cards.push({
      id: "landlord_cf",
      name: "大家業：月 CF",
      value: last ? yen(last.sum) : "未接続",
      valueLabel: last ? `${last.ym} の法人＋個人の手残り${last.complete ? "" : "（片方だけ）"}` : undefined,
      num: last ? last.sum : null,
      prev: prev ? prev.sum : null,
      unit: "円",
      better: "up",
      goal: CF_TARGET_YEN,
      sparkDates: mon.map((x) => x.ym),
      detail: last ? `${etaText}${dealsText}` : undefined,
      target: `月 ${yen(CF_TARGET_YEN)}（${CF_PATH_TARGET_YEARS}までに）`,
      state: !last ? "unconnected" : last.sum >= CF_TARGET_YEN ? "ok" : "behind",
      delta: last && prev ? deltaText(last.sum, prev.sum, "円") : null,
      deltaLabel: "前月比",
      spark: mon.map((x) => x.sum),
      sparkLabel: "月 CF（6か月）",
      freshness: fin?.value ? `財務の写し ${formatJstYmdHm(String(fin.value))}` : "写しの時刻なし",
      source: "metrics cashflow（Zaim CSV から法人・個人別。/metrics と同じ）。1件あたりの目安は sync_meta kpi_cf_path_settings（設定値）",
      definition:
        "法人と個人の手残り（cashflow）の合計。今月は途中なので外し、済んだ月の最新で見る。道筋＝済んだ月（最大6か月）の傾き（最小二乗）で目標に届く月を見積もる。あと何件＝足りない額÷1件あたりの CF の目安（設定値・Mac の scripts/jarvis_owner_checkin.py cf-setting で置く。未設定なら出さない）。",
      href: "/metrics",
    });
  }

  /* 8. Zaim 連携（分母＝画面の全口座） */
  let zaim: ZaimKpi | null = null;
  {
    const m = meta.get("kpi_zaim_link");
    zaim = parseZaimKpi(m?.value);
    const pts = ((zaimHist.data || []) as { recorded_at: string; value: number; payload?: { basis?: string } | null }[])
      // 2026-12-08 に分母を名簿14口座→画面の全口座へ改めた。古い数え方の値は推移に混ぜない
      .filter((r) => r.payload?.basis === "screen_all_v2")
      .map((r) => ({ day: r.recorded_at, value: Number(r.value) }));
    const k = zaim?.kpi;
    const top = (zaim?.top_stopped || []).slice(0, 3);
    cards.push({
      id: "zaim_link",
      name: "Zaim 連携：正常な口座の割合",
      value: k?.ok_ratio != null ? `${k.ok_ratio}%` : "未接続",
      valueLabel: k?.ok_ratio != null ? `正常な口座 ${k.ok}/${k.linkable}` : undefined,
      num: k?.ok_ratio ?? null,
      prev: valueDaysAgo(pts, now, 7),
      unit: "%",
      digits: 1,
      better: "up",
      goal: 100,
      sparkDates: weeks9.map((x) => `${x.slice(5).replace("-", "/")}の週`),
      needsOwner: k && ((k.needs_decision ?? 0) > 0 || (k.owner_actions ?? 0) > 0)
        ? `松野さんの判断・操作待ち: 要判断 ${k.needs_decision ?? 0}件・操作 ${k.owner_actions ?? 0}件・口座ごとの直し方を開く`
        : null,
      detail: k
        ? `正常 ${k.ok}・止まり ${k.stopped}・手動のみ ${k.manual_only ?? "—"}・長期停止 ${k.long_dead ?? "—"}・要判断 ${k.needs_decision ?? "—"}` +
          (k.excluded ? `・分母外 ${k.excluded}` : "") +
          (k.hidden_status === "ok" || k.hidden ? `・除外（非表示）${k.hidden ?? 0}` : "") +
          (k.hidden_status !== "ok" ? "・非表示は読めない（分母に入ったまま）" : "") +
          (top.length ? `。止まりの長い順: ${top.map((t) => `${t.name}（${t.days != null ? Math.round(t.days) : "—"}日）`).join("・")}` : "") +
          (zaim?.decisions_error ? `。決めた区分を読めませんでした（${zaim.decisions_error}）` : "")
        : "Mac からの写しがまだ届いていません（送り方は定義の中）",
      target: "全口座 100% 正常・止まり 0・要判断 0",
      state: zaimState(k),
      delta: k?.ok_ratio != null ? deltaText(k.ok_ratio, valueDaysAgo(pts, now, 7), "pt", 1) : null,
      spark: weeklyLast(pts, weeks9),
      sparkLabel: "正常の割合（週の最後の値）",
      freshness: zaim ? `判定 ${formatJstYmdHm(zaim.generated_at)}` : "—",
      stale: !zaim || (ageLabel(zaim.generated_at, now).hours ?? 99) > 36,
      source: "sync_meta.kpi_zaim_link と metrics kpi_zaim_link_ok_ratio（scripts/jarvis_zaim_link_kpi.py・毎日 12:00 の CSV 取込みの後）",
      definition:
        "分母＝Zaim の連携設定ページの全口座（＋名簿にあるが画面で個別に見えない口座）−既知の連携不可−Zaim で非表示の口座−松野さんが「解除」と決めた口座。正常＝更新が閾値内の口座と「手動で続ける」と決めた口座。手動のみ・長期停止は松野さんが決めるまで分母に入れたまま「要判断」。名簿（監視の対象）に無い口座は自動で「名簿外」と数える。決めた区分は Mac の非公開ファイル .jarvis_state/zaim_link_decisions.private.json。送り方: Mac の scripts/jarvis_zaim_link_kpi.py --push。",
      href: "/kpi?zaim=open#zaim-detail",
    });
  }

  /* G. 人に渡せる作り（アイテム455） */
  let port: PortabilityKpi | null = null;
  {
    port = parsePortabilityKpi(meta.get("kpi_portability")?.value);
    const pts = ((portHist.data || []) as { recorded_at: string; value: number }[]).map((r) => ({ day: r.recorded_at, value: Number(r.value) }));
    const score = port?.score ?? null;
    cards.push({
      id: "portability",
      name: "人に渡せる作り（個人の値が分かれているか）",
      value: score == null ? "未接続" : `${score}点`,
      valueLabel: score == null ? undefined : "0〜100（0.4×直書きゼロのファイル＋0.3×設定の一覧化＋0.3×渡す手順）",
      num: score,
      prev: valueDaysAgo(pts, now, 7),
      unit: "点",
      digits: 1,
      better: "up",
      goal: PORTABILITY_GOAL,
      sparkDates: weeks9.map((x) => `${x.slice(5).replace("-", "/")}の週`),
      detail: port
        ? `直書き ${port.A_hardcoded}件（少ないほど良い）・直書きゼロのファイル ${port.B_clean_file_pct ?? "—"}%・設定の一覧化 ${port.C_listed_pct ?? "—"}%・渡す手順 ${port.D_handover_pct ?? "—"}%` +
          (port.unmeasured.length ? `。未計測: ${port.unmeasured.join("・")}` : "")
        : "Mac からの写しがまだ届いていません（送り方は定義の中）",
      target: `2027-03 までに ${PORTABILITY_GOAL}点（直書きゼロのファイル 85%・設定の一覧化 95%・渡す手順 60%・直書き 600件以下）。2026-12-12 松野さん決定`,
      state: score == null ? "unconnected" : score >= PORTABILITY_GOAL ? "ok" : "behind",
      delta: score != null ? deltaText(score, valueDaysAgo(pts, now, 7), "点", 1) : null,
      spark: weeklyLast(pts, weeks9),
      sparkLabel: "まとめの点（週の最後の値）",
      freshness: port ? `計測 ${formatJstYmdHm(port.generated_at)}` : "—",
      stale: !port || (ageLabel(port.generated_at, now).hours ?? 99) > 48,
      source: "sync_meta.kpi_portability と metrics kpi_portability_score（Mac の朝の更新が scripts/jarvis_portability_scan.py --push で毎日）",
      definition:
        "個人の値（ホームの絶対パス・メール・電話・Slack/Supabase/Drive の ID・本人家族会社の名前・住所・会員番号）がコードに直書きされていないかを数える。照合する個人の値の一覧は公開リポに置かず、Mac の .env.jarvis_private と私的リポから読む。画面・ログに出すのは件数・パス・種類だけで、当たった値は出さない。A 直書き件数（行×種類）／B 直書きゼロのコードファイルの割合／C コードが読む個人の値の変数のうち見本ファイル（config/personal.example.env）に載っている割合／D 社員・スキル・アプリの資料のうち「人に渡す時に変える所」「入れる物の一覧」の節を両方持つ割合。点＝0.4×B＋0.3×C＋0.3×D。目標は 2026-12-12 に松野さんが決定（2027-03 までに 80点・B 85%・C 95%・D 60%・A 600件以下）。書き方の手本: docs/人に渡せる作り_書き方の手本_20261212.md。",
      href: "/kpi#portability-detail",
    });
  }

  /* D. 大きなプロジェクト */
  const mac = (() => {
    try {
      const v = meta.get("kpi_mac_sources")?.value;
      return v ? (JSON.parse(v) as { generated_at: string; line?: Record<string, unknown>; projects?: ProjectProgress[]; projects_error?: string; wait?: { orca_days?: number[]; orca_n?: number } }) : null;
    } catch {
      return null;
    }
  })();
  const projects = mac?.projects || [];
  const projDecisions = new Map<string, number>();
  if (projects.length) {
    await Promise.all(
      projects.map(async (p) => {
        if (!p.item_numbers?.length) return;
        const { count } = await sb
          .from("owner_decisions")
          .select("id", { count: "exact", head: true })
          .in("payload->>item_number", p.item_numbers.map(String));
        projDecisions.set(p.id, count ?? 0);
      }),
    );
  }
  if (!projects.length) {
    cards.push({
      id: "project_progress",
      name: "大きなプロジェクトの進捗",
      value: "未接続",
      detail: mac?.projects_error ? `Orca のアイテムを読めませんでした（${mac.projects_error.slice(0, 60)}）` : "Mac からの写しがまだ届いていません（送り方は定義の中）",
      target: "完了の見込みが出ていて、遅れていない",
      draft: true,
      state: "unconnected",
      delta: null,
      spark: [],
      freshness: mac ? `写し ${formatJstYmdHm(mac.generated_at)}` : "—",
      source: "Orca のアイテム（config/kpi_projects.json の入口）",
      definition: "入口のアイテムと、その番号・名前に触れているアイテムを数える。送り方: Mac の scripts/jarvis_kpi_mac_push.py --push。",
    });
  }
  for (const p of projects) {
    const nDec = projDecisions.get(p.id);
    cards.push({
      id: `project_${p.id}`,
      name: `プロジェクト：${p.name}`,
      value: p.anchor_found ? `残り ${p.remaining}` : "入口のアイテムが見つからない",
      valueLabel: p.anchor_found ? `済み ${p.done}・ここ14日で ${p.done_14d}件済み` : undefined,
      num: p.anchor_found ? p.remaining : null,
      unit: "件",
      better: "down",
      detail:
        `完了の見込み: ${projectEta(p, now)}。最後に動いた日 ${p.last_moved_at ? p.last_moved_at.slice(0, 10) : "—"}。` +
        ` 判断ログ ${nDec ?? "—"}件（アイテム ${p.item_numbers.join("・") || "—"}）`,
      target: "完了の見込みが出ていて、14日以上止まらない",
      draft: true,
      state: !p.anchor_found ? "unconnected" : p.anchor_status === "done" ? "ok" : "draft",
      delta: p.done_14d ? `ここ14日で ${p.done_14d}件済み` : null,
      spark: [],
      freshness: mac ? `写し ${formatJstYmdHm(mac.generated_at)}` : "—",
      stale: !mac || (ageLabel(mac.generated_at, now).hours ?? 99) > 36,
      source: `Orca のアイテム（入口 ${p.anchor_item}・scripts/jarvis_kpi_mac_push.py）と owner_decisions の payload.item_number`,
      definition:
        "項目＝入口のアイテムの番号か名前に触れている Orca のアイテム（全ボット・取りやめは除く）。残り＝開いている物、済み＝done。見込み＝残り÷ここ14日で済んだ数。手で書く台帳は作らない。",
    });
  }

  /* E. LINE の本文取得率 */
  {
    const line = mac?.line || null;
    // 率は補足（見た N件のうち M件）と同じ分母で出す。送り元が古い形でも、件数があれば件数から割る
    const seenN = typeof line?.decode_seen === "number" ? (line.decode_seen as number) : null;
    const textN = typeof line?.decode_textual === "number" ? (line.decode_textual as number) : null;
    const rate =
      seenN != null && seenN > 0 && textN != null
        ? Math.round((1000 * textN) / seenN) / 10
        : typeof line?.textual_rate_pct === "number" ? (line.textual_rate_pct as number) : null;
    const pts = ((lineHist.data || []) as { recorded_at: string; value: number }[]).map((r) => ({ day: r.recorded_at, value: Number(r.value) }));
    cards.push({
      id: "line_text_rate",
      name: "LINE の本文取得率",
      value: rate == null ? "未接続" : `${rate}%`,
      valueLabel: rate == null ? undefined : "本文（文字）が取れた割合",
      num: rate,
      prev: valueDaysAgo(pts, now, 7),
      unit: "%",
      digits: 1,
      better: "up",
      sparkDates: weeks9.map((x) => `${x.slice(5).replace("-", "/")}の週`),
      detail:
        rate == null
          ? line?.error ? "LINE の点検結果を読めませんでした（中身は定義の中）" : "Mac からの写しがまだ届いていません（送り方は定義の中）"
          : `見た ${line?.decode_seen ?? "—"}件のうち本文が取れた ${line?.decode_textual ?? "—"}件`,
      target: "上げる（数の目標は未定）",
      draft: true,
      state: rate == null ? "unconnected" : "draft",
      delta: rate != null ? deltaText(rate, valueDaysAgo(pts, now, 7), "pt", 1) : null,
      spark: weeklyLast(pts, weeks9),
      sparkLabel: "本文取得率（週の最後の値）",
      freshness: line?.generated_at ? `点検 ${String(line.generated_at).slice(0, 16).replace("T", " ")}` : "—",
      source: "CHRLINE 点検（line_unofficial_poc/.line_auth/.chrline_line_health_last.json の textual_rate_pct）",
      definition: `CHRLINE で解読を試みたメッセージのうち、本文（文字）が取れた割合。送り方: Mac の scripts/jarvis_kpi_mac_push.py --push。${line?.error ? ` 読めなかった理由: ${String(line.error).slice(0, 120)}` : ""}`,
    });
  }

  /* J. バックアップの健全さ（アイテム457） */
  {
    const hb = (hbRes.data || []) as HeartbeatLite[];
    const days = hb.map((r) => r.day).sort();
    const day = days[days.length - 1];
    const h = day ? backupHealth(hb, day, now) : null;
    const weekly = backupWeekly(hb, weeks9, now);
    const failed = !!hbRes.error;
    const mark = (st: string) => (st === "ok" ? "✓" : st === "ng" ? "✗" : "記録なし");
    cards.push({
      id: "backup_health",
      name: "バックアップの健全さ",
      value: failed ? "取得失敗" : h?.rate == null ? "記録なし" : `${h.rate}%`,
      valueLabel: failed || !h ? undefined : `守る対象のうち24時間以内に成功した割合（${h.ok}/${h.items.length}件が確認できた成功）`,
      num: h?.rate ?? null,
      prev: weekly.length > 1 ? weekly[weekly.length - 2] : null,
      unit: "%",
      digits: 1,
      better: "up",
      goal: 100,
      sparkDates: sparkDatesW,
      detail: failed
        ? `定時の見張りを読めませんでした（${hbRes.error?.message.slice(0, 60)}）`
        : h
          ? `${h.items.map((i) => `${i.label} ${mark(i.status)}`).join("・")}・Time Machine 未設定`
          : "定時の見張りにバックアップの行がまだありません",
      issue: h && h.unknown > 0 ? `${h.unknown}件は最終成功の記録なし（確認できていない）` : null,
      needsOwner: "Time Machine が未設定（バックアップ先を決めて設定する）",
      target: "100%（守る対象が全部24時間以内に成功）。Time Machine は未設定のため赤",
      state: failed ? "unconnected" : h?.rate == null ? "unconnected" : (h.rate as number) >= 100 ? "ok" : "behind",
      delta: null,
      spark: weekly,
      sparkLabel: "守れた割合（週の最後の日）",
      freshness: day ? `定時の見張り ${day}` : "—",
      stale: !day,
      source: "schedule_heartbeats（Mac の定時の見張り scripts/jarvis_schedule_watch.py が30分ごとに集める）",
      definition:
        "対象は今ある物だけ: Supabase の夜間予備（GitHub Actions）・非公開リポの30分同期・コードの OneDrive 写し。各対象の最終成功が24時間以内で、結果が失敗でも赤でもなければ成功。分母は成功か失敗と分かった対象。最終成功の記録が無い対象は 0 にせず「記録なし」と別に出す。Time Machine は未設定なので対象に入れず、🔴で未設定と出す（設定したら対象に足す）。",
      href: "/schedule-watch",
    });
  }

  /* K. 判断待ちの日数（アイテム457） */
  {
    const orcaOk = Array.isArray(mac?.wait?.orca_days);
    // 写しの時刻から今までを足して、デスクと同じ「今まで」の日数にそろえる（アイテム589）
    const orcaDays = orcaOk ? ageSnapshotDays(mac!.wait!.orca_days as number[], mac?.generated_at, now) : null;
    const deskRows = ((deskRes.data || []) as { id?: string | null; lane?: string | null; kind?: string | null; subject?: string | null; from_email?: string | null; original_body?: string | null; payload?: Record<string, unknown> | null; created_at?: string | null }[]).filter(
      (r) => !String(r.id || "").startsWith("re-vendor-") && !(r.payload && (r.payload as Record<string, unknown>).re_vendor_reply) && deskWorthy(r),
    );
    const deskOk = !deskRes.error;
    const deskDays = deskRows.map((r) => waitDays(r.created_at, now)).filter((v): v is number => v != null);
    const all = [...(orcaOk ? (orcaDays as number[]) : []), ...(deskOk ? deskDays : [])];
    const st = waitStats(all);
    const orcaOver3 = orcaOk ? waitStats(orcaDays as number[]).over3 : 0;
    const deskOver3 = deskOk ? waitStats(deskDays).over3 : 0;
    const missing = [!orcaOk ? "Orca の Needs you（Mac の写しが未着）" : "", !deskOk ? "デスクの確認待ち（取得失敗）" : ""].filter(Boolean);
    // 推移・前週比は合算（Orca＋デスク）の記録だけで出す。Orca だけの kpi_wait_median_days とは物差しが違うので混ぜない
    const histAll = extraMet.filter((r) => r.metric === WAIT_ALL_METRIC).map((r) => ({ day: r.recorded_at, value: Number(r.value) }));
    const weekly = weeklyLast(histAll, weeks9);
    const histOrca = extraMet.filter((r) => r.metric === "kpi_wait_median_days").map((r) => ({ day: r.recorded_at, value: Number(r.value) }));
    const orcaWeekly = weeklyLast(histOrca, weeks9);
    const orcaPrev = orcaWeekly.length > 1 ? orcaWeekly[orcaWeekly.length - 2] : null;
    const wp = waitPrev(weekly, orcaOk && deskOk);
    const none = !orcaOk && !deskOk;
    cards.push({
      id: "owner_wait",
      name: "判断待ちの日数",
      value: none ? "取得失敗" : st.median == null ? "待ちなし" : `${st.median}日`,
      valueLabel: none ? undefined : `松野さんの判断待ち ${st.n}件の待ち日数の中央値（3日超 ${st.over3}件）`,
      num: none ? null : (st.median ?? 0),
      prev: wp.prev,
      deltaNote: wp.note,
      unit: "日",
      digits: 1,
      better: "down",
      goal: 1,
      sparkDates: sparkDatesW,
      detail: none
        ? "どちらの元も読めませんでした"
        : `Orca の Needs you ${orcaOk ? (orcaDays as number[]).length : "記録なし"}件・デスクの確認待ち ${deskOk ? deskRows.length : "取得失敗"}件` +
          (wp.note && orcaPrev != null ? `。参考: 先週の Orca だけの中央値 ${orcaPrev}日（物差しが違うので比べない）` : ""),
      issue: missing.length
        ? `${missing.join("・")}を数えられていない`
        : st.over3 > 0
          ? `3日を超えて待っている判断が ${st.over3}件（Orca ${orcaOver3}件・デスク ${deskOver3}件。目標 0）`
          : null,
      target: "中央値 1日以内・3日超 0件",
      state: none ? "unconnected" : (st.median ?? 0) <= 1 && st.over3 === 0 ? "ok" : "behind",
      delta: null,
      spark: weekly,
      sparkLabel: "中央値（Orca＋デスクの合算・週の最後の値）",
      freshness: mac?.generated_at ? `Orca 写し ${formatJstYmdHm(mac.generated_at)}` : "—",
      stale: !mac?.generated_at,
      source: "Orca のアイテム（status=needs_you・Mac の scripts/jarvis_kpi_mac_push.py）と triage_items（status=pending・人が見るべき物＝lib/deskWorthy）",
      definition:
        `待ち日数＝Orca は最後に動いた日から、デスクは受け取った日から今まで（Orca は朝の写しの日数に写した時刻から今までを足す）。取れる物から数える: Orca の Needs you とデスクの確認待ち。Todoist・ループウェアの他の確認待ちはまだ入れていない（取れたら足す）。元が読めない時は 0 にせず「数えられていない」と出す。推移と前週比は合算の中央値（metrics ${WAIT_ALL_METRIC}・Mac の scripts/jarvis_kpi_mac_push.py --push が毎日残す）だけで出す。2026-12-19 までの推移は Orca の分だけ（kpi_wait_median_days）で物差しが違うため、合算の記録が前週分そろうまでは前週比を出さない。`,
      href: "/mail",
    });
  }

  /* L. 買い進めの手数（アイテム457） */
  {
    const f = dealRes;
    const li = weeks9.length - 1;
    const failed = f.failed;
    const wk = (arr: number[]) => arr.slice(-4).join("→");
    cards.push({
      id: "buy_funnel",
      name: "買い進めの手数",
      value: failed ? "取得失敗" : `問合せ ${f.inq[li]}件`,
      valueLabel: failed
        ? undefined
        : `今週（途中） 取り込み ${f.all[li]}件（見送らず残った ${f.kept[li]}件） → 問合せ ${f.inq[li]}件 → 内見 記録なし → 買付 記録なし`,
      num: failed ? null : f.inq[li],
      prev: failed ? null : f.inq[li - 1],
      unit: "件",
      better: "up",
      sparkDates: sparkDatesW,
      detail:
        (failed
          ? `案件の表を読めませんでした（${(f.error || "件数の一部が取れない").slice(0, 60)}）`
          : `取り込み全件（週ごと）: ${wk(f.all)}・見送らず残った（週ごと）: ${wk(f.kept)}・問合せ（週ごと）: ${wk(f.inq)}`) +
        `。全体の返済比率（月1）: ${
          repayRes.error ? "取得失敗" : repayRes.data?.length ? `${Number(repayRes.data[0].value)}%（${String(repayRes.data[0].recorded_at).slice(0, 7)}）` : "記録なし"
        }`,
      target: "手数の目標は未定（前半＝取り込み・見送らず残った・問合せから数える）",
      draft: true,
      state: failed ? "unconnected" : "draft",
      delta: null,
      spark: failed ? [] : f.inq,
      sparkLabel: "問合せを送った件数（週ごと）",
      freshness: "案件の表 kurashift_re_deals",
      source: "kurashift_re_deals（取り込み＝作成日・見送らず残った＝status が passed 以外・問合せ＝inquiry_sent_at。週ごとに件数だけ数える）",
      definition:
        "全体の返済比率は月1で1行（metrics kpi_repayment_ratio・Mac の scripts/jarvis_owner_checkin.py ratio で書く。取れなければ「記録なし」）。週ごとの 取り込み→問合せ→内見→買付。取り込み全件＝その週に案件の表へ入った全行（見送り済みも含む）。見送らず残った＝そのうち今の状態が見送り（status=passed）でない件数（状態は今の値で数える）。問合せ＝その週に問合せを送った件数。件数は週ごとに数だけ数える（行を読むと1回の上限 1000行で切れるため）。内見・買付は記録の口が無いので「記録なし」と出し、0 とは書かない（口ができたら数える）。数の目標は未定。",
      href: "/properties",
    });
  }

  /* N. 週1の1問（アイテム458 C） */
  {
    const rows = ((checkinRes.data || []) as CheckinRow[]).map((r) => ({ ...r, week_start: String(r.week_start).slice(0, 10) }));
    const failed = !!checkinRes.error;
    const li = weeks9.length - 1;
    const space = checkinShares(rows, weeks9, "space");
    const streak = spaceStepStreak(rows, weeks9);
    const latest = [...rows].sort((a, b) => a.week_start.localeCompare(b.week_start)).pop();
    const latestShares = latest
      ? CHECKIN_AREAS.map((a) => `${a.label} ${checkinShares([latest], [latest.week_start], a.key)[0] ?? "—"}%`).join("・")
      : null;
    cards.push({
      id: "weekly_checkin",
      name: "週1の1問（時間配分と宇宙の一歩）",
      value: failed ? "取得失敗" : !rows.length ? "記録なし" : `宇宙に一歩 ${streak}週連続`,
      valueLabel: failed || !rows.length ? undefined : `最新の週: ${latest?.week_start.slice(5).replace("-", "/")}〜（配分は時間の割合）`,
      num: failed || !rows.length ? null : streak,
      prev: null,
      unit: "週",
      better: "up",
      sparkDates: weeks9.map((x) => `${x.slice(5).replace("-", "/")}の週`),
      detail: failed
        ? `表を読めませんでした（${checkinRes.error?.message.slice(0, 60)}）`
        : latestShares
          ? `${latest?.week_start.slice(5).replace("-", "/")}〜の配分: ${latestShares}。宇宙に一歩: ${latest?.space_step == null ? "聞けず" : latest.space_step ? "進んだ" : "進まなかった"}`
          : "大佐が土曜の見直しで書き込みます（scripts/jarvis_owner_checkin.py checkin）",
      target: "宇宙に一歩を続ける（連続週の目標は未定）",
      draft: true,
      state: failed || !rows.length ? "unconnected" : "draft",
      delta: null,
      spark: space,
      sparkLabel: "宇宙の時間の割合（%・週ごと。他の領域は補足）",
      freshness: latest ? `最新 ${latest.week_start}` : "—",
      stale: !latest || Date.parse(`${latest.week_start}T00:00:00+09:00`) < now - 10 * DAY,
      source: "表 owner_weekly_checkin（大佐が土曜の見直しで書く）",
      definition:
        "週ごとの領域別の時間配分（宇宙・不動産・AIチーム・AIコンサル・家族・健康）と、宇宙に一歩進んだか。連続週＝新しい週から続けて「進んだ」の数（今週がまだ空なら先週から。進まなかった週・聞けなかった週・記録の無い週で切れる）。値が無い週は 0 にせず空欄。ひと言は画面に出さない。",
    });
  }

  /* E. 見直し待ちの判断（アイテム458） */
  {
    const failed = !!dueRes.error;
    const n = dueRes.count ?? 0;
    cards.push({
      id: "decision_review_due",
      name: "見直し待ちの判断",
      value: failed ? "取得失敗" : `${n}件`,
      valueLabel: failed ? undefined : "見直し日を過ぎて、まだ見直していない判断",
      num: failed ? null : n,
      prev: null,
      unit: "件",
      better: "down",
      goal: 0,
      detail: failed ? `読めませんでした（${dueRes.error?.message.slice(0, 60)}）` : "一覧は Mac の scripts/jarvis_decisions_review_due.py list（番号・入口・日付だけ）",
      target: "0件（見直し日が来たら見直す）",
      state: failed ? "unconnected" : n === 0 ? "ok" : "behind",
      delta: null,
      spark: [],
      freshness: "今の値",
      source: "owner_decisions（review_on が今日以前で reviewed_on が空）",
      definition:
        "判断ログ（owner_decisions）の confidence（高・中・低）と review_on（見直し日）は判断に付けた時だけ入る（既存の行は空）。見直し日を過ぎて reviewed_on が空の判断の数。見直したら scripts/jarvis_decisions_review_due.py done で外す。推移はまだ残していない。",
    });
  }

  /* M. 期日切れと確認待ちの溜まり（アイテム457） */
  {
    const od = extraMet.filter((r) => r.metric === "kpi_todoist_overdue");
    const odHist = od.map((r) => ({ day: r.recorded_at, value: Number(r.value) }));
    const weekly = weeklyLast(odHist, weeks9);
    const cur = odHist.length ? odHist[odHist.length - 1] : null;
    const deskOk = !deskRes.error;
    const deskN = deskOk
      ? ((deskRes.data || []) as { id?: string | null; lane?: string | null; payload?: Record<string, unknown> | null }[]).filter(
          (r) => !String(r.id || "").startsWith("re-vendor-") && !(r.payload && r.payload.re_vendor_reply) && deskWorthy(r as never),
        ).length
      : null;
    cards.push({
      id: "overdue_backlog",
      name: "期日切れと確認待ちの溜まり",
      value: extraMetRes.error ? "取得失敗" : cur ? `${cur.value}件` : "記録なし",
      valueLabel: cur ? `Todoist の期日切れ（デスクの確認待ち ${deskN ?? "取得失敗"}件）` : undefined,
      num: cur ? cur.value : null,
      prev: weekly.length > 1 ? weekly[weekly.length - 2] : null,
      unit: "件",
      better: "down",
      goal: 0,
      sparkDates: sparkDatesW,
      detail: cur
        ? `デスクの確認待ち ${deskN ?? "取得失敗"}件（受け取ったまま判断していない・人が見るべき物）`
        : `Todoist の期日切れはまだ記録がありません（Mac の scripts/jarvis_kpi_work_flow.py --push が毎日書きます）。デスクの確認待ち ${deskN ?? "取得失敗"}件`,
      target: "期日切れ 0件・確認待ちは溜めない（数の目標は未定）",
      state: extraMetRes.error || !cur ? "unconnected" : cur.value === 0 ? "ok" : "behind",
      delta: null,
      spark: weekly,
      sparkLabel: "Todoist の期日切れ（週の最後の値）",
      freshness: cur ? `最新 ${cur.day}` : "—",
      stale: !cur,
      source: "metrics kpi_todoist_overdue（Mac の scripts/jarvis_kpi_work_flow.py）と triage_items（status=pending・lib/deskWorthy）",
      definition:
        "期日切れ＝Todoist の残タスクのうち期日が今日より前の物（期日が無い物は数えない）。確認待ち＝デスクで松野さんの判断を待っているメール等。元が取れない時は 0 にせず「取得失敗」「記録なし」と出す。確認待ちの推移はまだ残していない。",
      href: "/mail",
    });
  }

  /* F. 読み替え辞書の確認待ち */
  {
    const n = voice.error ? null : voice.count ?? null;
    cards.push({
      id: "voice_pending",
      name: "読み替え辞書の確認待ち",
      value: n == null ? "読めない" : `${n}件`,
      valueLabel: n == null ? undefined : "推定だけで確認待ちの読み替え",
      num: n,
      unit: "件",
      better: "down",
      goal: 0,
      detail: n == null ? "読み替え辞書を読めませんでした（確認待ちが無いとは限りません）" : "ホームの確認カードで そう／違う／あとで を押すと減る",
      target: "0件（溜めない）",
      draft: true,
      state: n == null ? "unconnected" : n === 0 ? "ok" : "behind",
      delta: null,
      spark: [],
      freshness: "今の値",
      source: "Supabase voice_corrections（status=proposed）",
      definition: "音声入力の読み替え辞書で、会話から推定しただけ（proposed）の組の数。",
      href: "/",
    });
  }

  /* R. 続いている赤（2026-12-18 松野さん決定。一覧 /kpi/red・詳細 /kpi/red/<ID>） */
  {
    const [rs, rst, rm, rmeta] = await Promise.all([
      sb.from("red_signals").select("*").limit(500),
      sb.from("red_signal_stage").select("signal_id,stage,next_look_on,updated_by,note,updated_at").limit(500),
      sb
        .from("metrics")
        .select("recorded_at,value,payload")
        .eq("metric", "red_streak_open")
        .eq("entity", "all")
        .gte("recorded_at", new Date(now - 30 * DAY).toISOString().slice(0, 10))
        .order("recorded_at", { ascending: true }),
      sb.from("sync_meta").select("key,value,updated_at").in("key", ["red_streak_settings", "red_streak_meta"]),
    ]);
    const rmetaMap = new Map((rmeta.data || []).map((m) => [m.key as string, m as { value: string | null; updated_at: string | null }]));
    const lineDays = parseRedLineDays(rmetaMap.get("red_streak_settings")?.value);
    const today = jstToday(now);
    const stages = new Map(((rst.data || []) as RedStageRow[]).map((x) => [x.signal_id, x]));
    const views = ((rs.data || []) as RedSignalRow[]).map((r) => viewRedSignal(r, stages.get(r.id), today, lineDays));
    const n = redCardNumbers(views, (rm.data || []) as RedMetricRow[], today);
    const ownerWait = views.filter((v) => v.is_open && v.stage === "owner").length;
    const collectedAt = rmetaMap.get("red_streak_meta")?.updated_at || null;
    const age = ageLabel(collectedAt, now);
    const err = rs.error?.message || null;
    const unconnected = !!err || (!views.length && !collectedAt);
    cards.push({
      id: "red_streaks",
      name: "続いている赤（Slack の 🔴）",
      value: unconnected ? "未接続" : `${n.open}件`,
      valueLabel: unconnected ? undefined : `今赤の信号（うち ${lineDays}日の線を越えた ${n.over}件）`,
      num: unconnected ? null : n.over,
      prev: n.prevOver,
      unit: "件",
      better: "down",
      goal: 0,
      sparkDates: n.sparkDates,
      detail: unconnected
        ? err
          ? `red_signals を読めませんでした（${err.slice(0, 60)}）`
          : "収集（GitHub Actions red-streaks.yml）がまだ動いていません"
        : `先週の今赤 ${n.prevOpen ?? "—"}件・線越え ${n.prevOver ?? "—"}件`,
      needsOwner: ownerWait ? `松野さんの判断待ち ${ownerWait}件` : null,
      target: `${lineDays}日を越えて続く赤を0件に（まずラス隊長が一次対応し、続く物だけ松野さんが判断）`,
      draft: true,
      state: unconnected ? "unconnected" : n.over > 0 ? "behind" : "ok",
      delta: deltaText(n.over, n.prevOver, "件"),
      spark: n.spark,
      sparkLabel: `${lineDays}日の線を越えた赤の数（日ごと）`,
      freshness: collectedAt ? `最後に集めた ${age.text}` : "—",
      stale: age.hours != null && age.hours > 13,
      source: "Slack #ops・#consult・#report・#ai-hub の 🔴 → Supabase red_signals（scripts/jarvis_red_streaks.py・GHA 1日3回）",
      definition:
        "同じ見出し・社員番号の 🔴 を1つの信号にまとめ、初めて赤の日から何日続いたかを数える。🟢が来たら終わり（🟡では終わらない）、8日赤が来なければ解消。線は赤が出てから6日目（12/19 の4者協議: ラス隊長が手を打ってから3日。sync_meta.red_streak_settings）。",
      href: "/kpi/red",
    });
  }

  /* G. 声紋の話者判定の迷い率 */
  cards.push({
    id: "speaker_unsure",
    name: "声紋の話者判定の迷い率",
    value: "未接続",
    target: "下げる（数はアイテム364 の結果を見て決める）",
    draft: true,
    state: "unconnected",
    delta: null,
    spark: [],
    freshness: "—",
    source: "未接続（アイテム364 の話者判定が数字を残すようになったら）",
    definition: "話者を自動で付けた区間のうち、確からしさが線より低く「迷い」とした区間の割合。",
  });

  /* I. 仕事の流れ（Orca のアイテム・Todoist の残タスク／12/9 追加） */
  const flowMeta = (() => {
    try {
      const v = meta.get("kpi_work_flow")?.value;
      return v ? (JSON.parse(v) as FlowMeta) : null;
    } catch {
      return null;
    }
  })();
  const flowRows = (flowRes.data || []) as (FlowRow & { entity: string })[];
  const flows: FlowView[] = FLOW_SOURCES.map((f) => ({
    ...f,
    series: flowSeries(flowRows.filter((r) => r.entity === f.entity), weeks9),
    error: flowRes.error ? flowRes.error.message : flowMeta?.[f.entity]?.ok === false ? flowMeta[f.entity]?.error || "読めない" : null,
  }));
  const flowAge = flowMeta?.generated_at ? ageLabel(flowMeta.generated_at, now) : null;
  {
    // 2枚（Orca・Todoist）を1枚に（アイテム457 B）。内訳は下の流れの図に残す
    const parts = flows.map((f) => {
      const cur = f.series[f.series.length - 1];
      const prevWeek = f.series[f.series.length - 2];
      const judge = flowJudgeWeek(f.series);
      return { f, cur, prevWeek, judge, met: flowMet(judge), none: !f.series.some(Boolean) && !judge };
    });
    const have = parts.filter((p) => !p.none);
    const none = have.length === 0;
    const sum = (pick: (p: (typeof parts)[number]) => number | null | undefined) => have.reduce((a, p) => a + (pick(p) ?? 0), 0);
    const errs = parts.filter((p) => p.f.error).map((p) => `${p.f.label}: ${String(p.f.error).slice(0, 50)}`);
    const judged = have.filter((p) => p.met != null);
    const behind = judged.some((p) => p.met === false);
    cards.push({
      id: "flow",
      name: "仕事の流れ（Orca・Todoist）",
      value: none ? (flowRes.error ? "読めない" : "未接続") : `残 ${sum((p) => p.cur?.open_end)}件`,
      valueLabel: none
        ? undefined
        : parts
            .map((p) => (p.cur ? `${p.f.label} 残 ${p.cur.open_end}（イン ${p.cur.in}・アウト ${flowOut(p.cur)}）` : `${p.f.label} 今週の値なし`))
            .join("／"),
      num: none ? null : sum((p) => p.cur?.open_end),
      prev: none || !have.every((p) => p.prevWeek) ? null : sum((p) => p.prevWeek?.open_end),
      unit: "件",
      better: "down",
      sparkDates: weeks9.map((x, i) => (i === weeks9.length - 1 ? "今" : `${x.slice(5).replace("-", "/")}の週末`)),
      detail: none
        ? errs.length ? `読めませんでした（${errs.join("・")}）` : "Mac からの集計がまだ届いていません（送り方は定義の中）"
        : parts
            .map((p) =>
              p.judge
                ? `${p.f.label} 済んだ週: イン ${p.judge.in}・アウト ${flowOut(p.judge)} → ${p.met ? "アウト ≧ イン" : "アウト < イン（残が増えた）"}`
                : `${p.f.label} 済んだ週の値がまだ無い`,
            )
            .join("／"),
      issue: !none && errs.length ? `最新の集計で読めなかった（${errs.join("・")}）` : null,
      target: "アウト ≧ イン（残数が減るか横ばい）",
      draft: true,
      state: none ? "unconnected" : !judged.length ? "draft" : behind ? "behind" : "ok",
      delta: null,
      spark: weeks9.map((_, i) => {
        const vals = parts.map((p) => p.f.series[i]?.open_end);
        return vals.some((v) => v != null) ? vals.reduce((a: number, v) => a + (v ?? 0), 0) : null;
      }),
      sparkLabel: "残数の合計（週末時点・最後は今）",
      freshness: flowMeta?.generated_at ? `集計 ${formatJstYmdHm(flowMeta.generated_at)}` : "—",
      stale: !flowAge || (flowAge.hours ?? 99) > 36,
      source: parts.map((p) => p.f.source).join(" ／ "),
      definition: `Orca のアイテムと Todoist の残タスクを合わせた残数。目標＝どちらもアウト ≧ イン。内訳は下の流れの図（Orca／Todoist）。 ${parts.map((p) => p.f.definition).join(" ")}`,
      href: "/kpi#flow-orca",
    });
  }

  /* H. UI/UX 点数（config/uiux_scorecard.json・採点が足されれば推移が伸びる） */
  {
    const g = goalAt(todayJst(new Date(now)));
    const region = g?.target_region || "japan";
    const other = region === "japan" ? "world" : "japan";
    const goal = g ? g[region] : null;
    const regionLabel = REGION_LABEL[region];
    const methods = new Map(uiuxScorecard.evaluations.map((e) => [e.date, e.method]));
    // 3枚（アプリごと）を1枚に（アイテム457 B）。月1の実画面採点ごとに、アプリの平均点で推移を残す
    const dates = [...new Set(uiuxScorecard.apps.flatMap((app) => uiuxHistory(app.key, region).map((x) => x.date)))].sort();
    const avg = (rd: Region) =>
      dates.map((d) => {
        const v = uiuxScorecard.apps.map((app) => uiuxHistory(app.key, rd).find((x) => x.date === d)?.score).filter((x): x is number => x != null);
        return v.length ? Math.round((10 * v.reduce((a, b) => a + b, 0)) / v.length) / 10 : null;
      });
    const pts = avg(region);
    const refs = avg(other as Region);
    const li = pts.length - 1;
    const last = li >= 0 ? pts[li] : null;
    const prev = li >= 1 ? pts[li - 1] : null;
    const lastDate = dates[li];
    cards.push({
      id: "uiux",
      name: "UI/UX 点数（実画面の採点）",
      value: last != null ? `${last}点` : "採点なし",
      valueLabel: last != null ? `${uiuxScorecard.apps.length}アプリの平均・${regionLabel}の一流を100点とした換算（${lastDate.slice(5).replace("-", "/")} 採点）` : undefined,
      num: last,
      prev,
      unit: "点",
      digits: 1,
      better: "up",
      goal,
      deltaLabel: "前回比",
      detail: last != null
        ? `アプリ別（日本・世界）: ${appRegionLine(appRows(uiuxScorecard.apps, uiuxScorecard.axes, uiuxScorecard.evaluations))}。札の点は全${uiuxScorecard.apps.length}アプリの${regionLabel}基準の平均、${REGION_LABEL[other as Region]}基準では ${refs[li] ?? "—"}点（参考）。採点の方法: ${methods.get(lastDate) || "—"}`
        : undefined,
      target: goal != null ? `${regionLabel}の一流水準 ${goal}点（採点表の goals）。月1の実画面採点で更新` : "未定",
      state: last == null ? "unconnected" : goal != null && last >= goal ? "ok" : goal != null ? "behind" : "draft",
      delta: null,
      spark: pts,
      sparkDates: dates,
      sparkLabel: `${regionLabel}基準の平均点（採点ごと・月1）`,
      freshness: last != null ? `採点 ${lastDate}` : "—",
      stale: last == null || Date.parse(`${lastDate}T00:00:00+09:00`) < now - 45 * DAY,
      source: "apps/jarvis-dashboard/config/uiux_scorecard.json の evaluations（採点のたびに末尾へ追加）",
      definition:
        "アプリごとに8項目（わかりやすさ・速さ・手数の少なさ・見た目・状態の伝わり方・スマホ・集中・読みやすさ）を各0〜10で採点し、平均×10 で100点換算。この枚はアプリの平均。比較相手と同水準＝10。目標は採点表の goals（一流水準＝各項目で比較相手の8割＝80点）。アプリ別の点は補足に出す。",
      href: "/",
    });
  }

  const { active: activeAll, graduated } = splitGraduated(cards);
  const { upper: active, lowered } = splitLowered(activeAll);
  const shown = sortBySignal(active);
  const counts: Record<KpiSignal, number> = { red: 0, yellow: 0, green: 0, none: 0 };
  for (const c of shown) counts[c.signal] += 1;
  const visible = filter ? shown.filter((c) => c.signal === filter) : shown;
  const drafts = active.filter((c) => c.draft || c.state === "unconnected" || c.state === "preparing");

  return (
    <Shell active="/kpi">
      <div className="kpi-page">
      <h1>KPI</h1>
      <p className="sub">
        仕組みが回っているかを数字で見る入口。🔴→🟡→🟢 の順。括弧は前回比で、緑＝良くなった・赤＝悪くなった。取れない数字は 0 と出さず「未接続」。
        下の件数を押すと、その印のカードだけに絞れます。
      </p>
      <nav className="kpi-band" aria-label="印で絞り込む">
        {SIGNALS.map((sig) => {
          const on = filter === sig;
          const inner = (
            <>
              <span className="kpi-band-mark">{SIGNAL_LABEL[sig].mark}</span>
              <span className="kpi-band-text">{SIGNAL_LABEL[sig].text}</span>
              <strong>{counts[sig]}</strong>
            </>
          );
          return counts[sig] ? (
            <a
              key={sig}
              className={`kpi-band-item sig-${sig}${on ? " is-on" : ""}${filter && !on ? " is-off" : ""}`}
              href={on ? "/kpi" : `/kpi?sig=${sig}`}
              aria-current={on ? "true" : undefined}
              title={on ? "もう一度押すと全部に戻る" : `${SIGNAL_LABEL[sig].text}だけを見る`}
            >
              {inner}
            </a>
          ) : (
            <span key={sig} className={`kpi-band-item sig-${sig} is-zero`}>
              {inner}
            </span>
          );
        })}
      </nav>
      {filter ? (
        <p className="kpi-filter-note">
          {SIGNAL_LABEL[filter].mark} {SIGNAL_LABEL[filter].text}の {visible.length}件だけを表示中。<a href="/kpi">全部を見る（{shown.length}件）</a>
        </p>
      ) : null}

      <div className="kpi-grid">
        {visible.map((c) => (
          <Card key={c.id} c={c} />
        ))}
      </div>

      <section className="kpi-flow" aria-labelledby="kpi-flow-h">
        <h2 id="kpi-flow-h">仕事の流れ（イン・アウト・残数）</h2>
        <p className="meta">
          数の多さではなく、回っているか（閉じる数が増える数に追いついているか）を見る。目標は仮置きで「アウト ≧ イン」。判定は済んだ週で、今週は途中の値。
        </p>
        <div className="kpi-flow-grid">
          {flows.map((f) => (
            <FlowPanel key={f.entity} f={f} weeks9={weeks9} />
          ))}
        </div>
      </section>
      <DecisionVolumeSection v={vol} decError={dec.error} />
      <TodoistCountsSection v={tdv} />
      <details className="kpi-fold" id="zaim-detail" open={zaimOpen}>
        <summary>
          <span>Zaim 連携の詳細</span>
          <span className="meta">
            {zaim ? `操作・判断が要る物 ${zaim.owner_actions.length}件・全口座 ${zaim.accounts.length}件` : "値なし"}
          </span>
        </summary>
      {!zaim ? (
        <p className="meta">まだ値がありません。Mac で scripts/jarvis_zaim_link_kpi.py --push を実行すると出ます。</p>
      ) : (
        <>
          <p className="meta">
            判定 {formatJstYmdHm(zaim.generated_at)}・連携設定ページの写し {zaim.snapshot_at ? formatJstYmdHm(zaim.snapshot_at) : "なし"}（週2回）・
            決めた区分 {zaim.decisions_n ?? 0}件。再連携はここからは行いません。
          </p>
          {zaim.kpi.hidden_status !== "ok" ? (
            <p className="empty metrics-callout">
              Zaim で非表示にしている口座を、いまは読めていません（{zaim.hidden_reason || "画面の写しに非表示の印が無い"}）。
              非表示の口座も分母に入ったままです。読めるようになるまでは、Mac の .jarvis_state/zaim_link_decisions.private.json に「hidden」と書けば外れます。
            </p>
          ) : null}
          <section className="card kpi-list">
            <p className="billing-summary-kicker">松野さんの操作・判断が要る物（{zaim.owner_actions.length}件）</p>
            {zaim.owner_actions.length === 0 ? (
              <p className="meta">ありません。</p>
            ) : (
              <ul>
                {zaim.owner_actions.map((a) => (
                  <li key={`${a.where}-${a.name}`}>
                    <strong>{a.name}</strong>［{a.where}・{a.cause}］— {a.fix}
                    {a.note ? <span className="meta">（{a.note}）</span> : null}
                  </li>
                ))}
              </ul>
            )}
          </section>
          <section className="card kpi-list">
            <p className="billing-summary-kicker">全口座（{zaim.accounts.length}件・止まりの長い順）</p>
            <table className="prop-event-table">
              <thead>
                <tr>
                  <th>口座</th>
                  <th>状態</th>
                  <th>最終更新</th>
                  <th>直し方</th>
                </tr>
              </thead>
              <tbody>
                {zaim.accounts.map((x) => (
                  <tr key={x.name}>
                    <td>
                      {x.name}
                      {x.on_list ? "" : <span className="kpi-draft">名簿外</span>}
                    </td>
                    <td>
                      {ZAIM_STATUS_LABEL[x.status] || x.status}
                      {x.cause ? `（${x.cause}）` : ""}
                      {x.excluded_why ? `（${x.excluded_why}）` : ""}
                      {x.hidden_partial ? "（先頭の口座は非表示・まとまりの他は表示中のため分母に残す）" : ""}
                    </td>
                    <td>{x.age_days != null ? `${Math.round(x.age_days)}日前` : "—"}</td>
                    <td className="meta">{x.fix || "—"}</td>
                  </tr>
                ))}
              </tbody>
            </table>
            <p className="meta">
              既知の連携不可 {zaim.unlinkable.length}件と、Zaim で非表示の口座（{zaim.kpi.hidden_status === "ok" ? `${zaim.kpi.hidden ?? 0}件` : "読めない"}）は分母から外します。名簿外の口座を名簿に入れる・手動で続ける・解除するは松野さんが決め、
              Mac の .jarvis_state/zaim_link_decisions.private.json に置きます。
            </p>
          </section>
        </>
      )}
      </details>

      <details className="kpi-fold" id="portability-detail">
        <summary>
          <span>人に渡せる作りの詳細</span>
          <span className="meta">{port ? `直書き ${port.A_hardcoded}件・${port.files_total}ファイル` : "値なし"}</span>
        </summary>
        {!port ? (
          <p className="meta">まだ値がありません。Mac で scripts/jarvis_portability_scan.py --push を実行すると出ます。</p>
        ) : (
          <>
            <p className="meta">
              計測 {formatJstYmdHm(port.generated_at)}。値そのものは載せません（件数・パス・種類だけ）。私的リポ・ボットの分は場所の単位までです。
            </p>
            <p className="billing-summary-kicker">種類別（行×種類の件数）</p>
            <ul className="kpi-decide">
              {Object.entries(port.by_kind).map(([k, n]) => (
                <li key={k}>{PORTABILITY_KIND_LABEL[k] || k}：{n}件</li>
              ))}
            </ul>
            <p className="billing-summary-kicker">場所（室・アプリ）別の上位</p>
            <ul className="kpi-decide">
              {Object.entries(port.by_area).map(([k, n]) => (
                <li key={k}>{k}：{n}件</li>
              ))}
            </ul>
            <p className="billing-summary-kicker">直書きの多い上位ファイル</p>
            <ul className="kpi-decide">
              {port.top_files.map((f) => (
                <li key={f.path}>
                  <code>{f.path}</code>：{f.count}件（{Object.entries(f.kinds).map(([k, n]) => `${PORTABILITY_KIND_LABEL[k] || k} ${n}`).join("・")}）
                </li>
              ))}
            </ul>
            <p className="billing-summary-kicker">設定の一覧化・渡す手順</p>
            <p className="meta">
              見本ファイルに無い個人の値の変数: {Math.max(0, port.C.used - port.C.listed)}/{port.C.used}
              {port.C.missing.length ? `（${port.C.missing.slice(0, 8).join("・")}${port.C.missing.length > 8 ? " ほか" : ""}）` : ""}。
              渡す手順が整った資料: {port.D.ok}/{port.D.total}（{Object.entries(port.D.by_kind).map(([k, v]) => `${k} ${v.ok}/${v.total}`).join("・")}）。
            </p>
          </>
        )}
      </details>

      <details className="kpi-fold">
        <summary>
          <span>決めてほしいこと（定義案・未接続）</span>
          <span className="meta">{drafts.length}件</span>
        </summary>
        <p className="meta">目標や定義はまだ案です。決めるのは松野さん。決まったら目標と線をこの画面に入れます。</p>
        <ul className="kpi-decide">
          {drafts.map((c) => (
            <li key={c.id}>
              <a href={`/kpi#kpi-${c.id}`}>{c.name}</a>：{STATE_LABEL[c.state].text}。目標「{c.target}」
            </li>
          ))}
        </ul>
      </details>

      {lowered.length ? (
        <details className="kpi-fold">
          <summary>
            <span>下の段（普段は見なくてよい KPI）</span>
            <span className="meta">{lowered.length}件</span>
          </summary>
          <div className="kpi-grid">
            {sortBySignal(lowered).map((c) => (
              <Card key={c.id} c={c} />
            ))}
          </div>
        </details>
      ) : null}

      {graduated.length ? (
        <>
          <h2>卒業（記録だけ続けている KPI）</h2>
          <ul className="kpi-decide">
            {graduated.map((c) => (
              <li key={c.id}>
                {c.name}：{c.value}（{c.graduatedOn} 卒業）
              </li>
            ))}
          </ul>
        </>
      ) : null}
      </div>
    </Shell>
  );
}
