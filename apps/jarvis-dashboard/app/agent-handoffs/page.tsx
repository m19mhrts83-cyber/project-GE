import Shell from "@/components/Shell";
import { createServiceClient } from "@/lib/supabase/admin";
import { formatJstMmDdHm, formatJstYmdHm } from "@/lib/formatJst";
import { parseAiUsage, type AiUsageRow } from "@/lib/aiUsage";
import {
  dutyToday,
  parseHandoffWeekly,
  presenceNow,
  RESULT_LABEL,
  s1ArrivalsByDay,
  s1SwitchCandidate,
  staleReasons,
  weeklyCounts,
  type AgentName,
  type HandoffRow,
  type UsageNow,
} from "@/lib/agentHandoffs";
import {
  countCell,
  ownerCell,
  RESEARCH117_COLS,
  RESULT117_LABEL,
  summarize117,
  triggerLabel,
  type Research117Row,
} from "@/lib/research117";

export const dynamic = "force-dynamic";

const DAY = 86_400_000;
const COLS = "id,happened_at,kind,task,from_agent,to_agent,model,reason,result,until_at,is_test";

const ENTITY_LABEL: Record<string, string> = {
  claude_code: "Claude（大佐）",
  codex: "Codex＝ChatGPT（ジュゲムと共用）",
  cursor: "Cursor",
  gencode: "GenCode",
  chatgpt_mode: "ChatGPT モード",
  grok_bot: "Grok Bot（ホーク）",
};

type MetricRow = { metric: string; entity: string; value: number; recorded_at: string; payload: Record<string, unknown> | null };

const SOURCE_LABEL: Record<string, string> = {
  grok_app_cache: "Grok アプリの記録",
  cursor_usage_watch: "Cursor 画面（自動取得）",
  auto: "自動取得",
  manual: "手入力",
  local_log: "ローカルのログ",
};

const pstr = (m: MetricRow | undefined, k: string) => {
  const v = m?.payload?.[k];
  return typeof v === "string" && v ? v : null;
};

/** ホークの metrics 行 → 残量。測った時刻は payload.observed_at（recorded_at は写した日なので使わない） */
function grokUsage(m: MetricRow | undefined): UsageNow | undefined {
  if (!m) return undefined;
  return {
    pct: m.value,
    observed_at: pstr(m, "observed_at"),
    resets_at: pstr(m, "resets_at"),
    expires_at: pstr(m, "expires_at"),
    label: "Grok 週枠",
  };
}

/** 2つの行のうち、測った時刻が新しい方（時刻の無い行は後回し） */
function newerObserved(a: MetricRow | undefined, b: MetricRow | undefined): MetricRow | undefined {
  const t = (m: MetricRow | undefined) => {
    const v = pstr(m, "observed_at");
    return v ? Date.parse(v) : -Infinity;
  };
  if (!a) return b;
  if (!b) return a;
  return t(b) > t(a) ? b : a;
}

function staleNote(reasons: string[]): string {
  return reasons.length ? `古い値（${reasons.join("・")}）` : "";
}

function fromAiRow(r: AiUsageRow | undefined, label: string): UsageNow | undefined {
  if (!r) return undefined;
  return { pct: r.used_percent, observed_at: r.observed_at, resets_at: r.resets_at, label };
}

async function load() {
  const sb = createServiceClient();
  if (!sb) return null;
  const since = new Date(Date.now() - 8 * 7 * DAY).toISOString();
  const [rows, meta, metrics, s1, r117] = await Promise.all([
    sb.from("agent_handoffs").select(COLS).gte("happened_at", since).order("happened_at", { ascending: false }).limit(1000),
    sb.from("sync_meta").select("key,value").in("key", ["ai_usage_now", "agent_handoff_weekly"]),
    sb
      .from("metrics")
      .select("metric,entity,value,recorded_at,payload")
      .in("metric", ["ai_usage_weekly_pct", "ai_usage_now_pct"])
      .gte("recorded_at", new Date(Date.now() - 21 * DAY).toISOString().slice(0, 10))
      .order("recorded_at", { ascending: false })
      .limit(200),
    // S1（[Grok調査]）の取込が届いた時刻に近い値。KURASHIFT の deals の created_at
    sb
      .from("kurashift_re_deals")
      .select("created_at")
      .like("title", "%[Grok調査]%")
      .gte("created_at", new Date(Date.now() - 28 * DAY).toISOString())
      .order("created_at", { ascending: false })
      .limit(2000),
    // 117 物件調査代行係の台帳（回ごとに1行・件数と成否だけ）
    sb
      .from("property_research_117_runs")
      .select(RESEARCH117_COLS)
      .gte("run_date", new Date(Date.now() - 14 * DAY).toISOString().slice(0, 10))
      .order("run_date", { ascending: false })
      .order("finished_at", { ascending: false })
      .limit(60),
  ]);
  const metaMap = new Map((meta.data || []).map((m) => [m.key as string, m.value as string]));
  return {
    rows: (rows.data || []) as HandoffRow[],
    rowsError: rows.error?.message || null,
    aiNow: parseAiUsage(metaMap.get("ai_usage_now")),
    weekly: parseHandoffWeekly(metaMap.get("agent_handoff_weekly")),
    metrics: (metrics.data || []) as MetricRow[],
    s1At: s1.error ? null : ((s1.data || []) as { created_at: string }[]).map((r) => r.created_at),
    r117: r117.error ? null : ((r117.data || []) as Research117Row[]),
    r117Error: r117.error?.message || null,
  };
}

export default async function AgentHandoffsPage() {
  const d = await load();
  const now = Date.now();

  if (!d) {
    return (
      <Shell active="/agent-handoffs">
        <h1>交代の今と履歴</h1>
        <p className="meta">サーバーの Supabase 設定が無いため読めません。</p>
      </Shell>
    );
  }

  // 最新の値（metric, entity ごとに一番新しい日）
  const latest = new Map<string, MetricRow>();
  for (const m of d.metrics) {
    const k = `${m.metric}:${m.entity}`;
    if (!latest.has(k)) latest.set(k, m);
  }
  const grok = latest.get("ai_usage_now_pct:grok_bot");
  // ホークの残量は「いま」（約2時間ごと）と 611 週次の行のうち、測った時刻が新しい方
  const grokPick = newerObserved(grok, latest.get("ai_usage_weekly_pct:grok_bot"));
  const findAi = (agent: string) => d.aiNow?.rows.find((r) => r.agent === agent && r.window === "weekly");
  const usage: Partial<Record<AgentName, UsageNow>> = {
    大佐: fromAiRow(findAi("claude"), "Claude 週枠"),
    ジュゲム: fromAiRow(findAi("codex"), "ChatGPT（Codex）週枠"),
    ホーク: grokUsage(grokPick),
  };

  const pres = presenceNow(d.rows, usage, now);
  const duty = dutyToday(pres, usage, now);
  const counts = weeklyCounts(d.rows, now);
  const maxCount = Math.max(1, ...counts.map((c) => c.count));
  const recent = d.rows.filter((r) => !r.is_test).slice(0, 20);
  const tests = d.rows.filter((r) => r.is_test).length;
  const s1Days = d.s1At ? s1ArrivalsByDay(d.s1At, now, 28) : null;
  const s1Cand = s1Days ? s1SwitchCandidate(s1Days) : null;
  const weeklyPct = [...latest.values()].filter((m) => m.metric === "ai_usage_weekly_pct");

  return (
    <Shell active="/agent-handoffs">
      <h1>交代の今と履歴</h1>
      <p className="sub">
        4者（大佐・番頭・ホーク・ジュゲム）の当番と、代わった記録。記録口は <code>scripts/agent_handoff_log.py</code>
        （番頭・ボットは REST で同じ形）。決まりは 49_ の R13。
      </p>

      {d.rowsError ? <p className="meta">交代の記録が読めませんでした（{d.rowsError}）。下の当番は残量だけで出しています。</p> : null}

      <h2>今日の当番</h2>
      <section className="billing-cursor-usage card">
        <p className="cursor-usage-plan">{duty.headline}</p>
        <table className="prop-event-table">
          <tbody>
            {duty.lines.map((l) => (
              <tr key={l.task}>
                <td>{l.task}</td>
                <td>
                  <strong>{l.who}</strong>
                </td>
                <td className="meta">{l.note || ""}</td>
              </tr>
            ))}
          </tbody>
        </table>
        {duty.notes.map((n) => (
          <p key={n} className="meta">
            {n}
          </p>
        ))}
      </section>

      <h2>各者の在・不在</h2>
      <section className="billing-cursor-usage card">
        <table className="prop-event-table">
          <thead>
            <tr>
              <th>者</th>
              <th>今</th>
              <th>理由</th>
              <th>残量</th>
            </tr>
          </thead>
          <tbody>
            {pres.map((p) => {
              const u = usage[p.agent];
              return (
                <tr key={p.agent}>
                  <td>{p.agent}</td>
                  <td>{p.absent ? "不在" : "在"}</td>
                  <td className="meta">
                    {p.why}
                    {p.until_at ? `（戻り ${formatJstMmDdHm(p.until_at)}）` : ""}
                  </td>
                  <td className="meta">
                    {u?.pct == null
                      ? "記録なし"
                      : `使用 ${Math.round(u.pct)}%（測った ${u.observed_at ? formatJstMmDdHm(u.observed_at) : "時刻不明"}）`}
                    {u?.pct != null && staleReasons(u, now).length ? (
                      <>
                        <br />
                        <strong>{staleNote(staleReasons(u, now))}</strong>
                      </>
                    ) : null}
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
        <p className="meta">
          不在は「不在の記録（24時間か戻り見込みまで）」か「残量100%」で決めます。残量が読めない・古い時は不在にしません。番頭の残量はまだ記録口がありません。
          ホークの残量は Grok アプリが画面を更新した時にしか記録されません。7日より前・アプリの期限切れ・週のリセット後の値は「古い値」と出し、当番の判断に使いません。
        </p>
      </section>

      <h2>S1 取込の到着（117 の代行判断用）</h2>
      <section className="billing-cursor-usage card">
        {!s1Days ? (
          <p className="meta">KURASHIFT の deals が読めませんでした。届いた時刻は不明です。</p>
        ) : (
          <>
            <p className="cursor-usage-plan">
              {s1Cand
                ? `切り替え時刻の候補 ${s1Cand.candidate}（過去4週で一番遅い初件 ${s1Cand.latestFirst}・${s1Cand.latestDate} ＋30分）`
                : "過去4週に届いた日が無いため、切り替え時刻の候補は出せません"}
            </p>
            <table className="prop-event-table">
              <thead>
                <tr>
                  <th>日</th>
                  <th>曜</th>
                  <th>初件</th>
                  <th>最終件</th>
                  <th>件数</th>
                </tr>
              </thead>
              <tbody>
                {s1Days.slice(0, 14).map((x) => (
                  <tr key={x.date}>
                    <td>{x.date.slice(5)}</td>
                    <td>{x.weekday}</td>
                    <td>{x.first ?? "不明"}</td>
                    <td>{x.last ?? "不明"}</td>
                    <td>{x.count ? `${x.count}件` : "取込なし"}</td>
                  </tr>
                ))}
              </tbody>
            </table>
            <p className="meta">
              元は KURASHIFT の deals の [Grok調査] 行の作成時刻（取込の時刻に近い値。重複の統合で実際の到着とずれることがあります）。行の無い日は届いた時刻を「不明」とし、推測で埋めません。表は直近2週、候補は4週から。
            </p>
          </>
        )}
      </section>

      <h2 id="research-117">117 物件調査の台帳（直近2週）</h2>
      <section className="billing-cursor-usage card">
        {!d.r117 ? (
          <p className="meta">
            台帳が読めませんでした（{d.r117Error || "不明"}）。表がまだ無い時は migration
            20261206_property_research_117_runs.sql が未適用です。
          </p>
        ) : d.r117.length === 0 ? (
          <p className="meta">まだ記録がありません。117 を --mode apply で動かすと、回ごとに1行ここへ出ます。</p>
        ) : (
          <>
            {(() => {
              const s = summarize117(d.r117);
              return (
                <p className="cursor-usage-plan">
                  {s.runs}回（成功{s.success}・部分成功{s.partial}・失敗{s.failed}）・代理{s.proxy}回・取込{s.imported}件・B{s.b_lane}件
                </p>
              );
            })()}
            <table className="prop-event-table">
              <thead>
                <tr>
                  <th>日</th>
                  <th>担当</th>
                  <th>件数</th>
                  <th>状態</th>
                  <th>run_id</th>
                </tr>
              </thead>
              <tbody>
                {d.r117.slice(0, 20).map((r) => (
                  <tr key={r.run_id}>
                    <td>
                      {r.run_date.slice(5)}
                      {r.trigger ? <span className="meta">（{triggerLabel(r.trigger)}）</span> : null}
                    </td>
                    <td>{ownerCell(r)}</td>
                    <td className="meta">{countCell(r)}</td>
                    <td>
                      <strong>{RESULT117_LABEL[r.result] || r.result}</strong>
                      {r.final_status ? <span className="meta">（{r.final_status}）</span> : null}
                      {r.is_test ? <span className="meta">・試し</span> : null}
                      {r.reason && r.result !== "success" ? (
                        <>
                          <br />
                          <span className="meta">{r.reason}</span>
                        </>
                      ) : null}
                    </td>
                    <td className="meta">
                      <code>{r.run_id}</code>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </>
        )}
        <p className="meta">
          元は Supabase の property_research_117_runs（117 が回ごとに1行書く・件数と成否だけ）。物件の中身は KURASHIFT
          の物件の記録（[117調査] の行・調査元 orca）。上の集計は試しの行を除きます。
        </p>
      </section>

      <h2>直近の交代</h2>
      <section className="billing-cursor-usage card">
        {recent.length === 0 ? (
          <p className="meta">まだ記録がありません。{tests ? `（試しの行 ${tests} 件は除いています）` : ""}</p>
        ) : (
          <table className="prop-event-table">
            <thead>
              <tr>
                <th>時刻</th>
                <th>仕事</th>
                <th>誰→誰</th>
                <th>モデル</th>
                <th>理由</th>
                <th>結果</th>
              </tr>
            </thead>
            <tbody>
              {recent.map((r) => (
                <tr key={r.id}>
                  <td>{formatJstMmDdHm(r.happened_at)}</td>
                  <td>{r.kind === "presence" ? "（在・不在）" : r.task}</td>
                  <td>{r.kind === "presence" ? r.from_agent : `${r.from_agent}→${r.to_agent ?? "?"}`}</td>
                  <td className="meta">{r.model || ""}</td>
                  <td className="meta">{r.reason || ""}</td>
                  <td>{RESULT_LABEL[r.result || ""] || r.result || ""}</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
        {tests && recent.length ? <p className="meta">試しの行 {tests} 件は表と回数から除いています。</p> : null}
      </section>

      <h2>週ごとの交代の回数</h2>
      <section className="billing-cursor-usage card">
        {counts.map((c) => (
          <div key={c.week} className="cursor-usage-bar-row">
            <div className="cursor-usage-bar-label">
              <span>{c.week}</span>
              <span className="meta">{c.count}件</span>
            </div>
            <div className="cursor-usage-bar-track" aria-hidden>
              <div className="cursor-usage-bar-fill tone-ok" style={{ width: `${(c.count / maxCount) * 100}%` }} />
            </div>
          </div>
        ))}
      </section>

      <h2>土曜の振り返り</h2>
      <section className="billing-cursor-usage card">
        {!d.weekly ? (
          <p className="meta">まだ集計がありません。土曜 9:00 の週次（314 runner）で作ります。</p>
        ) : (
          <>
            <p className="billing-summary-kicker">
              {d.weekly.week}・{d.weekly.this_week.count}件（集計 {formatJstYmdHm(d.weekly.generated_at)}）
            </p>
            {d.weekly.this_week.reasons.length ? (
              <p className="meta">
                理由の多い順：{d.weekly.this_week.reasons.slice(0, 5).map((r) => `${r.reason} ${r.count}件`).join("・")}
              </p>
            ) : null}
            <ul>
              {d.weekly.suggestions.map((s) => (
                <li key={s}>{s}</li>
              ))}
            </ul>
            <p className="meta">ルールだけの集計（AI なし）。候補は案で、決めるのは大佐と松野さん。</p>
          </>
        )}
      </section>

      <h2>使用量（metrics の最新値）</h2>
      <section className="billing-cursor-usage card">
        {weeklyPct.length === 0 && !grok ? (
          <p className="meta">metrics にまだ値がありません。</p>
        ) : (
          <table className="prop-event-table">
            <thead>
              <tr>
                <th>道具</th>
                <th>使用</th>
                <th>測った時刻</th>
                <th>写した日</th>
                <th>出どころ</th>
              </tr>
            </thead>
            <tbody>
              {(grok ? [grok] : []).concat(weeklyPct).map((m) => {
                const isGrok = m.entity === "grok_bot";
                const obs = pstr(m, "observed_at");
                // ホークの行だけ測った時刻を持つ。古い値は値の横に理由つきで出す（推測で埋めない）
                const note = isGrok ? staleNote(staleReasons(grokUsage(m), now)) : "";
                const src = String(m.payload?.source ?? "");
                return (
                  <tr key={`${m.metric}:${m.entity}`}>
                    <td>
                      {ENTITY_LABEL[m.entity] || m.entity}・{m.metric === "ai_usage_now_pct" ? "いま" : "週の集計"}
                    </td>
                    <td>
                      {Math.round(m.value)}%
                      {note ? (
                        <>
                          <br />
                          <strong>{note}</strong>
                        </>
                      ) : null}
                    </td>
                    <td>{obs ? formatJstMmDdHm(obs) : isGrok ? "記録なし（古い形の行）" : "—"}</td>
                    <td className="meta">{m.recorded_at}</td>
                    <td className="meta">{SOURCE_LABEL[src] || src}</td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        )}
        <p className="meta">
          Claude・Codex のいまの値は <a href="/ai-usage">AI 使用量</a>（約2時間ごと）。週の集計は土曜の 611。
          「写した日」は metrics に書いた日で、測った日ではありません。ホークは Grok アプリの記録が主で、Cursor 画面の値は測った時刻が新しい時だけ使います。
        </p>
      </section>
    </Shell>
  );
}
