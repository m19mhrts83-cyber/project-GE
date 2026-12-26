/** KPI ボード 9枚目「トークン」の中身: 区分（実測／枠%だけ／取れない）・週次の推移・タスク別の上位。見るだけ（ボタンは無い） */
import { LANE_LABEL, PROVIDERS, WEIGHT_NOTE, coverageViews, fmtTok, unitViews, weekSeries, type TokenUnitRow, type TokensInput } from "@/lib/kpiTokens";

const FMT = new Intl.DateTimeFormat("ja-JP", { timeZone: "Asia/Tokyo", month: "numeric", day: "numeric", hour: "2-digit", minute: "2-digit" });
const when = (iso: string | undefined) => (iso && Number.isFinite(Date.parse(iso)) ? FMT.format(Date.parse(iso)) : "—");
const md = (iso: string) => `${Number(iso.slice(5, 7))}/${Number(iso.slice(8, 10))}`;

function UnitList({ rows, empty }: { rows: TokenUnitRow[]; empty: string }) {
  const v = unitViews(rows);
  if (!v.length) return <p className="kb-empty">{empty}</p>;
  return (
    <ol className="kb-tok-units">
      {v.map((u, i) => (
        <li key={u.key} className={u.tied ? "" : "is-loose"}>
          <span className="kb-tok-rank">{i + 1}</span>
          <span className="kb-row-main">
            <span className="kb-row-title">{u.title}</span>
            <span className="kb-row-detail">
              {u.kind}・{u.model}
              {u.who !== "—" ? `・持ち主 ${u.who}` : ""}
            </span>
            <span className="kb-row-detail">{u.detail}</span>
          </span>
          <span className="kb-tok-val">
            <strong>{u.weight}</strong>
            <span className="kb-tok-bar" style={{ width: `${Math.max(4, u.share * 100)}%` }} />
          </span>
        </li>
      ))}
    </ol>
  );
}

export default function TokensPanel({ input }: { input: TokensInput | null }) {
  if (!input) return <p className="kb-quiet">トークンの表を読めませんでした。0 という意味ではありません。</p>;
  const cov = coverageViews(input);
  const meta = input.meta;
  return (
    <>
      <section className="kb-list" aria-label="測れる範囲">
        <h2>
          測れる範囲<small>実測／枠%だけ／取れない。取れない値は 0 で埋めません</small>
        </h2>
        {cov.length ? (
          <table className="kb-tok-table kb-tok-cov">
            <thead>
              <tr>
                <th>だれ（契約）</th>
                <th>区分</th>
                <th>枠のいま</th>
                <th>仕事への結びつけ方</th>
              </tr>
            </thead>
            <tbody>
              {cov.map((c) => (
                <tr key={c.agent}>
                  <td>{c.agent}</td>
                  <td>
                    <span className={`kb-tok-measure is-${c.measure}`}>{c.label}</span>
                  </td>
                  <td>{c.pct ?? "—"}</td>
                  <td>
                    {c.link}
                    <small>{c.note}</small>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        ) : (
          <p className="kb-empty">区分の表がまだ届いていません（Mac の集計が入ると出ます）</p>
        )}
      </section>

      {PROVIDERS.map((p) => {
        const s = weekSeries(input.weekly, p.id);
        const maxDay = Math.max(...s.map((w) => w.perDay), 1);
        return (
          <section key={p.id} className="kb-list" aria-label={`${p.label}の週次`}>
            <h2>
              {p.label} の週次<small>同じ契約の中だけで比べます。1日あたりの目安で並べた長さ</small>
            </h2>
            {s.length ? (
              <table className="kb-tok-table">
                <thead>
                  <tr>
                    <th>週</th>
                    <th>1日あたり（目安）</th>
                    <th>新規入力</th>
                    <th>キャッシュ書込</th>
                    <th>キャッシュ読み</th>
                    <th>出力</th>
                    <th>持ち場・モデル</th>
                  </tr>
                </thead>
                <tbody>
                  {s.map((w) => (
                    <tr key={w.week}>
                      <td>
                        {md(w.week)}の週<small>{w.days}日分・応答 {w.requests.toLocaleString("ja-JP")}</small>
                      </td>
                      <td className="kb-tok-barcell">
                        <strong>{fmtTok(w.perDay)}</strong>
                        <span className="kb-tok-bar" style={{ width: `${Math.max(4, (w.perDay / maxDay) * 100)}%` }} />
                      </td>
                      <td>{fmtTok(w.input_new)}</td>
                      <td>{fmtTok(w.cache_write)}</td>
                      <td>{fmtTok(w.cache_read)}</td>
                      <td>{fmtTok(w.output)}</td>
                      <td>
                        {w.lanes.map((l) => `${LANE_LABEL[l.lane]} ${Math.round(l.share * 100)}%`).join("・")}
                        <small>{w.models.slice(0, 3).map((m) => `${m.model} ${Math.round(m.share * 100)}%`).join("・")}</small>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            ) : (
              <p className="kb-empty">記録がありません（0 ではありません）</p>
            )}
            <div className="kb-tok-cols">
              <div>
                <h3>今週の上位（多い順）</h3>
                <UnitList rows={input.topWeek[p.id]} empty="今週の記録はまだありません" />
              </div>
              <div>
                <h3>{meta ? `${md(meta.since)} からの上位` : "記録のある全期間の上位"}</h3>
                <UnitList rows={input.top[p.id]} empty="記録がありません" />
              </div>
            </div>
          </section>
        );
      })}

      <p className="kb-quiet">
        {WEIGHT_NOTE}。薄い行は、まだ仕事（アイテム・定時）に結びついていない分（ボットのふだんの会話・その他）です。
        {meta ? ` 集計 ${when(meta.generated_at)}・範囲 ${md(meta.since)}〜${md(meta.until)}。` : " 集計の説明がまだ届いていません。"}
        {meta?.notes?.length ? ` 注意: ${meta.notes.join("／")}` : ""}
      </p>
    </>
  );
}
