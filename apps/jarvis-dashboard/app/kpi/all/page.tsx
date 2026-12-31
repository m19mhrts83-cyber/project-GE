import Shell from "@/components/Shell";
import KpiSpark from "@/components/kpi/KpiSpark";
import FlowChart from "@/components/kpi/FlowChart";
import { FoldButton, HashOpener } from "./KpiFold";
import {
  formatJstYmdHm,
} from "@/lib/formatJst";
import {
  ENTRY_LABEL as OWNER_ENTRY_LABEL,
  ENTRY_ORDER,
  DELEGATE_MIN_N,
  DELEGATE_MIN_RATE,
  WAIT_LIMIT_DAYS,
  delegationCandidates,
  recRate,
  sumAsks,
  sumDecisions,
} from "@/lib/kpiDecisionVolume";
import {
  WHO_LABEL,
  netLine,
  sumWho,
  type Who,
} from "@/lib/kpiTodoist";
import {
  SIGNAL_LABEL,
  STATE_LABEL,
  achievement,
  deltaInfo,
  deltaLine,
  sortBySignal,
  cardStreak,
  type KpiSignal,
  PORTABILITY_KIND_LABEL,
  splitGraduated,
  splitLowered,
  type KpiCard,
  zaimRemainingRows,
  zaimSnapshotOld,
  zaimSuccessRows,
  zaimTiles,
  flowJudgeWeek,
  flowMet,
  flowOut,
} from "@/lib/kpi";
import { loadKpi, yen, type FlowView, type TodoistView, type VolView } from "@/lib/kpiLoad";

export const dynamic = "force-dynamic";
function fmtNum(n: number, unit = "", digits = 0) {
  if (unit === "円") return yen(n);
  return `${n.toLocaleString("ja-JP", { minimumFractionDigits: digits, maximumFractionDigits: digits })}${unit}`;
}

/** 長い前回比を折り返す時に、数字と単位・矢印の間で切らない（Safari でも効くよう要素で包む） */
function keepNumbers(text: string) {
  return text.split(/([+−±]?\d[\d,.]*(?:時間|日|件|回|分|円|%|pt)?(?: [↑↓→])?）?)/).map((s, i) =>
    i % 2 ? (
      <span key={i} className="kpi-keep">
        {s}
      </span>
    ) : (
      s
    ),
  );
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

function signalReason(c: KpiCard, sig: KpiSignal): string | null {
  if (sig === "none") return c.state === "unconnected" ? "未接続" : c.state === "preparing" ? "準備中" : c.state === "before" ? "段階前" : "目標未定";
  if (c.needsOwner) return "判断・操作待ち";
  const streak = cardStreak(c);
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
    <article className={`kpi-card sig-${c.signal}`} id={`kpi-${c.id}`} data-kpi-fold>
      {/* スマホはこの中だけを見せて、押すと残りを開く */}
      <div className="kpi-top">
      <header className="kpi-card-head">
        <span className={`kpi-sig sig-${c.signal}`}>
          {sig.mark}{" "}
          <span className="kpi-sig-word">
            {c.signal === "none" ? reason : sig.text}
            {c.signal !== "none" && reason ? <small>（{reason}）</small> : null}
          </span>
        </span>
        <h3>{c.name}</h3>
      </header>
      <div className={`kpi-hero${noData ? " is-empty" : ""}`}>
        <span className="kpi-big">{c.value}</span>
        {d ? <span className={`kpi-delta j${d.judge ?? "n"}`}>{keepNumbers(d.text)}</span> : !noData && c.deltaNote ? <span className="kpi-delta jn">{keepNumbers(`（${c.deltaNote}）`)}</span> : null}
      </div>
      <FoldButton label={`${c.name}の詳しい内容`} />
      </div>
      {c.valueLabel ? <p className="kpi-value-label">{c.valueLabel}</p> : null}
      {c.subValue ? <p className="kpi-value-label">{c.subValue}</p> : null}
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
          {keepNumbers(`${partialSum ? "前週（7日分）" : "前週末"} ${prev}（${d.text} ${d.arrow}）`)}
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

/** たたんだ「仕事の流れ」に出す要点。印は開いた中の見出しと同じ判定（済んだ週のアウト ≧ イン） */
function flowLine(f: FlowView) {
  const met = flowMet(flowJudgeWeek(f.series));
  const open = f.series[f.series.length - 1]?.open_end;
  return `${met == null ? "⚪" : met ? "🟢" : "🟡"} ${f.label} 残${open ?? "—"}`;
}

function TodoistCountsSection({ v }: { v: TodoistView }) {
  const label = (d: string) => d.slice(5).replace("-", "/");
  const t = v.series[v.series.length - 1];
  const rows = v.days.map((d, i) => ({ d, x: v.series[i] })).slice(-14).reverse();
  const byWho = (s: NonNullable<TodoistView["s30"]>) => (Object.keys(WHO_LABEL) as (keyof Who)[]).map((k) => `${WHO_LABEL[k]} ${s.byWho[k]}`).join("・");
  const projects = t?.by_project ? Object.entries(t.by_project).sort((a, b) => b[1] - a[1]) : [];
  return (
    <section className="kpi-flow kpi-sec" id="todoist-counts" aria-labelledby="kpi-td-h" data-kpi-fold>
      <div className="kpi-sec-top">
        <h2 id="kpi-td-h">Todoist の件数（残り・新規・処置）</h2>
        <p className="kpi-sec-line">{t ? `残り ${t.remaining ?? "—"}件・今日の新規 ${t.added}・完了 ${sumWho(t.completed)}` : "記録なし"}</p>
        <FoldButton label="Todoist の件数の中身" />
      </div>
      <p className="meta">
        タスクの進み具合を見る数。新規＋戻し−処置が＋なら残りが増えている（戻し＝完了から開き直した数）。線は<strong>仮</strong>（土曜の KPI 見直しで決める）。今日は朝の集計の時点まで、過去の残りはその日の終わりの値で activity からのさかのぼり（近似）。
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
                  <th>戻し</th>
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
                    <td>{x ? (x.uncompleted ?? 0) : "—"}</td>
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

function VolTile({ label, cur, prev, unit = "件", warn }: { label: string; cur: number | null | undefined; prev?: number | null; unit?: string; warn?: boolean }) {
  return (
    <div className={`kpi-flow-tile${warn ? " is-warn" : ""}`}>
      <span className="kpi-flow-tile-label">{label}</span>
      <strong className="kpi-flow-tile-num">{cur == null ? "—" : `${cur}${unit === "件" ? "" : unit}`}</strong>
      {prev !== undefined ? <span className="kpi-delta jn">{keepNumbers(`前の7日 ${prev == null ? "—" : `${prev}${unit === "件" ? "件" : unit}`}`)}</span> : null}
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
    <section className="kpi-flow kpi-sec" id="decision-volume" aria-labelledby="kpi-vol-h" data-kpi-fold>
      <div className="kpi-sec-top">
        <h2 id="kpi-vol-h">判断の量（松野さん／AI・日ごと）</h2>
        <p className="kpi-sec-line">直近7日 松野さん {v.cur.owner}件・AI {v.cur.ai}件{pend ? `・今の待ち ${pend.n}件` : ""}</p>
        <FoldButton label="判断の量の中身" />
      </div>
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
  const { now, weeks9, cards, flows, vol, decError, tdv, zaim, port } = await loadKpi();
  const success = zaimSuccessRows(zaim);
  const remaining = zaimRemainingRows(zaim);
  const excluded = (zaim?.accounts ?? []).filter((a) => a.status === "excluded");
  const { active: activeAll, graduated } = splitGraduated(cards);
  const { upper: active, lowered } = splitLowered(activeAll);
  const shown = sortBySignal(active);
  const counts: Record<KpiSignal, number> = { red: 0, yellow: 0, green: 0, none: 0 };
  for (const c of shown) counts[c.signal] += 1;
  const visible = filter ? shown.filter((c) => c.signal === filter) : shown;
  const drafts = active.filter((c) => c.draft || c.state === "unconnected" || c.state === "preparing");

  return (
    <Shell active="/kpi">
      <span id="value" />
      <div className="kpi-page kpi-all">
      <HashOpener />
      <p className="kpi-back">
        <a href="/kpi">← ボードへ戻る</a>
      </p>
      <h1>KPI：全部の数字</h1>
      <p className="sub">
        仕組みが回っているかを数字で見る入口。🔴→🟡→🟢 の順。括弧は前回比で、緑＝良くなった・赤＝悪くなった。取れない数字は 0 と出さず「未接続」、まだ始まっていない段の数字は「段階前」。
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
              href={on ? "/kpi/all" : `/kpi/all?sig=${sig}`}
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
      <nav className="kpi-jump" aria-label="このページの中へ飛ぶ">
        <a href="#cards">カード</a>
        <a href="#work-flow">仕事の流れ</a>
        <a href="#decision-volume">判断の量</a>
        <a href="#todoist-counts">Todoist の件数</a>
        <a href="#details-top">詳細</a>
      </nav>
      {filter ? (
        <p className="kpi-filter-note">
          {SIGNAL_LABEL[filter].mark} {SIGNAL_LABEL[filter].text}の {visible.length}件だけを表示中。<a href="/kpi/all">全部を見る（{shown.length}件）</a>
        </p>
      ) : null}

      <div className="kpi-grid" id="cards">
        {visible.map((c) => (
          <Card key={c.id} c={c} />
        ))}
      </div>

      <section className="kpi-flow kpi-sec" id="work-flow" aria-labelledby="kpi-flow-h" data-kpi-fold>
        <div className="kpi-sec-top">
          <h2 id="kpi-flow-h">仕事の流れ（イン・アウト・残数）</h2>
          <p className="kpi-sec-line">{flows.map(flowLine).join("／")}</p>
          <FoldButton label="仕事の流れの中身" />
        </div>
        <p className="meta">
          数の多さではなく、回っているか（閉じる数が増える数に追いついているか）を見る。目標は仮置きで「アウト ≧ イン」。判定は済んだ週で、今週は途中の値。
        </p>
        <div className="kpi-flow-grid">
          {flows.map((f) => (
            <FlowPanel key={f.entity} f={f} weeks9={weeks9} />
          ))}
        </div>
      </section>
      <DecisionVolumeSection v={vol} decError={decError} />
      <TodoistCountsSection v={tdv} />
      <span id="details-top" />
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
            判定 {formatJstYmdHm(zaim.generated_at)}・連携設定ページの写し {zaim.snapshot_at ? formatJstYmdHm(zaim.snapshot_at) : "なし"}（毎日 12:00・火金は朝にも）{zaimSnapshotOld(zaim.snapshot_at, now) ? "・写しが古いので、止まりの判定は今と違うことがある" : ""}・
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
          <section className="zaim-tiles" aria-label="Zaim 連携の6つの数">
            {zaimTiles(zaim).map((t) => (
              <div key={t.id} className={`card zaim-tile${t.muted ? " is-muted" : ""}`}>
                <p className="billing-summary-kicker">{t.label}</p>
                <p className="zaim-tile-value">{t.value}</p>
                <p className="meta">{t.note}</p>
              </div>
            ))}
          </section>
          {zaim.kpi.history_status === "unreadable" ? (
            <p className="empty metrics-callout">
              過去の記録（Supabase の zaim_link_daily）をいま読めないので、「人の手なし」「止まり→直り」は測れません（0 や 100 とは出しません）。
            </p>
          ) : null}
          <section className="card kpi-list">
            <p className="billing-summary-kicker">成功（{success.length}口座）</p>
            <table className="prop-event-table">
              <thead>
                <tr>
                  <th>口座</th>
                  <th>方式</th>
                  <th>最終更新</th>
                  <th>何をして成功か</th>
                  <th>同意の期限</th>
                </tr>
              </thead>
              <tbody>
                {success.length === 0 ? (
                  <tr>
                    <td colSpan={5} className="meta">いま成功している口座はありません。</td>
                  </tr>
                ) : (
                  success.map((x, i) => (
                    <tr key={`${x.name}-${i}`}>
                      <td>
                        {x.name}
                        {x.offList ? <span className="kpi-draft">名簿外</span> : null}
                        {x.note ? <span className="meta">（{x.note}）</span> : null}
                      </td>
                      <td>{x.method}</td>
                      <td>{x.lastUpdated}</td>
                      <td>{x.how}</td>
                      <td className="meta">{x.consent}</td>
                    </tr>
                  ))
                )}
              </tbody>
            </table>
          </section>
          <section className="card kpi-list">
            <p className="billing-summary-kicker">残り（{remaining.length}口座・止まりの長い順）</p>
            <table className="prop-event-table">
              <thead>
                <tr>
                  <th>口座</th>
                  <th>止まって</th>
                  <th>理由</th>
                  <th>次の一手</th>
                  <th>誰の番</th>
                </tr>
              </thead>
              <tbody>
                {remaining.length === 0 ? (
                  <tr>
                    <td colSpan={5} className="meta">残りはありません。</td>
                  </tr>
                ) : (
                  remaining.map((x, i) => (
                    <tr key={`${x.name}-${i}`}>
                      <td>
                        {x.name}
                        {x.offList ? <span className="kpi-draft">名簿外</span> : null}
                      </td>
                      <td>{x.days}</td>
                      <td>
                        {x.reason}
                        {x.since ? <span className="meta">（{x.since} から）</span> : null}
                      </td>
                      <td className="meta">{x.next}</td>
                      <td>{x.turn}</td>
                    </tr>
                  ))
                )}
              </tbody>
            </table>
            <p className="meta">
              「何をして成功か」は直近30日の行動から選びます（人が直した → ボットの操作 → Zaim の自動更新）。推定には「推定」と付けます。
              同意の期限は、同意の台帳が入るまで「不明」です。
            </p>
          </section>
          {excluded.length ? (
            <details className="card kpi-list">
              <summary>分母から外している口座（{excluded.length}件）</summary>
              <ul>
                {excluded.map((x, i) => (
                  <li key={`${x.name}-${i}`}>
                    {x.name}
                    <span className="meta">（{x.excluded_why || "分母外"}）</span>
                  </li>
                ))}
              </ul>
            </details>
          ) : null}
          <p className="meta">
            既知の連携不可 {zaim.unlinkable.length}件と、Zaim で非表示の口座（{zaim.kpi.hidden_status === "ok" ? `${zaim.kpi.hidden ?? 0}件` : "読めない"}）は分母から外します。名簿外の口座を名簿に入れる・手動で続ける・解除するは松野さんが決め、
            Mac の .jarvis_state/zaim_link_decisions.private.json に置きます。銀行側の停止は、同じファイルに期限つきで <code>{'{"kind": "external", "until": "YYYY-MM-DD"}'}</code> と書きます（期限を過ぎると自動で外れます）。
          </p>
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
              <a href={`/kpi/all#kpi-${c.id}`}>{c.name}</a>：{STATE_LABEL[c.state].text}。目標「{c.target}」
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
