/** KPI ボード 8枚目「質問」の中身: 誰が・何を・いつまでに・次にいつ聞くか。見るだけ（ボタンは無い） */
import { askItems, askTime, type AskInput, type AskItem } from "@/lib/kpiAsk";
import type { ReactNode } from "react";
import { DueTag, StatusDot, WhoTag } from "./BoardParts";

function AskLine({ item }: { item: AskItem }) {
  return (
    <div className={`kb-row kb-ask-row sig-${item.sig}`} tabIndex={0} data-kb-row data-kb-item="" data-kb-rowid={`ask:${item.id}`}>
      <StatusDot sig={item.sig} />
      <span className="kb-row-main">
        <span className="kb-row-title">{item.title}</span>
        <span className="kb-row-detail">{item.detail}</span>
      </span>
      <span className="kb-row-value">{item.next}</span>
      <WhoTag who={item.who} />
      <DueTag due={item.due} />
    </div>
  );
}

/** children＝週の数字。試しの行は数が多いので、その上に置く */
export default function AskPanel({ input, now, children }: { input: AskInput | null; now: number; children?: ReactNode }) {
  if (!input)
    return (
      <>
        <p className="kb-quiet">質問の台帳を読めませんでした。0件という意味ではありません。</p>
        {children}
      </>
    );
  const live = askItems(input, now, false);
  const trial = askItems(input, now, true);
  return (
    <>
      <section className="kb-list" aria-label="動いている質問">
        <h2>
          動いている質問
          <small>
            {live.length}件・台帳が最後に動いた時刻 {askTime(input.lastMoved)}
          </small>
        </h2>
        {live.length ? live.map((i) => <AskLine key={i.id} item={i} />) : <p className="kb-empty">いま聞いている質問はありません</p>}
      </section>
      {children}
      {trial.length ? (
        <section className="kb-list is-tantou" aria-label="試しの行">
          <h2>
            試しの行<small>{trial.length}件・本物の質問ではありません。答えなくてよい</small>
          </h2>
          {trial.map((i) => (
            <AskLine key={i.id} item={i} />
          ))}
        </section>
      ) : null}
    </>
  );
}
