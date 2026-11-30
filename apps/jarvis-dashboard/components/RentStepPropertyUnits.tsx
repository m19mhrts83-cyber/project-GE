import {
  formatMonth,
  sumTotals,
  unitStatusLabel,
  type NextOffer,
  type ParsedPropertyUnits,
} from "@/lib/rentStepPropertyUnits";

function yen(n: number | null) {
  return n == null ? "—" : `${n.toLocaleString("ja-JP")}円`;
}

function parking(n: number | null) {
  return n === 0 ? "なし" : yen(n);
}

function offerText(o: NextOffer) {
  const parts = [`家賃 ${yen(o.rent)}`];
  if (o.year1_rent != null) {
    parts.push(
      `${o.year1_label || "1年目"} ${o.year1_rent.toLocaleString("ja-JP")}円`,
    );
  }
  parts.push(
    `共益費 ${yen(o.common_fee)}`,
    `町内会費 ${yen(o.town_fee)}`,
    `CATV ${yen(o.catv_fee)}`,
    `駐車場 ${parking(o.parking_fee)}`,
  );
  return parts.join(" / ");
}

export default function RentStepPropertyUnits({
  data,
}: {
  data: ParsedPropertyUnits;
}) {
  if (!data.ok) {
    return (
      <section>
        <h2>物件別の号室一覧</h2>
        <p className="empty">読み込みに失敗しました（{data.error}）</p>
      </section>
    );
  }

  return (
    <>
      {data.properties.map((p) => {
        const offers = p.units.filter((u) => u.next_offer);
        return (
          <section key={p.property_id} aria-label={p.title}>
            <h2>{p.title}</h2>
            <p className="meta">
              {p.manager ? `管理: ${p.manager} · ` : ""}
              金額は{formatMonth(p.amounts_as_of) || "時点不明"}分 · 月額合計{" "}
              {yen(sumTotals(p.units))}
              。契約期間は当初契約書の記載です（更新後の期間ではありません）。段の判定と入金フォロー下書きの対象外です。
            </p>
            <div className="prop-event-table-wrap">
              <table className="prop-event-table" style={{ whiteSpace: "nowrap" }}>
                <thead>
                  <tr>
                    <th>号室・間取り</th>
                    <th>状況</th>
                    <th>家賃</th>
                    <th>共益費</th>
                    <th>町内会費</th>
                    <th>CATV</th>
                    <th>駐車場</th>
                    <th>合計</th>
                    <th>当初契約</th>
                    <th>入居</th>
                  </tr>
                </thead>
                <tbody>
                  {p.units.map((u) => (
                    <tr key={u.room}>
                      <td>
                        <strong>{u.room}</strong>
                        <div className="meta">
                          {u.layout || "—"}
                          {u.area_sqm != null ? ` ${u.area_sqm}㎡` : ""}
                        </div>
                      </td>
                      <td>
                        {unitStatusLabel(u)
                          .split("・")
                          .map((line) => (
                            <div key={line}>{line}</div>
                          ))}
                      </td>
                      <td>{yen(u.rent)}</td>
                      <td>{yen(u.common_fee)}</td>
                      <td>{yen(u.town_fee)}</td>
                      <td>{yen(u.catv_fee)}</td>
                      <td>{parking(u.parking_fee)}</td>
                      <td>
                        <strong>{yen(u.total)}</strong>
                      </td>
                      <td className="meta">
                        {u.contract_start || u.contract_end ? (
                          <>
                            <div>{u.contract_start || "—"}</div>
                            <div>〜{u.contract_end || "—"}</div>
                          </>
                        ) : (
                          "—"
                        )}
                      </td>
                      <td className="meta">{u.move_in || "—"}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            {offers.length > 0 ? (
              <ul className="etc-guide-list">
                {offers.map((u) => {
                  const o = u.next_offer as NextOffer;
                  return (
                    <li key={u.room}>
                      <strong>
                        {u.room} 次の募集（{o.confirmed ? "確定" : "案・未確定"}）
                      </strong>
                      : {offerText(o)}
                    </li>
                  );
                })}
              </ul>
            ) : null}
            {p.blank_note ? <p className="meta">{p.blank_note}</p> : null}
            {p.source ? <p className="meta">出どころ: {p.source}</p> : null}
          </section>
        );
      })}
    </>
  );
}
