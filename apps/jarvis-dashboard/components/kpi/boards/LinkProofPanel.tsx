/** KPI ボード 8枚目「質問」の期間限定の KPI: 判断ログ・質問台帳へのつながりの実証（アイテム642・592）。見るだけ */
import raw from "@/data/askLinkProof.json";
import { PROOF_CHECKS, STATUS_TEXT, checkText, proofView, type ProofData } from "@/lib/kpiLinkProof";
import { askTime } from "@/lib/kpiAsk";
import { DueTag, StatusDot } from "./BoardParts";

const data = raw as ProofData;

export default function LinkProofPanel({ now }: { now: number }) {
  const v = proofView(data, now);
  if (!v) return null;
  return (
    <section className="kb-list" aria-label={data.title}>
      <h2>
        {data.title}
        <small>期間限定・{askTime(data.as_of)} 時点</small>
      </h2>
      <div className="kb-row kb-ask-row kb-proof-head">
        <StatusDot sig={v.ready ? "green" : "yellow"} />
        <span className="kb-row-main">
          <span className="kb-row-title">
            達成 {v.achieved}／対象 {v.total}
          </span>
          <span className="kb-row-detail">
            未接続 {v.counts.unlinked}・未検証 {v.counts.untested}
          </span>
          <span className="kb-row-detail">
            {v.ready ? "全部済みました。松野さんの確認で、この表示は終わります。" : `確かめる項目は ${v.checksTotal} のうち ${v.checksPassed} が済み（合格 ${v.checksPassed - v.checksException}・松野さんが了承した例外 ${v.checksException}）。残りは未達か、まだ確かめていない物です`}
          </span>
        </span>
      </div>
      <table className="kb-tok-table kb-proof-table">
        <thead>
          <tr>
            <th>担当</th>
            {PROOF_CHECKS.map(([k, t]) => (
              <th key={k}>
                {k}. {t}
              </th>
            ))}
            <th>期限</th>
          </tr>
        </thead>
        <tbody>
          {v.rows.map(({ agent: a, status, due }) => (
            <tr key={a.id}>
              <td>
                <b>{a.name}</b>
                <small>{STATUS_TEXT[status]}</small>
              </td>
              {PROOF_CHECKS.map(([k]) => {
                const c = checkText(a.checks[k]);
                return (
                  <td key={k}>
                    <span className={`kb-status sig-${c.sig}`}>
                      <span className="kb-dot" aria-hidden="true" />
                      {c.text}
                    </span>
                  </td>
                );
              })}
              <td>
                <DueTag due={due} />
              </td>
            </tr>
          ))}
        </tbody>
      </table>
      <p className="kb-quiet">{data.due_note}</p>
      <details className="kb-proof-more">
        <summary>担当ごとの証拠と次の一手</summary>
        {v.rows.map(({ agent: a }) => (
          <div key={a.id} className="kb-proof-agent">
            <h3>{a.name}</h3>
            <p>つなぎ方: {a.route}</p>
            <p>対象にした根拠: {a.basis}</p>
            <ul>
              {PROOF_CHECKS.map(([k]) => {
                const c = a.checks[k];
                return (
                  <li key={k}>
                    {k}. {checkText(c).text}: {c.note}
                    {c.evidence?.length ? <small>証拠: {c.evidence.join("／")}</small> : null}
                    {c.ok_ref ? <small>了承: {c.ok_ref}</small> : null}
                  </li>
                );
              })}
            </ul>
            <p>次: {a.next.map((n) => `${n.who}が${n.what}`).join(" → ")}</p>
          </div>
        ))}
      </details>
      <details className="kb-proof-more">
        <summary>対象の決め方と、対象外 {data.excluded.length}件</summary>
        <p>{data.scope_rule}</p>
        <ul>
          {data.excluded.map((e) => (
            <li key={e.name}>
              {e.name}: {e.reason}
            </li>
          ))}
        </ul>
      </details>
    </section>
  );
}
