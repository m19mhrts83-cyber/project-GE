import { loadValue } from "./kpiValueLoad";
import { valueCards } from "./kpiValue";
/**
 * KPI タブの読み込み（サーバー専用）。純関数は lib/kpi*.ts、ここは Supabase を読んでカードにまとめる所。
 */
import { VOICE_REVIEW_HREF } from "@/lib/voiceCorrections";
import { withoutUndone } from "./decisionContract";
import {
  createServiceClient,
} from "@/lib/supabase/admin";
import {
  createClient,
} from "@/lib/supabase/server";
import {
  formatJstYmdHm,
} from "@/lib/formatJst";
import {
  parseAiUsage,
  viewRows,
  unreadText,
} from "@/lib/aiUsage";
import { boardCounts, loadPartnerBoard } from "./partnerMattersServer";
import changesData from "@/data/agentTeamChanges.json";
import {
  BACKUP_TARGETS,
  BACKUP_WINDOW,
  TIME_MACHINE_HOLD,
  LINE_RATE_MIN_BASE,
  lineRateCounts,
  lineRateView,
  backupHealth,
  backupWeekly,
  buyFunnelFromCounts,
  DEAL_KEPT_FILTER,
  limitHitsWeekly,
  WAIT_ALL_METRIC,
  waitPrev,
  weekRangesJst,
  waitDays,
  orcaWaitNow,
  waitStats,
  deskWaitRows,
  type DeskWaitRow,
  type HeartbeatLite,
  CF_PATH_TARGET_YEARS,
  CHECKIN_AREAS,
  type CheckinRow,
  cfGap,
  checkinShares,
  spaceStepStreak,
  speakerUnsureView,
  type SpeakerCopy,
} from "@/lib/kpiExtra";
import { KEY_BOARD_SYNC_KEY, parseKeyBoard } from "@/lib/kpiKeyBoard";
import {
  WAIT_LIMIT_DAYS,
  askSeries,
  dailyDecisions,
  lastDays,
  parseVolumeMeta,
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
  closedRemaining,
  netLine,
  parseTodoistMeta,
  sumTodoist,
  sumWho,
  todoistSeries,
  alignOpenNow,
  latestOverdue,
  latestRemaining,
  overdueWeekly,
  type TodoistDay,
  type TodoistMeta,
} from "@/lib/kpiTodoist";
import { COMMUTE_MIN_DAYS, COMMUTE_WINDOW, commuteDays, commuteRate, commuteSum } from "@/lib/kpiCommute";
import { appRegionLine, appRows, FULL_RESCORE_MAX_DAYS, oldestAxisDate } from "@/lib/uiuxByApp";
import {
  REGION_LABEL,
  type Region,
  goalAt,
  history as uiuxHistory,
  sortedEvaluations,
  scorecard as uiuxScorecard,
  todayJst,
} from "@/lib/uiuxScorecard";
import {
  ageLabel,
  diaryAverage,
  diaryScore,
  decisionWeekly,
  deltaText,
  diaryDays,
  lastWeeks,
  rentalAverages,
  RENTAL_CF_METRICS,
  paceWeekly,
  parseZaimKpi,
  parsePortabilityKpi,
  PORTABILITY_GOAL,
  type PortabilityKpi,
  projectEta,
  scheduleHealth,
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
  ZAIM_SNAPSHOT_MAX_DAYS,
  zaimSnapshotOld,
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
  type RedView,
} from "@/lib/redStreaks";
import {
  dailyGreenRate,
  isStale as swIsStale,
  parseMeta as parseSwMeta,
  summaryLine,
  type Counts as ScheduleCounts,
} from "@/lib/scheduleWatch";

/** 大家業の目標（月 CF）。松野さんの言葉「月 CF 50万円」 */
export const CF_TARGET_YEN = 500_000;
const DAY = 86_400_000;

export type Sb = NonNullable<ReturnType<typeof createServiceClient>> | Awaited<ReturnType<typeof createClient>>;

async function fetchDecisions(sb: Sb, sinceIso: string): Promise<{ rows: DecisionRow[]; error?: string }> {
  const rows: DecisionRow[] = [];
  for (let page = 0; page < 15; page++) {
    const { data, error } = await sb
      .from("owner_decisions")
      .select("decided_at,action,source,surface,employee,psrc:payload->>source,by:payload->>decided_by,sd:payload->>source_detail,pkind:payload->>kind,origin:payload->>origin,op:payload->>op_id,undo_of:payload->>undo_of")
      .gte("decided_at", sinceIso)
      .order("decided_at", { ascending: true })
      .order("id", { ascending: true }) // 同じ時刻の行がページの境目で重複・欠けしないように
      .range(page * 1000, page * 1000 + 999);
    if (error) return { rows, error: error.message };
    rows.push(...((data || []) as DecisionRow[]));
    // 取り消された押下と、その取り消しの行は判断の数に入れない
    if (!data || data.length < 1000) return { rows: withoutUndone(rows) };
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

export function yen(n: number) {
  return `${Math.round(n).toLocaleString("ja-JP")}円`;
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

/* ---------- 仕事の流れ（12/9 追加） ---------- */

export type FlowMeta = {
  generated_at?: string;
  orca?: { ok?: boolean; error?: string; items_seen?: number };
  todoist?: { ok?: boolean; error?: string; tracked_from?: string };
};

export type FlowView = {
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

/* ---------- Todoist の件数（アイテム591） ---------- */

export type TodoistView = {
  days: string[];
  series: (TodoistDay | null)[];
  meta: TodoistMeta | null;
  s7: ReturnType<typeof sumTodoist>;
  p7: ReturnType<typeof sumTodoist>;
  s30: ReturnType<typeof sumTodoist>;
  error: string | null;
};

/* ---------- 判断の量（アイテム580） ---------- */

export const VOL_DAYS = 30;

export type VolView = {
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

/** ボード用の中身（読めた物だけ入る。無い時は画面で「元なし」と出す） */
export type KpiExtra = {
  ai?: { rows: ReturnType<typeof viewRows>; generatedAt: string; limitHits: number | null };
  schedule?: { counts: ScheduleCounts; rate: number | null; stale: boolean; collectedAt: string | null };
  backup?: { day: string; rate: number | null; ok: number; unknown: number; hold: string; items: { label: string; status: string; every: string }[] };
  wait?: {
    n: number;
    median: number | null;
    over3: number;
    oldest: number | null;
    /** items＝線（3日）を越えた待ちのアイテムの番号（新しい写しから数えた時だけ）。from＝どの写しから数えたか */
    orca: { n: number; over3: number; days: number[]; items: { n: number; days: number }[]; from: "keys" | "mac" } | null;
    desk: { n: number; over3: number; days: number[] } | null;
    missing: string[];
    weekly: (number | null)[];
  };
  deal?: { all: number[]; kept: number[]; inq: number[] };
  red?: {
    views: RedView[];
    lineDays: number;
    open: number;
    over: number;
    prevOver: number | null;
    ownerWait: number;
    collectedAt: string | null;
    spark: (number | null)[];
    sparkDates: string[];
  };
};

/**
 * KPI の数字を全部読む（ボード app/kpi/page.tsx と、長い画面 app/kpi/all/page.tsx が同じ元を使う）。
 * 中身は app/kpi/page.tsx にあった読み込みをそのまま移した物（アイテム592）。
 */
export async function loadKpi() {
  const sb: Sb = createServiceClient() || (await createClient());
  const now = Date.now();
  const weeks9 = lastWeeks(now, 9); // 最後は今週（途中）
  const weeks = weeks9.slice(0, 8); // 済んだ8週
  const since = new Date(Date.parse(`${weeks9[0]}T00:00:00+09:00`)).toISOString();

  const [dec, metaRes, zaimHist, activity, cf, lineHist, integ, voice, flowRes, portHist, hbRes, dealRes, deskRes, extraMetRes, checkinRes, dueRes, repayRes, askRes, todoistRes, commuteRes] = await Promise.all([
    fetchDecisions(sb, since),
    sb.from("sync_meta").select("key,value,updated_at").in("key", ["ai_usage_now", "kpi_zaim_link", "kpi_mac_sources", "finance_pushed_at", "kpi_work_flow", "schedule_watch_meta", "kpi_portability", "kpi_cf_path_settings", "kpi_decision_volume", "kpi_todoist_daily", "kpi_commute_brief", KEY_BOARD_SYNC_KEY]),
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
      .select("recorded_at,entity,metric,value")
      .in("metric", RENTAL_CF_METRICS)
      .gte("recorded_at", new Date(now - 430 * DAY).toISOString().slice(0, 10))
      .limit(200),
    sb
      .from("metrics")
      .select("recorded_at,value,payload")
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
      .select("id,lane,kind,subject,from_email,original_body,payload,created_at,received_at,gmail_message_id")
      .eq("status", "pending")
      .in("lane", ["partner", "general"])
      .limit(1000),
    sb
      .from("metrics")
      .select("metric,entity,recorded_at,value")
      .in("metric", ["kpi_wait_median_days", WAIT_ALL_METRIC, "ai_usage_limit_hits"])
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
    // アイテム589 通勤ブリーフ: 載せた・話した件数（日ごと・Mac の scripts/jarvis_kpi_commute_brief.py）
    sb
      .from("metrics")
      .select("recorded_at,payload")
      .eq("metric", "kpi_commute_brief")
      .eq("entity", "ai_hub")
      .gte("recorded_at", lastDays(now, COMMUTE_WINDOW * 2)[0])
      .order("recorded_at", { ascending: true })
      .limit(100),
  ]);
  const meta = new Map((metaRes.data || []).map((m) => [m.key as string, m as { value: string; updated_at: string | null }]));

  const cards: KpiCard[] = [];
  /** ボード（app/kpi/page.tsx）が使う中身。カードの文字にまとめる前の数（読めなかった所は入らない） */
  const extra: KpiExtra = {};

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
      href: "/kpi/all#decision-volume",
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
    const y = tdv.series[tdv.series.length - 2];
    const flow = (x: TodoistDay) => `新規 ${x.added}${x.uncompleted ? `・戻し ${x.uncompleted}` : ""}・完了 ${sumWho(x.completed)}・削除 ${sumWho(x.deleted)}`;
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
      sparkDates: tdv.days.slice(0, -1).map((d) => d.slice(5).replace("-", "/")),
      spark: closedRemaining(tdv.series),
      sparkLabel: "残り（その日の終わり・昨日まで。さかのぼり）",
      detail: tdv.error
        ? `読めませんでした（${tdv.error.slice(0, 60)}）`
        : (t ? `${y ? `昨日: ${flow(y)}。` : ""}今日（朝の集計まで）: ${flow(t)}・期日切れ ${t.overdue ?? "—"}・30日動きなし ${t.stale30 ?? "—"}。` : "今日の記録なし。") + netLine(tdv.s7, "7日"),
      target: `仮: 7日で 新規＋戻し−処置 が ${NET_LIMIT_7D} 以下（残りを増やさない）。線は土曜の KPI 見直しで決める`,
      draft: true,
      state: tdv.error || cur == null ? "unconnected" : "draft",
      issue: tdv.s7 && tdv.s7.net > NET_LIMIT_7D ? `7日で残りが ${tdv.s7.net}件 増えた` : null,
      delta: tdv.s7 ? deltaText(tdv.s7.net, tdv.p7?.net ?? null, "件") : null,
      deltaLabel: "残り・7日前比",
      freshness: tdv.meta?.generated_at ? `集計 ${age.text}` : "集計なし",
      stale: !tdv.meta?.generated_at || (age.hours ?? 99) > 36,
      source: "metrics kpi_todoist_day／sync_meta kpi_todoist_daily（Mac の scripts/jarvis_kpi_todoist_daily.py・朝の Mac 更新。Todoist API v1 の読み取りだけ）",
      definition:
        "残り＝開いているタスク（サブタスク含む・全プロジェクト）。今日は朝の集計の時点の API の実数、過去の日はその日の終わりの値で「今の実数 − その後の新規・戻し ＋ その後の処置」でさかのぼる（プロジェクト間の移動は反映されない近似）。推移と「続けて悪化」は1日が終わった日だけで見る。新規＝その日に入った数。戻し＝完了から開き直した数。処置＝完了と削除を分け、誰が閉じたか（本人の画面・松野さんの権限のスクリプトと連携アプリ・Jarvis 分身のトークン）も分ける。期日切れ＝期日が今日より前。30日動きなし＝最後の更新が30日より前（今日の値だけ）。題名などの中身は保存しない。",
      href: "/kpi/all#todoist-counts",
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
      const unread = unreadText(rows);
      const main: Record<string, string> = { claude: "weekly", codex: "weekly", cursor: "monthly" };
      const mains = rows.filter((r) => main[r.agent] === r.window && r.used_percent != null);
      // 上限に当たった回数（Claude Code・直近7日・metrics ai_usage_limit_hits＝scripts/jarvis_ai_usage_weekly.py）。新カードにせずここへ足す
      const hitWeeks = limitHitsWeekly(extraMet.filter((r) => r.metric === "ai_usage_limit_hits").map((r) => ({ recorded_at: r.recorded_at, value: r.value })), weeks9);
      const hitNow = hitWeeks[hitWeeks.length - 1] ?? hitWeeks.slice(0, -1).reverse().find((v) => v != null) ?? null;
      extra.ai = { rows, generatedAt: p.generated_at, limitHits: extraMetRes.error ? null : hitNow };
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
        detail: `${unread ? `${unread}。` : ""}今の使用率: ${mains.map((r) => `${r.agent_label} ${Math.round(r.used_percent as number)}%${r.stale ? "（古い）" : ""}`).join("・")}。${hitText}`,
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
    extra.schedule = { counts: c, rate: today.rate, stale: swStale, collectedAt: swMeta.collected_at ?? null };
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
  {
    const days = commuteDays((commuteRes.data || []) as { payload: unknown }[]);
    const span = lastDays(now, COMMUTE_WINDOW * 2);
    const cur = commuteSum(days, span[COMMUTE_WINDOW], span[span.length - 1]);
    const before = commuteSum(days, span[0], span[COMMUTE_WINDOW - 1]);
    const comparable = cur.counted >= COMMUTE_MIN_DAYS && before.counted >= COMMUTE_MIN_DAYS;
    const recent = days.filter((d) => d.day >= span[COMMUTE_WINDOW]);
    const last = [...recent].reverse().find((d) => d.spoken != null);
    const m = meta.get("kpi_commute_brief");
    let failed: string | null = commuteRes.error?.message ?? null;
    let countedAt: string | null = null;
    try {
      const v = m ? (JSON.parse(m.value) as { generated_at?: string; ok?: boolean; error?: string }) : null;
      countedAt = v?.generated_at ?? null;
      if (v && !v.ok) failed = failed ?? (v.error || "数えられなかった");
    } catch {
      failed = failed ?? "集計の記録が読めない";
    }
    const age = ageLabel(countedAt, now);
    const connected = days.length > 0;
    cards.push({
      id: "commute_brief",
      name: "通勤ブリーフ：話した件数÷載せた件数",
      value: !connected ? "未接続" : cur.rate == null ? "まとめなし" : `${cur.rate}%`,
      valueLabel: connected ? `直近${COMMUTE_WINDOW}日・まとめがあった日（${cur.counted}/${cur.briefs}日）だけの率` : undefined,
      num: cur.rate,
      prev: comparable ? before.rate : null,
      deltaNote: comparable ? null : `前の${COMMUTE_WINDOW}日と比べるには、まとめのある日が両方に${COMMUTE_MIN_DAYS}日以上要る`,
      unit: "%",
      digits: 0,
      better: "up",
      detail: connected
        ? `話した ${cur.spoken}件÷載せた ${cur.loaded}件（うち ${cur.estimated}日は突き合わせの推定で、少なめに出る）。まとめが無く数えられない日 ${cur.briefs - cur.counted}日。` +
          (last ? `最新 ${last.day.slice(5).replace("-", "/")} は ${last.spoken}/${last.loaded}件` : "")
        : undefined,
      target: "未定",
      draft: true,
      state: connected ? "draft" : "unconnected",
      issue: failed ? `集計に失敗: ${failed.slice(0, 60)}` : null,
      delta: comparable ? deltaText(cur.rate, before.rate, "pt") : null,
      deltaLabel: `前の${COMMUTE_WINDOW}日比`,
      spark: recent.map(commuteRate),
      sparkDates: recent.map((d) => d.day.slice(5).replace("-", "/")),
      sparkLabel: "話した割合（ブリーフを出した日ごと・欠けはまとめなし）",
      freshness: countedAt ? `集計 ${age.text}` : "—",
      stale: connected && (!!failed || !countedAt || Date.parse(countedAt) < now - 2 * DAY),
      source: "metrics kpi_commute_brief（Mac の scripts/jarvis_kpi_commute_brief.py・朝の Mac 更新。#ai-hub のブリーフ本文と、ジュゲムのまとめ・判断ログ commute_voice を読む）",
      definition:
        "載せた＝ブリーフのメールと判断待ちの項目（続きも含む。ニュースと報告だけの物は除く）。話した＝ジュゲムのまとめに「話した件数」の数字があればそれ、無ければ載せた項目のうち、まとめか判断ログに出てくる物の数（推定・言い換えは拾えないので少なめ）。まとめが無い日は、話さなかったのか書かれなかったのか分からないので、0 とせず率に入れない。その日の分は次の朝に入る。",
    });
  }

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

  /* パートナーの止まり（アイテム826）。/partners と同じ読み出し・同じ数え方 */
  {
    const board = await loadPartnerBoard(now).catch(() => null);
    const ok = !!board?.mattersOk;
    const n = board && ok ? boardCounts(board) : null;
    const unread = board?.unread ? `未返信 ${board.unread.length}件` : "未返信を読めません";
    cards.push({
      id: "partner_stall",
      name: "パートナーの止まり",
      value: n ? `${n.stalled}件` : "読めません",
      valueLabel: n ? `追っている用件 ${n.open}件のうち止まっている物・${unread}` : undefined,
      num: n ? n.stalled : null,
      unit: "件",
      digits: 0,
      better: "down",
      goal: 0,
      detail: n ? `資料待ち ${n.waits.docs}・相手待ち ${n.waits.them}・本人の判断待ち ${n.waits.owner}。期限切れ ${n.overdue}・待ちが長い ${n.long}` : undefined,
      target: "期限切れ・長い待ち・判断待ちを残さない（0件）",
      draft: true,
      // 1件も登録が無い時の0件を「達成」と見せない
      state: !n ? "unconnected" : !board?.matters.length ? "preparing" : n.stalled ? "behind" : "ok",
      needsOwner: n?.owner ? `本人の判断待ち ${n.owner}件` : null,
      delta: null,
      spark: [],
      freshness: board?.watchedAt ? `見張り ${board.watchedAt.slice(0, 10)}` : "見張り 未確認",
      source: "Supabase comm_items（payload.matter・work_status・due_on）と triage_items。見張りは scripts/jarvis_record_health_watch.py（毎朝 7:10）",
      definition:
        "止まり＝期限を過ぎた用件、期限の無い資料待ち・相手待ちが7日以上の用件、本人の判断待ちの用件（重なっても1件）。用件は試しに2社だけ登録しているので、ほかの社の残りは数えていない。未返信は判断デスクのパートナーの未処理の数。",
      href: "/partners",
    });
  }

  /* 7. 大家業 CF */
  {
    const rows = (cf.data || []) as CfRow[];
    const avgs = rentalAverages(rows, now).slice(-6);
    const last = avgs[avgs.length - 1];
    const prev = avgs[avgs.length - 2];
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
    const path = last ? cfGap(last.avg, CF_TARGET_YEN, perDeal) : null;
    const gapText = !path ? undefined : path.reached ? "平均が目標に届いています" : `目標まで あと ${yen(path.gap)}（目標 − 平均）${path.deals != null ? `・あと ${path.deals}件（1件の目安で割った数）` : "・あと何件: 1件あたりの目安が未設定"}`;
    cards.push({
      id: "landlord_cf",
      name: "大家業：月 CF",
      value: last ? yen(last.avg) : "未接続",
      valueLabel: last ? `賃貸だけの手残りの平均（${last.from}〜${last.ym}・${last.months}か月・法人＋個人・返済後）` : undefined,
      subValue: last ? `単月 ${last.ym} は ${yen(last.single)}` : undefined,
      num: last ? last.avg : null,
      prev: prev ? prev.avg : null,
      unit: "円",
      better: "up",
      goal: CF_TARGET_YEN,
      sparkDates: avgs.map((x) => x.ym),
      detail: gapText,
      target: `月 ${yen(CF_TARGET_YEN)}（${CF_PATH_TARGET_YEARS}までに）`,
      state: !last ? "unconnected" : last.avg >= CF_TARGET_YEN ? "ok" : "behind",
      delta: last && prev ? deltaText(last.avg, prev.avg, "円") : null,
      deltaLabel: "前の月までの平均比",
      spark: avgs.map((x) => x.avg),
      sparkLabel: "その月までの平均",
      freshness: fin?.value ? `財務の写し ${formatJstYmdHm(String(fin.value))}` : "写しの時刻なし",
      source: "metrics rent_income − rental_expense（Zaim CSV から法人・個人別。/metrics の「大家業の手残り」と同じ）。1件あたりの目安は sync_meta kpi_cf_path_settings（設定値）",
      definition:
        "法人と個人の賃貸だけの手残り＝家賃 − 賃貸経営の支出（ローン返済・修繕費・管理費・税・保険を含む）。給与や生活費は入れない。大きい数字は済んだ月の平均（最大12か月）。今月と、家賃・経費の記録が法人・個人でそろわない月は入れない。目標まで＝目標 − 平均。到達の月は出さない（一時の出費で見積もりが振れるため）。あと何件＝足りない額÷1件あたりの CF の目安（設定値・Mac の scripts/jarvis_owner_checkin.py cf-setting で置く。未設定なら出さない）。",
      href: "/metrics",
    });
  }

  /* 8. Zaim 連携（分母＝画面の全口座） */
  let zaim: ZaimKpi | null = null;
  {
    const m = meta.get("kpi_zaim_link");
    zaim = parseZaimKpi(m?.value);
    const pts = ((zaimHist.data || []) as { recorded_at: string; value: number; payload?: { basis?: string; snapshot_at?: string | null; observed_at?: string } | null }[])
      // 2026-12-08 に分母を名簿14口座→画面の全口座へ改めた。古い数え方の値は推移に混ぜない
      .filter((r) => r.payload?.basis === "screen_all_v2")
      // 写しが古いまま判定した日は推移に入れない（写しの日付が無い古い行はそのまま）
      .filter((r) => !r.payload?.snapshot_at || !zaimSnapshotOld(r.payload.snapshot_at, Date.parse(r.payload.observed_at || `${r.recorded_at}T12:00:00+09:00`)))
      .map((r) => ({ day: r.recorded_at, value: Number(r.value) }));
    const k = zaim?.kpi;
    const top = (zaim?.top_stopped || []).slice(0, 3);
    const old = zaim ? zaimSnapshotOld(zaim.snapshot_at, now) : null;
    const zaimPrev = old ? null : valueDaysAgo(pts, now, 7);
    cards.push({
      id: "zaim_link",
      name: "Zaim 連携：正常な口座の割合",
      value: k?.ok_ratio != null ? `${k.ok_ratio}%` : "未接続",
      valueLabel: k?.ok_ratio != null ? `正常な口座 ${k.ok}/${k.linkable}` : undefined,
      num: k?.ok_ratio ?? null,
      prev: zaimPrev,
      deltaNote: old ? "前週比なし（写しが古いため）" : null,
      noTrend: !!old,
      issue: old ? `${old}。止まりの数は今と違うことがある` : null,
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
      delta: k?.ok_ratio != null ? deltaText(k.ok_ratio, zaimPrev, "pt", 1) : null,
      spark: weeklyLast(pts, weeks9),
      sparkLabel: "正常の割合（週の最後の値）",
      freshness: zaim ? `判定 ${formatJstYmdHm(zaim.generated_at)}${old ? `・${old}` : ""}` : "—",
      stale: !zaim || !!old || (ageLabel(zaim.generated_at, now).hours ?? 99) > 36,
      source: "sync_meta.kpi_zaim_link と metrics kpi_zaim_link_ok_ratio（scripts/jarvis_zaim_link_kpi.py・毎日 12:00 の CSV 取込みの後）",
      definition:
        `分母＝Zaim の連携設定ページの全口座（＋名簿にあるが画面で個別に見えない口座）−既知の連携不可−Zaim で非表示の口座−松野さんが「解除」と決めた口座。正常＝更新が閾値内の口座と「手動で続ける」と決めた口座。手動のみ・長期停止は松野さんが決めるまで分母に入れたまま「要判断」。名簿（監視の対象）に無い口座は自動で「名簿外」と数える。連携設定ページの写し（手動口座の更新の回が保存する）が${ZAIM_SNAPSHOT_MAX_DAYS}日より古い間は「写しが古い」と出し、前週比と悪化の判定をしない。決めた区分は Mac の非公開ファイル .jarvis_state/zaim_link_decisions.private.json。送り方: Mac の scripts/jarvis_zaim_link_kpi.py --push。`,
      href: "/kpi/all?zaim=open#zaim-detail",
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
      href: "/kpi/all#portability-detail",
    });
  }

  /* D. 大きなプロジェクト */
  const mac = (() => {
    try {
      const v = meta.get("kpi_mac_sources")?.value;
      return v ? (JSON.parse(v) as { generated_at: string; line?: Record<string, unknown>; speaker?: SpeakerCopy; projects?: ProjectProgress[]; projects_error?: string; wait?: { orca_days?: number[]; orca_n?: number } }) : null;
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
    const missingN = typeof line?.missing_blocks === "number" ? (line.missing_blocks as number) : null;
    const lv = lineRateView(seenN, missingN);
    const pts = ((lineHist.data || []) as { recorded_at: string; value: number; payload?: { seen?: unknown } | null }[]).filter((r) => lineRateCounts(r.payload)).map((r) => ({ day: r.recorded_at, value: Number(r.value) }));
    cards.push({
      id: "line_text_rate",
      name: "LINE の本文取得率",
      value: rate == null ? "未接続" : `${rate}%`,
      valueLabel: rate == null ? undefined : `本文（文字）が取れた割合${lv.why ? `・参考（${lv.why}）` : ""}`,
      num: rate,
      prev: lv.judge ? valueDaysAgo(pts, now, 7) : null,
      deltaNote: lv.why ? "前週比なし" : null,
      noTrend: !lv.judge,
      unit: "%",
      digits: 1,
      better: "up",
      sparkDates: weeks9.map((x) => `${x.slice(5).replace("-", "/")}の週`),
      detail:
        rate == null
          ? line?.error ? "LINE の点検結果を読めませんでした（中身は定義の中）" : "Mac からの写しがまだ届いていません（送り方は定義の中）"
          : `見た ${line?.decode_seen ?? "—"}件のうち本文が取れた ${line?.decode_textual ?? "—"}件${missingN != null ? `・やり取りに残る欠け ${missingN}件` : ""}`,
      target: "上げる（数の目標は未定）",
      draft: true,
      state: rate == null ? "unconnected" : "draft",
      delta: rate != null && lv.judge ? deltaText(rate, valueDaysAgo(pts, now, 7), "pt", 1) : null,
      spark: weeklyLast(pts, weeks9),
      sparkLabel: "本文取得率（週の最後の値）",
      freshness: line?.generated_at ? `点検 ${String(line.generated_at).slice(0, 16).replace("T", " ")}` : "—",
      source: "CHRLINE 点検（line_unofficial_poc/.line_auth/.chrline_line_health_last.json の textual_rate_pct）",
      definition: `CHRLINE で解読を試みたメッセージのうち、本文（文字）が取れた割合。欠けている本文が無い時・見た件数が${LINE_RATE_MIN_BASE}件未満の時は、率を良し悪しに使わない（色と前週比を付けず、推移にも入れない）。送り方: Mac の scripts/jarvis_kpi_mac_push.py --push。${line?.error ? ` 読めなかった理由: ${String(line.error).slice(0, 120)}` : ""}`,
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
    if (!failed && h) extra.backup = { day, rate: h.rate, ok: h.ok, unknown: h.unknown, hold: TIME_MACHINE_HOLD, items: h.items.map((i) => ({ label: i.label, status: i.status, every: BACKUP_WINDOW[i.cadence].label })) };
    cards.push({
      id: "backup_health",
      name: "バックアップの健全さ",
      value: failed ? "取得失敗" : h?.rate == null ? "記録なし" : `${h.rate}%`,
      valueLabel: failed || !h ? undefined : `守る対象のうち周期どおりに成功した割合（${h.ok}/${h.items.length}件が確認できた成功）`,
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
          ? `${h.items.map((i) => `${i.label} ${mark(i.status)}`).join("・")}・${TIME_MACHINE_HOLD}`
          : "定時の見張りにバックアップの行がまだありません",
      issue: h && h.unknown > 0 ? `${h.unknown}件は最終成功の記録なし（確認できていない）` : null,
      target: "100%（守る対象が全部、周期どおりに成功）",
      state: failed ? "unconnected" : h?.rate == null ? "unconnected" : (h.rate as number) >= 100 ? "ok" : "behind",
      delta: null,
      spark: weekly,
      sparkLabel: "守れた割合（週の最後の日）",
      freshness: day ? `定時の見張り ${day}` : "—",
      stale: !day,
      source: "schedule_heartbeats（Mac の定時の見張り scripts/jarvis_schedule_watch.py が30分ごとに集める）",
      definition:
        `対象は今ある物だけ: ${BACKUP_TARGETS.map((t) => `${t.label}（${BACKUP_WINDOW[t.cadence].label}）`).join("・")}。最終成功が、毎日の物は${BACKUP_WINDOW.daily.within}、週1の物は${BACKUP_WINDOW.weekly.within}で、結果が失敗でも赤でもなければ成功。分母は成功か失敗と分かった対象。最終成功の記録が無い対象は 0 にせず「記録なし」と別に出す。${TIME_MACHINE_HOLD}なので対象に入れない（始めたら足す）。2026-12-26 に周期ごとの判定へ改めた（それまでは全部24時間で見ていた）。`,
      href: "/schedule-watch",
    });
  }

  /* K. 判断待ちの日数（アイテム457） */
  {
    // 一番新しい写しから数える（締めの分 C2）: キー盤の写し（5分おき）が朝の写しより新しければそちら。
    // 他の入口で答えて Needs you でなくなった物は、次の読み込みで待ちから消える
    const ow = orcaWaitNow({ days: mac?.wait?.orca_days, generatedAt: mac?.generated_at }, parseKeyBoard(meta.get(KEY_BOARD_SYNC_KEY)?.value), now);
    const orcaOk = !!ow;
    // 日数は「今まで」にそろえてある（朝の写しは、写した時刻から今までを足す。アイテム589）
    const orcaDays = ow ? ow.days : null;
    const deskRows = deskWaitRows((deskRes.data || []) as DeskWaitRow[]);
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
    if (!none)
      extra.wait = {
        n: st.n,
        median: st.median,
        over3: st.over3,
        oldest: all.length ? Math.max(...all) : null,
        orca: ow ? { n: ow.days.length, over3: orcaOver3, days: ow.days, items: ow.items.filter((i) => i.days > WAIT_LIMIT_DAYS), from: ow.from } : null,
        desk: deskOk ? { n: deskRows.length, over3: deskOver3, days: deskDays } : null,
        missing,
        weekly,
      };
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
      freshness: ow?.at ? `Orca 写し ${formatJstYmdHm(ow.at)}${ow.from === "keys" ? "（5分おきの写し）" : "（朝の写し）"}` : "—",
      stale: !ow?.at,
      source: "Orca のアイテム（status=needs_you。朝の写し＝Mac の scripts/jarvis_kpi_mac_push.py／5分おきの写し＝scripts/request_deck_export.py --push の sync_meta kpi_key_board。新しい方から数える）と triage_items（status=pending・人が見るべき物＝lib/deskWorthy）",
      definition:
        `待ち日数＝Orca は最後に動いた日から、デスクは受け取った日から今まで（Orca は朝の写しの日数に写した時刻から今までを足す）。Orca は、5分おきの写し（キー盤と同じ物）が朝の写しより新しければそちらの「今 Needs you の物」だけを数える（アイテム・Watch DM・通勤ブリーフなど他の入口で答えた物は、次の写しの後の読み込みで待ちから消える）。取れる物から数える: Orca の Needs you とデスクの確認待ち（取込の経路が違う同じメールは1件に数える）。Todoist・ループウェアの他の確認待ちはまだ入れていない（取れたら足す）。元が読めない時は 0 にせず「数えられていない」と出す。推移と前週比は合算の中央値（metrics ${WAIT_ALL_METRIC}・Mac の scripts/jarvis_kpi_mac_push.py --push が毎日残す）だけで出す。2026-12-19 までの推移は Orca の分だけ（kpi_wait_median_days）で物差しが違うため、合算の記録が前週分そろうまでは前週比を出さない。`,
      href: "/mail",
    });
  }

  /* L. 買い進めの手数（アイテム457） */
  {
    const f = dealRes;
    const li = weeks9.length - 1;
    const failed = f.failed;
    const wk = (arr: number[]) => arr.slice(-4).join("→");
    if (!failed) extra.deal = { all: f.all, kept: f.kept, inq: f.inq };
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
    // 期日切れの正は kpi_todoist_day（松野さんのトークンで全プロジェクト・アイテム592）。
    // 前の元（kpi_todoist_overdue）は共有プロジェクトだけの数で食い違うので、ここでは使わない
    const weekly = overdueWeekly(tdv.series, weeks9);
    const cur = latestOverdue(tdv.series);
    const odFailed = !!tdv.error;
    const deskOk = !deskRes.error;
    const deskN = deskOk ? deskWaitRows((deskRes.data || []) as DeskWaitRow[]).length : null;
    cards.push({
      id: "overdue_backlog",
      name: "期日切れと確認待ちの溜まり",
      value: odFailed ? "取得失敗" : cur ? `${cur.value}件` : "記録なし",
      valueLabel: cur ? `Todoist の期日切れ（デスクの確認待ち ${deskN ?? "取得失敗"}件）` : undefined,
      num: cur ? cur.value : null,
      prev: weekly.length > 1 ? weekly[weekly.length - 2] : null,
      unit: "件",
      better: "down",
      goal: 0,
      sparkDates: sparkDatesW,
      detail: cur
        ? `デスクの確認待ち ${deskN ?? "取得失敗"}件（受け取ったまま判断していない・人が見るべき物）`
        : `Todoist の期日切れはまだ記録がありません（Mac の scripts/jarvis_kpi_todoist_daily.py --push が毎日書きます）。デスクの確認待ち ${deskN ?? "取得失敗"}件`,
      target: "期日切れ 0件・確認待ちは溜めない（数の目標は未定）",
      state: odFailed || !cur ? "unconnected" : cur.value === 0 ? "ok" : "behind",
      delta: null,
      spark: weekly,
      sparkLabel: "Todoist の期日切れ（週の最後の値・実数を見た日だけ）",
      freshness: cur ? `最新 ${cur.day}` : "—",
      stale: !cur,
      source: "metrics kpi_todoist_day の overdue（Mac の scripts/jarvis_kpi_todoist_daily.py・「Todoist の件数」と同じ元）と triage_items（status=pending・lib/deskWorthy）",
      definition:
        "期日切れ＝Todoist の残タスクのうち期日が今日より前の物（期日が無い物は数えない・全プロジェクト）。2026-12-23 に元を「Todoist の件数」と同じ kpi_todoist_day にそろえた（それまでは共有プロジェクトだけの数で、推移はつながらない）。確認待ち＝デスクで松野さんの判断を待っているメール等（2027-01-02 から、AIナビの「新規登録の承認をお願いします」自動通知は 002 の持ち物なので数えない・人が返信した Re: は数える）。元が取れない時は 0 にせず「取得失敗」「記録なし」と出す。確認待ちの推移はまだ残していない。",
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
      detail: n == null ? "読み替え辞書を読めませんでした（確認待ちが無いとは限りません）" : "確認の画面で そう／印だけ／違う を選んで確定すると減る（まとめて答えられる）",
      target: "0件（溜めない）",
      draft: true,
      state: n == null ? "unconnected" : n === 0 ? "ok" : "behind",
      delta: null,
      spark: [],
      freshness: "今の値",
      source: "Supabase voice_corrections（status=proposed）",
      definition: "音声入力の読み替え辞書で、会話から推定しただけ（proposed）の組の数。",
      href: VOICE_REVIEW_HREF,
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
    if (!unconnected) extra.red = { views, lineDays, open: n.open, over: n.over, prevOver: n.prevOver ?? null, ownerWait, collectedAt, spark: n.spark, sparkDates: n.sparkDates };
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
        "同じ見出し・社員番号の 🔴 を1つの信号にまとめ、初めて赤の日から何日続いたかを数える。🟢が来たら終わり（🟡では終わらない）、8日赤が来なければ解消（516 業者開拓は、元の見張りが正常に戻り、赤の後の日に送信があれば解消）。線は赤が出てから6日目（12/19 の4者協議: ラス隊長が手を打ってから3日。sync_meta.red_streak_settings）。",
      href: "/kpi/red",
    });
  }

  /* G. 声紋の話者判定の迷い率（アイテム589） */
  {
    const sp = mac?.speaker || null;
    const v = speakerUnsureView(sp);
    const late = sp?.late ?? 0;
    cards.push({
      id: "speaker_unsure",
      name: "声紋の話者判定の迷い率",
      value: v.rate == null ? "未接続" : `${v.rate}%`,
      valueLabel: v.rate == null ? undefined : `直近の録音${v.n}本で迷いとした区間の割合`,
      num: v.rate,
      prev: v.prev,
      deltaLabel: "前の10本比",
      deltaNote: v.rate != null && v.prev == null ? "前の10本がまだそろっていない" : null,
      unit: "%",
      digits: 1,
      better: "down",
      detail:
        v.rate == null
          ? sp?.error ? "話者判定の記録を読めませんでした（中身は定義の中）" : "Mac からの写しがまだ届いていません（送り方は定義の中）"
          : `話者を付けた ${v.judged}区間のうち迷い ${v.unsure}区間${late ? `・まだ判定していない録音 ${late}本` : ""}${sp?.not_done ? `・判定できなかった録音 ${sp.not_done}本` : ""}`,
      target: "下げる（数はアイテム364 の結果を見て決める）",
      draft: true,
      state: v.rate == null ? "unconnected" : "draft",
      delta: v.rate != null && v.prev != null ? deltaText(v.rate, v.prev, "pt", 1) : null,
      spark: v.each.map((r) => r.rate),
      sparkDates: v.each.map((r) => r.day.slice(5).replace("-", "/")),
      sparkLabel: "録音1本ごとの迷い率（古い→新しい）",
      freshness: v.lastDay ? `${v.lastDay} の録音まで・写し ${formatJstYmdHm(mac?.generated_at)}` : "—",
      stale: v.rate != null && (late > 0 || (ageLabel(mac?.generated_at, now).hours ?? 99) > 36),
      source: "話者判定の記録（Mac の ~/.jarvis_state/speaker_id/state.json）→ sync_meta kpi_mac_sources",
      definition: `話者を自動で付けた区間のうち、確からしさが線より低く「迷い」とした区間の割合。短すぎるなどで判定しなかった区間は分母に入れない。迷いの線は scripts/jarvis_speakly_label.py の既定値（1位と2位の声の差 0.1 未満、または名前を付けた人の声紋との近さ 0.35 未満）で、線を変えると率も動く。12/28 までの記録は割合から件数へ戻したので、1本につき1区間ほどずれることがある。写すのは件数と日付だけ。送り方: Mac の scripts/jarvis_kpi_mac_push.py --push（毎朝）。${sp?.error ? ` 読めなかった理由: ${sp.error.slice(0, 120)}` : ""}`,
    });
  }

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
    // Todoist の「今の残数」は kpi_todoist_day の残りに合わせる（数字の元を1つに・アイテム592）
    series:
      f.entity === "todoist"
        ? alignOpenNow(flowSeries(flowRows.filter((r) => r.entity === f.entity), weeks9), latestRemaining(tdv.series))
        : flowSeries(flowRows.filter((r) => r.entity === f.entity), weeks9),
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
      href: "/kpi/all#flow-orca",
    });
  }

  /* H. UI/UX 点数（config/uiux_scorecard.json・採点が足されれば推移が伸びる） */
  {
    const g = goalAt(todayJst(new Date(now)));
    const region = g?.target_region || "japan";
    const other = region === "japan" ? "world" : "japan";
    const goal = g ? g[region] : null;
    const regionLabel = REGION_LABEL[region];
    const methods = new Map(sortedEvaluations(uiuxScorecard.evaluations).map((e) => [e.date, e.method]));
    // 3枚（アプリごと）を1枚に（アイテム457 B）。採点（毎日の磨き・日曜の全軸）ごとに、アプリの平均点で推移を残す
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
    // 毎日の磨きは触った軸だけ採点するので、鮮度は最新の日付でなく、いちばん古い軸の採点日で見る
    const fullDate = oldestAxisDate(uiuxScorecard.apps, uiuxScorecard.axes, uiuxScorecard.evaluations);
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
      target: goal != null ? `${regionLabel}の一流水準 ${goal}点（採点表の goals）。毎日の磨きで触った軸を、日曜に全軸を採点し直して更新` : "未定",
      state: last == null ? "unconnected" : goal != null && last >= goal ? "ok" : goal != null ? "behind" : "draft",
      delta: null,
      spark: pts,
      sparkDates: dates,
      sparkLabel: `${regionLabel}基準の平均点（採点ごと）`,
      freshness: last != null ? `採点 ${lastDate}・全軸の採点し直し ${fullDate ?? "記録なし"}` : "—",
      stale: last == null || fullDate == null || Date.parse(`${fullDate}T00:00:00+09:00`) < now - FULL_RESCORE_MAX_DAYS * DAY,
      source: "apps/jarvis-dashboard/config/uiux_scorecard.json の evaluations（採点のたびに末尾へ追加）",
      definition:
        "アプリごとに8項目（わかりやすさ・速さ・手数の少なさ・見た目・状態の伝わり方・スマホ・集中・読みやすさ）を各0〜10で採点し、平均×10 で100点換算。この枚はアプリの平均。比較相手と同水準＝10。目標は採点表の goals（一流水準＝各項目で比較相手の8割＝80点）。アプリ別の点は補足に出す。",
      href: "/",
    });
  }

  const value = await loadValue(createServiceClient());
  cards.push(...valueCards(value));
  return { now, weeks9, cards, flows, vol, decError: dec.error, tdv, zaim, port, extra, value };
}

export type KpiData = Awaited<ReturnType<typeof loadKpi>>;
