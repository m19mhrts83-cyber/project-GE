/** KPI ボード 8枚目「質問」の週の数字（アイテム650）。見るだけ。未計測は 0 と書かない */
import { weekView, type WeekLine, type WeekRow } from "@/lib/kpiAskWeekly";
import { StatusDot } from "./BoardParts";

function Line({ line }: { line: WeekLine }) {
  return (
    <div className={`kb-row kb-askweek-row sig-${line.sig}`} tabIndex={0} data-kb-row data-kb-item="" data-kb-rowid={`askweek:${line.id}`}>
      <StatusDot sig={line.sig} />
      <span className="kb-row-main">
        <span className="kb-row-title">{line.title}</span>
        <span className="kb-row-detail">{line.compare}</span>
        {line.routes.map((r) => (
          <span key={r} className="kb-row-detail">{r}</span>
        ))}
      </span>
      <span className="kb-row-value">{line.value}</span>
    </div>
  );
}

export default function AskWeekPanel({ rows }: { rows: WeekRow[] | null }) {
  if (!rows) return <p className="kb-quiet">週の数字を読めませんでした。0件という意味ではありません。</p>;
  const v = weekView(rows);
  if (!v) return <p className="kb-quiet">週の数字はまだ数えていません。0件という意味ではありません。</p>;
  return (
    <>
      <section className="kb-list" aria-label="週の数字">
        <h2>
          週の数字<small>{v.span}（土〜金）・どれも少ないほど良い</small>
        </h2>
        {v.lines.map((l) => (
          <Line key={l.id} line={l} />
        ))}
      </section>
      <section className="kb-list" aria-label="歯止め">
        <h2>
          歯止め<small>1つでも増えた週は、上の数字が減っても改善と数えない</small>
        </h2>
        {v.guards.map((l) => (
          <Line key={l.id} line={l} />
        ))}
      </section>
      {v.trial.length ? <p className="kb-quiet">試しの分（上の数字に入れない）: {v.trial.join("、")}</p> : null}
    </>
  );
}
