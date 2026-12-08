import Shell from "@/components/Shell";
import { createServiceClient } from "@/lib/supabase/admin";
import { createClient } from "@/lib/supabase/server";
import { formatJstYmdHm } from "@/lib/formatJst";
import { parseAiUsage, viewRows, historyRows } from "@/lib/aiUsage";
import changesData from "@/data/agentTeamChanges.json";
import {
  STATE_LABEL,
  ageLabel,
  decisionWeekly,
  deltaText,
  diaryDays,
  lastWeeks,
  monthlyCf,
  paceWeekly,
  parseZaimKpi,
  projectEta,
  scheduleHealth,
  sortCards,
  splitGraduated,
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
} from "@/lib/kpi";

export const dynamic = "force-dynamic";

/** 大家業の目標（月 CF）。松野さんの言葉「月 CF 50万円」 */
const CF_TARGET_YEN = 500_000;
const DAY = 86_400_000;

type Sb = NonNullable<ReturnType<typeof createServiceClient>> | Awaited<ReturnType<typeof createClient>>;

async function fetchDecisions(sb: Sb, sinceIso: string): Promise<{ rows: DecisionRow[]; error?: string }> {
  const rows: DecisionRow[] = [];
  for (let page = 0; page < 8; page++) {
    const { data, error } = await sb
      .from("owner_decisions")
      .select("decided_at,source,psrc:payload->>source,by:payload->>decided_by,sd:payload->>source_detail")
      .gte("decided_at", sinceIso)
      .order("decided_at", { ascending: true })
      .range(page * 1000, page * 1000 + 999);
    if (error) return { rows, error: error.message };
    rows.push(...((data || []) as DecisionRow[]));
    if (!data || data.length < 1000) break;
  }
  return { rows };
}

function yen(n: number) {
  return `${Math.round(n).toLocaleString("ja-JP")}円`;
}

function Spark({ values, label }: { values: (number | null)[]; label?: string }) {
  const nums = values.filter((v): v is number => v != null && Number.isFinite(v));
  if (nums.length < 2) return <p className="kpi-spark-empty meta">推移はまだ{nums.length ? "1点だけ" : "ありません"}</p>;
  const W = 120;
  const H = 28;
  const min = Math.min(...nums);
  const max = Math.max(...nums);
  const span = max - min || 1;
  const step = values.length > 1 ? W / (values.length - 1) : W;
  const pts: string[] = [];
  values.forEach((v, i) => {
    if (v == null || !Number.isFinite(v)) return;
    pts.push(`${(i * step).toFixed(1)},${(H - 3 - ((v - min) / span) * (H - 6)).toFixed(1)}`);
  });
  const last = pts[pts.length - 1].split(",");
  return (
    <div className="kpi-spark">
      <svg viewBox={`0 0 ${W} ${H}`} width={W} height={H} role="img" aria-label={label || "推移"}>
        <polyline points={pts.join(" ")} fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinejoin="round" />
        <circle cx={last[0]} cy={last[1]} r="2.4" fill="currentColor" />
      </svg>
      {label ? <span className="meta">{label}</span> : null}
    </div>
  );
}

function Card({ c }: { c: KpiCard & { graduatedOn?: string } }) {
  const st = STATE_LABEL[c.state];
  return (
    <article className={`kpi-card state-${c.state}`} id={`kpi-${c.id}`}>
      <header className="kpi-card-head">
        <h3>{c.name}</h3>
        <span className={`cursor-usage-badge tone-${st.tone}`}>{st.text}</span>
      </header>
      <p className="kpi-value">{c.value}</p>
      {c.detail ? <p className="kpi-detail">{c.detail}</p> : null}
      <dl className="kpi-facts">
        <div>
          <dt>目標</dt>
          <dd>
            {c.target}
            {c.draft ? <span className="kpi-draft">定義案</span> : null}
          </dd>
        </div>
        <div>
          <dt>{c.deltaLabel || "前週比"}</dt>
          <dd>{c.delta ?? "—"}</dd>
        </div>
        <div>
          <dt>鮮度</dt>
          <dd className={c.stale ? "kpi-stale" : ""}>{c.freshness}</dd>
        </div>
      </dl>
      {c.state === "unconnected" || c.state === "preparing" ? null : <Spark values={c.spark} label={c.sparkLabel} />}
      <details className="kpi-def">
        <summary>定義とデータ元</summary>
        <p>{c.definition}</p>
        <p className="meta">データ元: {c.source}</p>
        {c.href ? (
          <p className="meta">
            <a href={c.href}>詳しい画面へ</a>
          </p>
        ) : null}
      </details>
    </article>
  );
}

export default async function KpiPage() {
  const sb: Sb = createServiceClient() || (await createClient());
  const now = Date.now();
  const weeks9 = lastWeeks(now, 9); // 最後は今週（途中）
  const weeks = weeks9.slice(0, 8); // 済んだ8週
  const since = new Date(Date.parse(`${weeks9[0]}T00:00:00+09:00`)).toISOString();

  const [dec, metaRes, zaimHist, activity, cf, lineHist, integ, voice] = await Promise.all([
    fetchDecisions(sb, since),
    sb.from("sync_meta").select("key,value,updated_at").in("key", ["ai_usage_now", "kpi_zaim_link", "kpi_mac_sources", "finance_pushed_at"]),
    sb
      .from("metrics")
      .select("recorded_at,value")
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
      value: dec.error ? "読めない" : `松野さん ${w.owner[i]}件・ボット ${w.bot[i]}件`,
      detail: dec.error
        ? `owner_decisions を読めませんでした（${dec.error.slice(0, 60)}）`
        : `先週（${weeks[i]}〜）。ボットが決めて事後報告した割合 ${w.share[i] ?? "—"}%`,
      target: "松野さんの判断は舵取りだけに寄せ、聞くまでもない確認を減らす（数の目標は未定）",
      draft: true,
      state: dec.error ? "unconnected" : "draft",
      delta: deltaText(w.share[i], w.share[i - 1], "pt"),
      spark: w.share.slice(0, 8),
      sparkLabel: "ボット事後報告の割合（8週）",
      freshness: dec.error ? "読めない" : `最新の判断 ${age.text}`,
      source: "Supabase owner_decisions（全 surface）",
      definition:
        "ボット＝payload.decided_by が bot か source_detail が script_…。松野さん＝payload の decided_by／source が owner、または人が押す入口（slack・loopware・dashboard・kurashift）。どちらとも言えない行（DB トリガー等）は数えない。「時間のうち判断の割合」「聞くまでもない確認の割合」は時間・確認の種類の記録がまだ無く、測れない。",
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
      value: v == null ? "未接続" : `記録率 ${v}%（アイテムの答え）`,
      detail: cur
        ? `${cur.check_date} の点検: 答え ${cur.metrics?.answers ?? "—"}件・未記録 ${cur.metrics?.unrecorded ?? "—"}件。` +
          (zero.length ? ` 判断ログが0件の入口: ${zero.map((z) => z.check_name.replace("owner_decisions:", "")).join("・")}` : "")
        : "アイテムの答えの点検結果がまだありません",
      target: "取りこぼし 0（記録率 100%）。Slack・Orca チャットの分とボット別は未接続",
      draft: true,
      state: v == null ? "unconnected" : v >= 100 && zero.length === 0 ? "ok" : "behind",
      delta: deltaText(v, rate(prev), "pt", 1),
      spark: daysAsc.map((r) => rate(r)),
      sparkLabel: "アイテムの答えの記録率（日ごと）",
      freshness: cur ? `点検 ${cur.check_date}` : "点検なし",
      stale: !cur || Date.parse(`${cur.check_date}T00:00:00+09:00`) < now - 2 * DAY,
      source: "Supabase integrity_checks（scripts/jarvis_record_health_watch.py・毎朝）",
      definition:
        "Orca アイテムでの松野さんの答えのうち、判断ログ（owner_decisions）に残った割合。Slack・Orca チャットでの判断は分母（下した判断の数）がまだ数えられず未接続。入口ごとに判断ログが0件の日は「取りこぼしの疑い」として横に出す。全ボット・スペシャリスト別は、答えの記録にボット名を足してから。安定したら卒業の印（lib/kpi.ts の GRADUATED）で外し、記録は続ける。",
      href: "/agent-team",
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
    const ok = last && last.created >= 1 && last.promoted >= 1;
    cards.push({
      id: "agent_pace",
      name: "社員づくりのペース",
      value: last ? `新規 ${last.created}体・運用格上げ ${last.promoted}件` : "読めない",
      detail: last ? `${last.week}〜${last.end} の週` : undefined,
      target: "週に新規1体・運用格上げ1件",
      state: !last ? "unconnected" : ok ? "ok" : "behind",
      delta: last && prev ? `新規 ${deltaText(last.created, prev.created) ?? "—"}・格上げ ${deltaText(last.promoted, prev.promoted) ?? "—"}` : null,
      spark: pw.map((w) => w.created + w.promoted),
      sparkLabel: "新規＋格上げ（週）",
      freshness: last ? `${last.end} までの週` : "—",
      source: "data/agentTeamChanges.json（agents_registry.yaml の週ごとの差・scripts/agent_team_weekly_changes.py）",
      definition:
        "新規＝registry に社員が増えた数。運用格上げ＝段階が「運用確認」か「運用」へ上がった数（定義案）。週は月曜始まり（日本時間）。",
      href: "/agent-team",
    });
  }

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
      const hist = historyRows(p, "claude.weekly", now).slice(0, 8).reverse();
      cards.push({
        id: "ai_usage",
        name: "AI 使用量",
        value: failed + stale === 0 ? `${rows.length}枠すべて読めている` : `読めない ${failed}・古い ${stale}（全${rows.length}枠）`,
        detail: mains.map((r) => `${r.agent_label} ${Math.round(r.used_percent as number)}%${r.stale ? "（古い）" : ""}`).join("・"),
        target: "取得失敗・古い値 0。使用率とペースは /ai-usage の判断どおり",
        state: failed + stale === 0 ? "ok" : "behind",
        delta: null,
        spark: hist.map((h) => h.peak),
        sparkLabel: "Claude 週枠の最大（週）",
        freshness: `写し ${formatJstYmdHm(p.generated_at)}`,
        stale: ageLabel(p.generated_at, now).hours != null && (ageLabel(p.generated_at, now).hours as number) > 6,
        source: "sync_meta.ai_usage_now（scripts/jarvis_ai_usage_snapshot.py）",
        definition: "4者の枠ごとの使用率。値が無い枠＝取得失敗、3時間より古い値＝古い。前週比は週枠の最大で /ai-usage を見る。",
        href: "/ai-usage",
      });
    }
  }

  /* 5. 定時実行の健全さ */
  {
    const h = scheduleHealth((activity.data || []) as ActivityMetricRow[]);
    const last = h[h.length - 1];
    const prev = h[h.length - 2];
    const ok = last && last.rate != null && last.rate >= 95 && last.fail === 0 && last.missed === 0;
    cards.push({
      id: "schedule_health",
      name: "定時実行の健全さ",
      value: last ? `走った ${last.rate ?? "—"}%・失敗 ${last.fail}・走らず ${last.missed}体` : "未接続",
      detail: last ? `予定がある社員 ${last.agents}体・予定 ${last.exp}回のうち ${last.ran}回（${last.day} までの1週）` : undefined,
      target: "走った割合 95%以上・失敗 0・走らなかった社員 0",
      draft: true,
      state: !last ? "unconnected" : ok ? "ok" : "behind",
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
    const have = days.filter((d) => d.mac != null);
    const macOk = have.filter((d) => d.mac === "ok").length;
    const driveOk = days.filter((d) => d.drive === "ok").length;
    const miss = days.filter((d) => d.mac === "miss" || d.drive === "miss");
    const none = days.filter((d) => d.mac == null).length;
    cards.push({
      id: "daily_log",
      name: "車で話したデイリーログ",
      value: have.length ? `Mac ${macOk}/${have.length}日・iPhone で見られる ${driveOk}/${have.length}日` : "未接続",
      detail:
        `直近14日でログがあった日 ${have.length}日・無かった日 ${none}日。` +
        (miss.length ? ` 欠け: ${miss.map((d) => `${d.day.slice(5)}（${d.mac === "miss" ? "Mac" : ""}${d.drive === "miss" ? " Drive" : ""}）`).join("・")}` : ""),
      target: "話した日は毎日 Mac（Obsidian）に残り、Drive 経由で iPhone から見られる",
      draft: true,
      state: !have.length ? "unconnected" : miss.length ? "behind" : "ok",
      delta: null,
      spark: days.map((d) => (d.mac == null ? null : (d.mac === "ok" ? 1 : 0) + (d.drive === "ok" ? 1 : 0))),
      sparkLabel: "日ごと（2＝Mac と iPhone 両方）",
      freshness: have.length ? `最新のログ ${have[have.length - 1].day}` : "—",
      source: "Supabase integrity_checks の diary:〈日〉:mac／:drive（scripts/jarvis_record_health_watch.py）",
      definition:
        "Mac＝Obsidian の保管庫に日記ファイルがある（Obsidian に入った）。iPhone で見られる＝Google Drive 同期（OGD）の索引に載っている。点検の行が無い日は「ログ無し」。話したのに残らなかった日と、話していない日はまだ区別できない。",
    });
  }

  /* 7. 大家業 CF */
  {
    const mon = monthlyCf((cf.data || []) as CfRow[], now, 6);
    const last = mon[mon.length - 1];
    const prev = mon[mon.length - 2];
    const fin = meta.get("finance_pushed_at");
    cards.push({
      id: "landlord_cf",
      name: "大家業：月 CF",
      value: last ? `${yen(last.sum)}（${last.ym}）` : "未接続",
      detail: last ? `目標の ${Math.round((100 * last.sum) / CF_TARGET_YEN)}%。法人＋個人の手残り${last.complete ? "" : "（片方だけ）"}` : undefined,
      target: `月 ${yen(CF_TARGET_YEN)}`,
      state: !last ? "unconnected" : last.sum >= CF_TARGET_YEN ? "ok" : "behind",
      delta: last && prev ? deltaText(last.sum, prev.sum, "円") : null,
      deltaLabel: "前月比",
      spark: mon.map((x) => x.sum),
      sparkLabel: "月 CF（6か月）",
      freshness: fin?.value ? `財務の写し ${String(fin.value).slice(0, 16)}` : "写しの時刻なし",
      source: "metrics cashflow（Zaim CSV から法人・個人別。/metrics と同じ）",
      definition: "法人と個人の手残り（cashflow）の合計。今月は途中なので外し、済んだ月の最新で見る。",
      href: "/metrics",
    });
  }

  /* 8. Zaim 連携 */
  let zaim: ZaimKpi | null = null;
  {
    const m = meta.get("kpi_zaim_link");
    zaim = parseZaimKpi(m?.value);
    const pts = ((zaimHist.data || []) as { recorded_at: string; value: number }[]).map((r) => ({ day: r.recorded_at, value: Number(r.value) }));
    const k = zaim?.kpi;
    const ok = k && k.ok_ratio === 100 && k.stopped === 0;
    cards.push({
      id: "zaim_link",
      name: "Zaim 連携：正常な口座の割合",
      value: k?.ok_ratio != null ? `${k.ok_ratio}%（${k.ok}/${k.linkable}）・止まり ${k.stopped}件` : "未接続",
      detail: k
        ? `名簿外の口座 ${k.off_list}（うち止まり ${k.off_list_error}・手動のみ ${k.off_list_manual_only}・長期停止 ${k.off_list_long_dead}）。松野さんの操作が要る物 ${k.owner_actions}件` +
          (k.max_stopped_days != null ? `。最長の止まり ${k.max_stopped_days}日` : "")
        : "Mac の scripts/jarvis_zaim_link_kpi.py --push がまだ写していません",
      target: "名簿の口座 100% 正常・止まり 0",
      state: !k ? "unconnected" : ok ? "ok" : "behind",
      delta: k?.ok_ratio != null ? deltaText(k.ok_ratio, valueDaysAgo(pts, now, 7), "pt", 1) : null,
      spark: weeklyLast(pts, weeks9),
      sparkLabel: "正常の割合（週の最後の値）",
      freshness: zaim ? `判定 ${formatJstYmdHm(zaim.generated_at)}` : "—",
      stale: !zaim || (ageLabel(zaim.generated_at, now).hours ?? 99) > 36,
      source: "sync_meta.kpi_zaim_link と metrics kpi_zaim_link_ok_ratio（scripts/jarvis_zaim_link_kpi.py・毎日 12:00 の CSV 取込みの後）",
      definition:
        "正常＝監視の名簿（config/zaim_bank_sync_watch.yaml）の口座のうち、CSV の最終日か Zaim の最終更新が閾値内の物。分母は名簿から既知の連携不可を外した数。名簿外＝Zaim の連携設定ページにあるが名簿に無い口座（入れるか外すかは松野さん）。",
      href: "#zaim-detail",
    });
  }

  /* D. 大きなプロジェクト */
  const mac = (() => {
    try {
      const v = meta.get("kpi_mac_sources")?.value;
      return v ? (JSON.parse(v) as { generated_at: string; line?: Record<string, unknown>; projects?: ProjectProgress[]; projects_error?: string }) : null;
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
      detail: mac?.projects_error ? `Orca のアイテムを読めませんでした（${mac.projects_error.slice(0, 60)}）` : "Mac の scripts/jarvis_kpi_mac_push.py --push がまだ写していません",
      target: "完了の見込みが出ていて、遅れていない",
      draft: true,
      state: "unconnected",
      delta: null,
      spark: [],
      freshness: mac ? `写し ${formatJstYmdHm(mac.generated_at)}` : "—",
      source: "Orca のアイテム（config/kpi_projects.json の入口）",
      definition: "入口のアイテムと、その番号・名前に触れているアイテムを数える。",
    });
  }
  for (const p of projects) {
    const nDec = projDecisions.get(p.id);
    cards.push({
      id: `project_${p.id}`,
      name: `プロジェクト：${p.name}`,
      value: p.anchor_found ? `残り ${p.remaining}・済み ${p.done}` : "入口のアイテムが見つからない",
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
    const rate = typeof line?.textual_rate_pct === "number" ? (line.textual_rate_pct as number) : null;
    const pts = ((lineHist.data || []) as { recorded_at: string; value: number }[]).map((r) => ({ day: r.recorded_at, value: Number(r.value) }));
    cards.push({
      id: "line_text_rate",
      name: "LINE の本文取得率",
      value: rate == null ? "未接続" : `${rate}%`,
      detail:
        rate == null
          ? String(line?.error || "Mac の scripts/jarvis_kpi_mac_push.py --push がまだ写していません")
          : `見た ${line?.decode_seen ?? "—"}件のうち本文が取れた ${line?.decode_textual ?? "—"}件`,
      target: "上げる（数の目標は未定）",
      draft: true,
      state: rate == null ? "unconnected" : "draft",
      delta: rate != null ? deltaText(rate, valueDaysAgo(pts, now, 7), "pt", 1) : null,
      spark: weeklyLast(pts, weeks9),
      sparkLabel: "本文取得率（週の最後の値）",
      freshness: line?.generated_at ? `点検 ${String(line.generated_at).slice(0, 16).replace("T", " ")}` : "—",
      source: "CHRLINE 点検（line_unofficial_poc/.line_auth/.chrline_line_health_last.json の textual_rate_pct）",
      definition: "CHRLINE で解読を試みたメッセージのうち、本文（文字）が取れた割合。",
    });
  }

  /* F. 読み替え辞書の確認待ち */
  {
    const n = voice.error ? null : voice.count ?? null;
    cards.push({
      id: "voice_pending",
      name: "読み替え辞書の確認待ち",
      value: n == null ? "読めない" : `${n}件`,
      detail: n == null ? `voice_corrections を読めませんでした（確認待ちが無いとは限りません）` : "ホームの確認カードで そう／違う／あとで を押すと減る",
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

  const { active, graduated } = splitGraduated(sortCards(cards));
  const counts = { behind: 0, ok: 0, other: 0 };
  for (const c of active) {
    if (c.state === "behind") counts.behind += 1;
    else if (c.state === "ok") counts.ok += 1;
    else counts.other += 1;
  }
  const drafts = active.filter((c) => c.draft || c.state === "unconnected" || c.state === "preparing");

  return (
    <Shell active="/kpi">
      <h1>KPI</h1>
      <p className="sub">
        仕組みがうまく回っているか、改善しているかを数字で見る入口。目標に届いていない物を上に並べています。取れない数字は「未接続」と出します（0 とは出しません）。
      </p>
      <div className="stats">
        <div className="stat">
          目標未達 <strong>{counts.behind}</strong>
        </div>
        <div className="stat">
          達成 <strong>{counts.ok}</strong>
        </div>
        <div className="stat">
          目標未定・未接続 <strong>{counts.other}</strong>
        </div>
      </div>

      <div className="kpi-grid">
        {active.map((c) => (
          <Card key={c.id} c={c} />
        ))}
      </div>

      <h2 id="zaim-detail">Zaim 連携の詳細</h2>
      {!zaim ? (
        <p className="meta">まだ値がありません。Mac で scripts/jarvis_zaim_link_kpi.py --push を実行すると出ます。</p>
      ) : (
        <>
          <p className="meta">
            判定 {formatJstYmdHm(zaim.generated_at)}・連携設定ページの写し {zaim.snapshot_at ? formatJstYmdHm(zaim.snapshot_at) : "なし"}（週2回）。再連携はここからは行いません。
          </p>
          <section className="card kpi-list">
            <p className="billing-summary-kicker">名簿の口座で止まっている物（{zaim.stopped.length}件）</p>
            {zaim.stopped.length === 0 ? (
              <p className="meta">ありません。既知の連携不可 {zaim.unlinkable.length}件は分母から外しています。</p>
            ) : (
              <ul>
                {zaim.stopped.map((s) => (
                  <li key={s.label}>
                    <strong>{s.label}</strong>（{s.days ?? "—"}日・{s.cause}）— {s.fix}
                    {s.owner ? <span className="kpi-draft">松野さんの操作</span> : null}
                  </li>
                ))}
              </ul>
            )}
          </section>
          <section className="card kpi-list">
            <p className="billing-summary-kicker">松野さんの操作が要る物（{zaim.owner_actions.length}件）</p>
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
            <p className="billing-summary-kicker">名簿の外にある口座（{zaim.off_list.length}件）— 名簿に入れるか、Zaim から外すか</p>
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
                {zaim.off_list.map((x) => (
                  <tr key={x.name}>
                    <td>{x.name}</td>
                    <td>
                      {{ error: "止まり", manual_only: "手動のみ", long_dead: "長期停止", alive: "動いている" }[x.class]}
                      {x.cause ? `（${x.cause}）` : ""}
                    </td>
                    <td>{x.age_days != null ? `${Math.round(x.age_days)}日前` : "—"}</td>
                    <td className="meta">{x.fix || "—"}</td>
                  </tr>
                ))}
              </tbody>
            </table>
            {zaim.not_on_screen.length ? (
              <p className="meta">
                名簿にあるが画面で個別に見つからない口座: {zaim.not_on_screen.map((x) => x.label).join("・")}
                （画面の「ほか N 件」の束の中にある可能性。CSV の最終日で判定しています）
              </p>
            ) : null}
          </section>
        </>
      )}

      <h2>決めてほしいこと（定義案・未接続）</h2>
      <p className="meta">目標や定義はまだ案です。決めるのは松野さん。決まったら目標と線をこの画面に入れます。</p>
      <ul className="kpi-decide">
        {drafts.map((c) => (
          <li key={c.id}>
            <a href={`#kpi-${c.id}`}>{c.name}</a>：{STATE_LABEL[c.state].text}。目標「{c.target}」
          </li>
        ))}
      </ul>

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
    </Shell>
  );
}
