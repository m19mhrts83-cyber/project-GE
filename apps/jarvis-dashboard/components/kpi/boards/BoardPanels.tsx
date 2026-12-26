/**
 * KPI ボードの中身（アイテム592）: 判断の枚・止まっている物の枚。読むだけ。
 * 量の棒は青。状態（線の外・止まり）だけ赤・黄・緑・灰。元が読めない時は「元なし」。
 */
import { fuelGauges, fuelResetText, type FuelState } from "@/lib/aiUsage";
import type { ReactNode } from "react";
import { flowOut, type KpiCard, type ZaimKpi } from "@/lib/kpi";
import { DELEGATE_TOP, NO_SOURCE, redRows, waitBuckets } from "@/lib/kpiBoards";
import { DELEGATE_MIN_N, DELEGATE_MIN_RATE, ENTRY_LABEL, ENTRY_ORDER, WAIT_LIMIT_DAYS, delegationCandidates, sumAsks } from "@/lib/kpiDecisionVolume";
import type { FlowView, KpiExtra, TodoistView, VolView } from "@/lib/kpiLoad";
import { sumWho } from "@/lib/kpiTodoist";
import { STAGE_LABEL } from "@/lib/redStreaks";
import { STATE_LABEL, type WatchState } from "@/lib/scheduleWatch";

function Panel({ title, sub, href, children }: { title: string; sub?: string; href?: string; children: ReactNode }) {
  return (
    <article className="kb-panel">
      <h2>
        {title}
        {sub ? <small>{sub}</small> : null}
        {href ? (
          <a className="kb-panel-more" href={href}>
            詳しく →
          </a>
        ) : null}
      </h2>
      {children}
    </article>
  );
}

const NoSource = ({ why }: { why?: string }) => (
  <p className="kb-nosource">
    {NO_SOURCE}
    {why ? <small>{why}</small> : null}
  </p>
);

/** 横の棒1本（量＝青。over の時だけ赤） */
function Bar({ label, n, max, unit = "件", over }: { label: string; n: number; max: number; unit?: string; over?: boolean }) {
  return (
    <div className="kb-bar">
      <span className="kb-bar-label">{label}</span>
      <span className="kb-bar-track">
        <span className={`kb-bar-fill${over ? " is-over" : ""}`} style={{ width: `${max > 0 ? Math.max(n > 0 ? 2 : 0, (100 * n) / max) : 0}%` }} />
      </span>
      <span className="kb-bar-num">
        {n}
        <small>{unit}</small>
      </span>
    </div>
  );
}

/* ---------- 判断の枚 ---------- */

export function JudgePanels({ wait, vol }: { wait: KpiExtra["wait"]; vol: VolView }) {
  const places = wait
    ? [
        { name: "Orca", d: wait.orca },
        { name: "デスク", d: wait.desk },
      ]
    : [];
  const cands = delegationCandidates(vol.meta?.orca?.rec30?.kind, DELEGATE_TOP);
  const weeks = vol.weeks.slice(-4).map((w) => ({ week: w.week, sum: sumAsks(w.idx.map((i) => vol.asks[i])) }));
  const askMax = Math.max(1, ...weeks.map((w) => w.sum?.asked ?? 0));
  const entries = ENTRY_ORDER.filter((k) => vol.cur.byEntry[k] > 0);
  const entryMax = Math.max(1, ...entries.map((k) => vol.cur.byEntry[k]));
  return (
    <section className="kb-panels" aria-label="判断の中身">
      <Panel title="待っている判断の古さ" sub={`線＝${WAIT_LIMIT_DAYS}日。線の外が黄（赤は締切が近い物だけ。締切の元はまだ無い）`} href="/mail">
        {wait ? (
          places.map((p) => {
            if (!p.d) return <NoSource key={p.name} why={`${p.name} の待ちを読めませんでした`} />;
            const b = waitBuckets(p.d.days);
            const max = Math.max(1, ...b.map((x) => x.n));
            return (
              <div key={p.name} className="kb-bargroup is-wait">
                <h3>
                  {p.name}
                  <small>
                    待ち {p.d.n}件・線の外 {p.d.over3}件
                  </small>
                </h3>
                {b.map((x) => (
                  <Bar key={x.label} label={x.label} n={x.n} max={max} over={x.over} />
                ))}
              </div>
            );
          })
        ) : (
          <NoSource why="待ちの数を読めませんでした" />
        )}
      </Panel>
      <Panel title="聞いた数と答えた数" sub="週ごと・Orca アイテムのボタン付きの問い" href="/kpi/all#decision-volume">
        {weeks.some((w) => w.sum) ? (
          <table className="kb-table">
            <thead>
              <tr>
                <th>週</th>
                <th>聞いた</th>
                <th>答えた</th>
                <th>答えるまで（中央値）</th>
              </tr>
            </thead>
            <tbody>
              {weeks.map((w) => (
                <tr key={w.week}>
                  <th>{w.week.slice(5).replace("-", "/")}〜</th>
                  {w.sum ? (
                    <>
                      <td>
                        <span className="kb-cellbar" style={{ width: `${(50 * w.sum.asked) / askMax}%` }} />
                        {w.sum.asked}
                      </td>
                      <td>
                        <span className="kb-cellbar" style={{ width: `${(50 * w.sum.answered) / askMax}%` }} />
                        {w.sum.answered}
                      </td>
                      <td>{w.sum.latencyMedianH != null ? `${w.sum.latencyMedianH}時間` : "—"}</td>
                    </>
                  ) : (
                    <td colSpan={3} className="is-none">
                      {NO_SOURCE}
                    </td>
                  )}
                </tr>
              ))}
            </tbody>
          </table>
        ) : (
          <NoSource why={vol.askError ? "聞いた数を読めませんでした" : "聞いた数の記録がまだありません"} />
        )}
      </Panel>
      <Panel title="任せる候補" sub={`直近30日・${DELEGATE_MIN_N}件以上で、おすすめ通りが ${DELEGATE_MIN_RATE}% 以上`} href="/kpi/all#decision-volume">
        {vol.meta?.orca?.rec30 ? (
          cands.length ? (
            <table className="kb-table">
              <thead>
                <tr>
                  <th>問いの種類</th>
                  <th>件数</th>
                  <th>おすすめ通り</th>
                </tr>
              </thead>
              <tbody>
                {cands.map((c) => (
                  <tr key={c.key}>
                    <th>{c.key}</th>
                    <td>{c.n}</td>
                    <td>{c.rate}%</td>
                  </tr>
                ))}
              </tbody>
            </table>
          ) : (
            <p className="kb-quiet">今は候補なし（線に届く種類が無い）</p>
          )
        ) : (
          <NoSource why="おすすめ通りに選ばれた率の記録がありません" />
        )}
        <p className="kb-quiet">候補を出すだけ。任せるかどうかは松野さんが決める。</p>
      </Panel>
      <Panel title="松野さんの判断の入口" sub={`直近7日・${vol.cur.owner}件`} href="/kpi/all#decision-volume">
        {entries.length ? entries.map((k) => <Bar key={k} label={ENTRY_LABEL[k]} n={vol.cur.byEntry[k]} max={entryMax} />) : <p className="kb-quiet">直近7日の判断の記録はありません</p>}
      </Panel>
    </section>
  );
}

/* ---------- 止まっている物の枚 ---------- */

const WATCH_ORDER: WatchState[] = ["black", "red", "yellow", "green", "white"];
const WATCH_SIG: Record<WatchState, string> = { black: "red", red: "red", yellow: "yellow", green: "green", white: "none" };
const BACKUP_TEXT: Record<string, { text: string; sig: string }> = {
  ok: { text: "周期どおりに成功", sig: "green" },
  ng: { text: "失敗か、周期より古い", sig: "red" },
  unknown: { text: "記録なし", sig: "none" },
};

export function StuckPanels({ red, schedule, backup, zaim, zaimOld }: { red: KpiExtra["red"]; schedule: KpiExtra["schedule"]; backup: KpiExtra["backup"]; zaim: ZaimKpi | null; zaimOld: string | null }) {
  const r = red ? redRows(red.views, red.lineDays, STAGE_LABEL) : null;
  const total = schedule ? WATCH_ORDER.reduce((a, k) => a + schedule.counts[k], 0) : 0;
  return (
    <section className="kb-panels" aria-label="止まっている物の中身">
      <Panel title="続いている赤" sub={red ? `長い順・線＝赤が出てから${red.lineDays}日目` : undefined} href="/kpi/red">
        {r && red ? (
          r.rows.length ? (
            <>
              {r.rows.map((x) => (
                <div key={x.id} className="kb-red">
                  <span className="kb-red-title" title={x.title}>
                    {x.title}
                  </span>
                  <span className="kb-red-track">
                    <span className={`kb-red-fill${x.over ? " is-over" : ""}`} style={{ width: `${x.pct}%` }} />
                    <span className="kb-red-line" style={{ left: `${x.linePct}%` }} />
                  </span>
                  <span className="kb-red-days">{x.days}日</span>
                  <span className={`kb-tag${x.mine ? " kb-who is-owner" : ""}`}>{x.stage}</span>
                </div>
              ))}
              {r.rest ? <p className="kb-quiet">ほか {r.rest}件</p> : null}
            </>
          ) : (
            <p className="kb-quiet">今赤の信号はありません</p>
          )
        ) : (
          <NoSource why="赤の記録を読めませんでした" />
        )}
      </Panel>
      <Panel title="定時実行の今" sub={schedule ? `見張っている ${total}本` : undefined} href="/schedule-watch">
        {schedule && !schedule.stale ? (
          <>
            <div className="kb-sigbar-bar" aria-hidden="true">
              {WATCH_ORDER.map((k) => (schedule.counts[k] ? <span key={k} className={`sig-${WATCH_SIG[k]}${k === "black" ? " is-black" : ""}`} style={{ flexGrow: schedule.counts[k] }} /> : null))}
            </div>
            <div className="kb-counts">
              {WATCH_ORDER.map((k) => (
                <span key={k} className={`kb-count sig-${WATCH_SIG[k]}`}>
                  <strong>{schedule.counts[k]}</strong>
                  {STATE_LABEL[k]}
                </span>
              ))}
            </div>
          </>
        ) : (
          <NoSource why={schedule?.stale ? "見張りの収集が止まっています" : "見張りの記録を読めませんでした"} />
        )}
      </Panel>
      <Panel title="Zaim：止まっている口座" sub={zaim?.kpi ? `正常 ${zaim.kpi.ok}・止まり ${zaim.kpi.stopped}・松野さんの操作待ち ${zaim.kpi.owner_actions ?? 0}件` : undefined} href="/kpi/all?zaim=open#zaim-detail">
        {zaimOld ? <p className="kb-quiet">{zaimOld}。止まりの数は今と違うことがある</p> : null}
        {zaim ? (
          zaim.top_stopped.length ? (
            <table className="kb-table">
              <thead>
                <tr>
                  <th>口座</th>
                  <th>止まった日数</th>
                  <th>わけ</th>
                </tr>
              </thead>
              <tbody>
                {zaim.top_stopped.slice(0, 6).map((a) => (
                  <tr key={a.name}>
                    <th>{a.name}</th>
                    <td>{a.days != null ? `${Math.round(a.days)}日` : "—"}</td>
                    <td className="kb-cell-text">{a.cause ?? "—"}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          ) : (
            <p className="kb-quiet">止まっている口座はありません</p>
          )
        ) : (
          <NoSource why="Zaim の記録を読めませんでした" />
        )}
      </Panel>
      <Panel title="バックアップ：守る対象" sub={backup ? `${backup.day} の記録` : undefined} href="/schedule-watch">
        {backup ? (
          <>
            {backup.items.map((i) => {
              const t = BACKUP_TEXT[i.status] ?? BACKUP_TEXT.unknown;
              return (
                <div key={i.label} className="kb-backup">
                  <span className={`kb-status sig-${t.sig}`}>
                    <span className="kb-dot" aria-hidden="true" />
                    {t.text}
                  </span>
                  <span>
                    {i.label}（{i.every}）
                  </span>
                </div>
              );
            })}
            <p className="kb-quiet">{backup.hold}</p>
          </>
        ) : (
          <NoSource why="バックアップの記録を読めませんでした" />
        )}
      </Panel>
    </section>
  );
}

/* ---------- 仕事の流れの枚 ---------- */

const md = (d: string) => d.slice(5).replace("-", "/");

export function WorkPanels({ tdv, flows }: { tdv: TodoistView; flows: FlowView[] }) {
  const days = tdv.days.slice(-14).map((d, i) => ({ d, x: tdv.series.slice(-14)[i] }));
  const dayMax = Math.max(1, ...days.map((p) => (p.x ? Math.max(p.x.added, sumWho(p.x.completed) + sumWho(p.x.deleted)) : 0)));
  const latest = [...tdv.series].reverse().find((x) => x && x.by_project && Object.keys(x.by_project).length);
  const projects = latest?.by_project ? Object.entries(latest.by_project).sort((a, b) => b[1] - a[1]) : [];
  const orca = flows.find((f) => f.entity === "orca");
  const weeks = (orca?.series ?? []).filter((w): w is NonNullable<typeof w> => w != null).slice(-5);
  const weekMax = Math.max(1, ...weeks.map((w) => Math.max(w.in, flowOut(w))));
  const lastWeek = weeks[weeks.length - 1];
  const bots = lastWeek?.by_bot ? Object.entries(lastWeek.by_bot).sort((a, b) => b[1].open_end - a[1].open_end) : [];
  const botMax = Math.max(1, ...bots.map(([, c]) => c.open_end));
  return (
    <section className="kb-panels" aria-label="仕事の流れの中身">
      <Panel title="Todoist：日ごとの新規と処置" sub="直近14日・上＝入った／下＝閉じた（完了＋削除）" href="/kpi/all#todoist-counts">
        {days.some((p) => p.x) ? (
          <div className="kb-updown" role="img" aria-label="日ごとの新規と処置の棒">
            {days.map((p) => {
              const closed = p.x ? sumWho(p.x.completed) + sumWho(p.x.deleted) : 0;
              return (
                <div key={p.d} className="kb-updown-col" title={p.x ? `${md(p.d)} 新規 ${p.x.added}・処置 ${closed}` : `${md(p.d)} ${NO_SOURCE}`}>
                  <span className="kb-updown-num">{p.x ? p.x.added : ""}</span>
                  <span className="kb-updown-up">{p.x ? <i style={{ height: `${(100 * p.x.added) / dayMax}%` }} /> : null}</span>
                  <span className="kb-updown-day">{p.x ? md(p.d) : "—"}</span>
                  <span className="kb-updown-down">{p.x ? <i style={{ height: `${(100 * closed) / dayMax}%` }} /> : null}</span>
                  <span className="kb-updown-num">{p.x ? closed : ""}</span>
                </div>
              );
            })}
          </div>
        ) : (
          <NoSource why={tdv.error ? "Todoist の日ごとの数を読めませんでした" : "日ごとの記録がまだありません"} />
        )}
      </Panel>
      <Panel title="Orca アイテム：週ごとのインとアウト" sub="全ボット・今週は途中" href="/kpi/all#flow-orca">
        {weeks.length ? (
          <table className="kb-table">
            <thead>
              <tr>
                <th>週</th>
                <th>イン</th>
                <th>アウト</th>
                <th>週末の残</th>
              </tr>
            </thead>
            <tbody>
              {weeks.map((w) => (
                <tr key={w.week_start}>
                  <th>
                    {md(w.week_start)}〜{w.partial ? "（途中）" : ""}
                  </th>
                  <td>
                    <span className="kb-cellbar" style={{ width: `${(50 * w.in) / weekMax}%` }} />
                    {w.in}
                  </td>
                  <td>
                    <span className="kb-cellbar is-out" style={{ width: `${(50 * flowOut(w)) / weekMax}%` }} />
                    {flowOut(w)}
                  </td>
                  <td>{w.open_end}</td>
                </tr>
              ))}
            </tbody>
          </table>
        ) : (
          <NoSource why={orca?.error ? "Orca の集計を読めませんでした" : "週ごとの記録がまだありません"} />
        )}
      </Panel>
      <Panel title="Todoist の残り：プロジェクト別" sub={latest ? `${md(latest.day)} の数` : undefined} href="/kpi/all#todoist-counts">
        {projects.length ? (
          <>
            {projects.slice(0, 8).map(([name, n]) => (
              <Bar key={name} label={name} n={n} max={projects[0][1]} />
            ))}
            {projects.length > 8 ? <p className="kb-quiet">ほか {projects.length - 8}個</p> : null}
          </>
        ) : (
          <NoSource why="プロジェクト別の数の記録がありません" />
        )}
      </Panel>
      <Panel title="Orca の残：ボット別" sub={lastWeek ? `${md(lastWeek.week_start)} の週` : undefined} href="/kpi/all#flow-orca">
        {bots.length ? (
          <>
            {bots.slice(0, 8).map(([name, c]) => (
              <Bar key={name} label={name} n={c.open_end} max={botMax} />
            ))}
            {bots.length > 8 ? <p className="kb-quiet">ほか {bots.length - 8}</p> : null}
          </>
        ) : (
          <NoSource why="ボット別の数の記録がありません" />
        )}
      </Panel>
    </section>
  );
}

/* ---------- AI と育ちの枚 ---------- */

const FUEL_TEXT: Record<FuelState, string> = { ok: "使える", low: "残り少ない", empty: "使えない", unknown: "不明" };
const FUEL_SIG: Record<FuelState, "green" | "yellow" | "red" | "none"> = { ok: "green", low: "yellow", empty: "red", unknown: "none" };

export function AiPanels({ ai, pace }: { ai: KpiExtra["ai"]; pace: KpiCard | undefined }) {
  const paceDates = pace?.sparkDates ?? [];
  const pacePts = (pace?.spark ?? []).map((v, i) => ({ v, label: paceDates[i] ?? "" })).slice(-8);
  const paceMax = Math.max(1, pace?.goal ?? 0, ...pacePts.map((p) => p.v ?? 0));
  return (
    <section className="kb-panels" aria-label="AI と育ちの中身">
      <div className="kb-panel kb-fuel-panel">
        <h2>
          燃料計（AI ごとの残り）<small>残り＝100 − 使用率。5時間枠と週枠は別。どちらかが尽きると使えない</small>
          <a className="kb-panel-more" href="/ai-usage">
            詳しく →
          </a>
        </h2>
        {ai ? (
          <div className="kb-fuels">
            {fuelGauges(ai.rows).map((g) => (
              <div key={g.agent} className={`kb-fuel is-${g.state}`}>
                <div className="kb-fuel-head">
                  <strong>{g.label}</strong>
                  <span className={`kb-status sig-${FUEL_SIG[g.state]}`}>
                    <span className="kb-dot" aria-hidden="true" />
                    {FUEL_TEXT[g.state]}
                  </span>
                </div>
                <p className="kb-fuel-verdict">{g.verdict}</p>
                {([g.short, g.long] as const).map((f, i) =>
                  f ? (
                    <div key={f.slot} className={`kb-fuel-row is-${f.state}`}>
                      <span className="kb-fuel-label">{f.label}</span>
                      <span className="kb-fuel-track" role="img" aria-label={f.remain == null ? `${f.label} 不明` : `${f.label} 残り ${f.remain}%`}>
                        {f.remain == null ? null : <span className="kb-fuel-fill" style={{ width: `${f.remain}%` }} />}
                      </span>
                      <span className="kb-fuel-num">{f.remain == null ? "不明" : `残り ${f.remain}%`}</span>
                      <span className="kb-fuel-reset">{f.why ?? (fuelResetText(f.resetsAt) ? `回復 ${fuelResetText(f.resetsAt)}` : "回復時刻は不明")}</span>
                    </div>
                  ) : (
                    <div key={i} className="kb-fuel-row is-none">
                      <span className="kb-fuel-label">{i === 0 ? "5時間枠" : "週枠"}</span>
                      <span className="kb-fuel-reset">この AI には無い（記録なし）</span>
                    </div>
                  ),
                )}
              </div>
            ))}
          </div>
        ) : (
          <NoSource why="AI 使用量の記録を読めませんでした（残りは不明）" />
        )}
      </div>
      <Panel title="上限に当たった回数" sub="Claude Code・直近7日" href="/ai-usage">
        {ai && ai.limitHits != null ? (
          <p className="kb-onenum">
            {ai.limitHits}
            <small>回</small>
          </p>
        ) : (
          <NoSource why="上限に当たった回数の記録がありません" />
        )}
        <p className="kb-quiet">目標 0回。当たった週は、軽い作業を別のエージェントへ振る合図。</p>
      </Panel>
      <Panel title="社員づくりのペース" sub={pace?.goal != null ? `週ごと・目標 ${pace.goal}${pace.unit ?? ""}` : "週ごと"} href={pace?.href}>
        {pacePts.some((p) => p.v != null) ? (
          pacePts.map((p, i) => (p.v == null ? <NoSource key={i} why={p.label} /> : <Bar key={i} label={p.label} n={p.v} max={paceMax} />))
        ) : (
          <NoSource why="社員づくりの記録を読めませんでした" />
        )}
      </Panel>
    </section>
  );
}
