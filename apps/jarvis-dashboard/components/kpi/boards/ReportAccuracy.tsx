/** KPI ボード9枚目の節: 見積もりの精度（担当・モデル・作業種別ごと）。見るだけ */
import { accuracy, THIN_N, type ReportRow } from "@/lib/kpiReport";

const min = (v: number | null) => (v == null ? "未計測" : `${Math.round(v * 10) / 10}分`);

export default function ReportAccuracy({ rows }: { rows: ReportRow[] | null }) {
  return (
    <section className="kb-list" aria-label="見積もりの精度">
      <h2>
        見積もりの精度<small>担当・モデル・作業種別の中だけで比べます。順位はつけません。時間は処理時間（待ちを除く）で、提示までの時間ではありません</small>
      </h2>
      {!rows ? (
        <p className="kb-empty">未取得（報告ログを読めませんでした。0 件という意味ではありません）</p>
      ) : !rows.length ? (
        <p className="kb-empty">記録はまだありません</p>
      ) : (
        <table className="kb-tok-table">
          <thead>
            <tr>
              <th>作業種別</th>
              <th>担当・モデル</th>
              <th>件数</th>
              <th>計測率</th>
              <th>処理時間（待ちを除く）の中央値</th>
              <th>絶対誤差の中央値</th>
            </tr>
          </thead>
          <tbody>
            {accuracy(rows).map((g) => (
              <tr key={`${g.workType}/${g.agent}/${g.model}`}>
                <td>{g.workType}</td>
                <td>
                  {g.agent}
                  <small>{g.model}</small>
                </td>
                <td>
                  {g.total}件<small>未計測 {g.unmeasured}件</small>
                </td>
                <td>
                  {g.ratePct}%<small>{g.measured}/{g.total}</small>
                </td>
                <td>
                  {min(g.medianActualMin)}
                  <small>n={g.actualN}</small>
                </td>
                <td>
                  {min(g.medianAbsErrMin)}
                  <small>
                    {g.medianAbsErrPct == null ? "" : `${g.medianAbsErrPct}%・`}n={g.measured}
                    {g.thin && g.measured ? `（${THIN_N}件未満は参考）` : ""}
                  </small>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </section>
  );
}
