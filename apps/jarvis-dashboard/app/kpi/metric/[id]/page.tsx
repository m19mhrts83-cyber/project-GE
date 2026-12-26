import { notFound } from "next/navigation";
import Shell from "@/components/Shell";
import KpiSpark from "@/components/kpi/KpiSpark";
import { StatusDot, TurnRow } from "@/components/kpi/boards/BoardParts";
import { achievement, deltaLine, kpiSignal, cardStreak } from "@/lib/kpi";
import { BOARDS, NO_SOURCE, cardBoard, drillFacts, turnItems, MONTHLY_LABEL } from "@/lib/kpiBoards";
import { loadKpi, yen } from "@/lib/kpiLoad";

export const dynamic = "force-dynamic";

const fmt = (n: number, unit = "", digits = 0) =>
  unit === "円" ? yen(n) : `${n.toLocaleString("ja-JP", { minimumFractionDigits: digits, maximumFractionDigits: digits })}${unit}`;

/**
 * KPI の掘り下げ（アイテム592）: 1つの数字を1画面で見る。今の値・前回比・目標との差・推移・決め方・元・鮮度と、
 * その数字から出ている「松野さんの番／担当の行」。読むだけ。数字は長い画面・ボードと同じ元（lib/kpiLoad.ts）。
 */
export default async function KpiMetricPage({ params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  const { cards, extra } = await loadKpi();
  const c = cards.find((x) => x.id === id);
  if (!c) notFound();
  const sig = kpiSignal(c);
  const noSource = c.state === "unconnected" || c.state === "preparing";
  const noData = noSource || c.num == null;
  const d = noData ? null : deltaLine(c);
  const a = noData ? null : achievement(c.num, c.goal, c.better);
  const streak = cardStreak(c);
  const digits = c.digits ?? (c.unit === "%" ? 1 : 0);
  const goal = c.goal != null && Number.isFinite(c.goal) ? c.goal : null;
  const pts = c.spark.filter((v) => v != null && Number.isFinite(v)).length;
  const b = cardBoard(c.id);
  const board = b === "monthly" ? null : BOARDS.find((x) => x.id === b);
  const rows = turnItems(cards, { wait: extra.wait, red: extra.red }).filter((i) => i.id === c.id || i.id.startsWith(`${c.id}:`) || (c.id === "red_streaks" && i.id.startsWith("red:")));
  return (
    <Shell active="/kpi">
      <div className="kpi-page kb kb-drill">
        <p className="kpi-back">
          <a href={board ? `/kpi?b=${board.id}` : "/kpi/all"}>← {board ? `${board.label}の枚へ` : `全部の数字へ（${MONTHLY_LABEL}）`}</a>
        </p>
        <header className="kb-drill-head">
          <StatusDot sig={sig} />
          <h1>{c.name}</h1>
        </header>
        <div className="kb-drill-grid">
          <section className={`kb-ban sig-${sig}`} aria-label="今の値">
            <span className="kb-ban-label">{noSource ? "この数字はまだ元がありません" : (c.valueLabel ?? "今の値")}</span>
            <span className="kb-ban-value">{noSource ? NO_SOURCE : c.value}</span>
            <span className="kb-ban-note">
              {[d?.text.replace(/^（|）$/g, ""), goal != null ? `目標 ${fmt(goal, c.unit)}` : null, a != null ? `達成度 ${a < 0 ? "0%未満" : `${a}%`}` : null, streak >= 2 ? `${streak}回続けて悪化` : null]
                .filter(Boolean)
                .join("・") || "\u00a0"}
            </span>
            {c.issue ? <p className="kb-drill-issue">あわせて見る条件: {c.issue}</p> : null}
            {c.needsOwner ? <p className="kb-drill-issue is-owner">松野さんの番: {c.needsOwner}</p> : null}
            {c.subValue ? <p className="kb-quiet">{c.subValue}</p> : null}
            {c.detail ? <p className="kb-quiet">{c.detail}</p> : null}
          </section>
          <section className="kb-panel" aria-label="推移">
            <h2>
              推移<small>{c.sparkLabel ?? ""}</small>
            </h2>
            {!noSource && pts >= 2 ? (
              <KpiSpark
                values={c.spark}
                labels={c.spark.map((_, i) => c.sparkDates?.[i] || "")}
                texts={c.spark.map((v) => (v == null || !Number.isFinite(v) ? "—" : fmt(v, c.unit, digits)))}
                goal={goal}
                goalText={goal != null ? fmt(goal, c.unit) : null}
                better={c.better}
                caption={c.sparkLabel}
              />
            ) : (
              <p className="kb-nosource">
                {pts === 1 ? "まだ1回分" : NO_SOURCE}
                <small>{pts === 1 ? "次の記録から線になります" : "推移の記録がありません"}</small>
              </p>
            )}
          </section>
        </div>
        <section className="kb-panel" aria-label="決め方と元">
          <h2>決め方と元</h2>
          <dl className="kb-facts">
            {drillFacts(c).map((f) => (
              <div key={f.label}>
                <dt>{f.label}</dt>
                <dd>{f.text}</dd>
              </div>
            ))}
          </dl>
          {c.href && !c.href.startsWith("/kpi/metric/") ? (
            <p className="kb-quiet">
              <a href={c.href}>内訳・操作の画面を開く →</a>
            </p>
          ) : null}
        </section>
        {rows.length ? (
          <section className="kb-list" aria-label="この数字から出ている行">
            <h2>
              この数字から出ている行<small>{rows.length}件</small>
            </h2>
            {rows.map((i) => (
              <TurnRow key={i.id} item={i} />
            ))}
          </section>
        ) : null}
      </div>
    </Shell>
  );
}
