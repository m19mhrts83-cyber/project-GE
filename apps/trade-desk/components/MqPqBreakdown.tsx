import type { PqRow } from "@/lib/mqOccupancy";
import { fmtDelta, fmtManUnit, fmtMqMan } from "@/lib/mqUnits";

function pct(r: number | null): string {
  return r == null ? "—" : `${Math.round(r * 100)}%`;
}

/** 月ごとの「P 平均賃料 × Q 入居戸数 ＝ PQ 賃料収入」 */
export default function MqPqBreakdown({
  rows,
  highlightMonth,
  showEntityBreakdown,
  recordedThrough,
  unmatched,
}: {
  rows: PqRow[];
  highlightMonth?: string | null;
  showEntityBreakdown: boolean;
  recordedThrough: string | null;
  unmatched: number;
}) {
  if (rows.length === 0) return null;
  const notes = Array.from(new Set(rows.flatMap((r) => r.ownerNotes)));
  const anyBeyond = rows.some((r) => r.beyondRecord);
  return (
    <div className="card mq-pq-card" style={{ marginTop: 12 }}>
      <header>
        <span className="lvl">PQ</span>
        <strong>賃料収入 ＝ P 平均賃料 × Q 入居戸数</strong>
      </header>
      <div className="mq-pq-scroll">
        <table className="mq-pq-table" style={{ marginTop: 8 }}>
          <thead>
            <tr>
              <th>月</th>
              <th className="num">P 平均賃料</th>
              <th aria-hidden="true"></th>
              <th className="num">Q 入居</th>
              <th aria-hidden="true"></th>
              <th className="num">PQ 賃料収入</th>
              <th className="num">Q 前月比</th>
              <th className="num">空室 / 総戸数</th>
              <th className="num">稼働率</th>
            </tr>
          </thead>
          <tbody>
            {rows.map((r) => {
              const hl = highlightMonth === r.month;
              return (
                <tr
                  key={r.month}
                  className={hl ? "mq-pq-hl" : undefined}
                  style={hl ? { fontWeight: 600 } : undefined}
                >
                  <td>
                    {r.month}
                    {r.beyondRecord || r.ownerNotes.length ? <sup>※</sup> : null}
                    <div className="mq-pq-eq-phone">
                      {fmtManUnit(r.p)} × {r.q}戸 ＝ {r.pq == null ? "—" : fmtMqMan(r.pq)}
                      <span className="meta">
                        {" "}前月 {fmtDelta(r.qDelta)}・空室 {r.vacant}/{r.total}・{pct(r.rate)}
                      </span>
                    </div>
                    {showEntityBreakdown ? (
                      <div className="meta" style={{ fontWeight: 400 }}>
                        法人 {fmtManUnit(r.byEntity.corporate.p)}×{r.byEntity.corporate.q}
                        {" ／ "}
                        個人 {fmtManUnit(r.byEntity.personal.p)}×{r.byEntity.personal.q}
                      </div>
                    ) : null}
                  </td>
                  <td className="num">{fmtManUnit(r.p)}</td>
                  <td aria-hidden="true">×</td>
                  <td className="num">{r.q}戸</td>
                  <td aria-hidden="true">＝</td>
                  <td className="num">{r.pq == null ? "—" : fmtMqMan(r.pq)}</td>
                  <td className="num">{fmtDelta(r.qDelta)}</td>
                  <td className="num">
                    {r.vacant} / {r.total}
                  </td>
                  <td className="num">{pct(r.rate)}</td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
      <p className="meta" style={{ marginTop: 8 }}>
        P は PQ÷Q（入金ベースの平均。管理費等が引かれた手取りの場合あり）。Q は号室ごとの入居戸数（空室月〜入居月の前月を空室、月単位）。
        {(() => {
          const last = rows[rows.length - 1];
          return last?.contractRentAvgYen != null
            ? ` 参考: 契約賃料の平均 ${fmtManUnit(last.contractRentAvgYen / 10000)}（${last.month}・共益費別）。`
            : "";
        })()}
      </p>
      <p className="meta" style={{ marginTop: 4 }}>
        空室記録は {recordedThrough ?? "—"} まで反映済み
        {anyBeyond ? "（※それ以降の月は現況のまま延長）" : ""}。
        {notes.length ? ` ※本人申告: ${notes.join("・")}。` : ""}
        {unmatched > 0 ? ` 物件マスタに無い号室 ${unmatched} 件は数えていません。` : ""}
      </p>
    </div>
  );
}
