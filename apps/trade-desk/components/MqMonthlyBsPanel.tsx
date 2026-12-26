import {
  BS_ASSET_LINES,
  BS_EQUITY_LINES,
  BS_LIAB_LINES,
  BS_LINE_LABELS,
  type BsLineKey,
  type MonthlyBsColumn,
  type MonthlyPl,
  type UnitMonthlyBs,
} from "@/lib/mqMonthlyBs";
import { fmtMqMan } from "@/lib/mqUnits";

const man = (yen: number) => fmtMqMan(yen / 10_000);
const yenText = (yen: number) => `${yen.toLocaleString("ja-JP")}円`;

function monthLabel(c: MonthlyBsColumn): string {
  const m = `${Number(c.month.slice(5))}月`;
  return c.partial ? `${m}（${Number(c.asOf.slice(8))}日まで）` : m;
}

const PL_ROWS: { key: keyof MonthlyPl; label: string; bold?: boolean }[] = [
  { key: "pq", label: "PQ 売上" },
  { key: "vq", label: "VQ 変動費" },
  { key: "f", label: "F 固定費", bold: true },
  { key: "fCash", label: "　払った経費" },
  { key: "interest", label: "　利息" },
  { key: "depreciation", label: "　償却" },
  { key: "g", label: "G 利益", bold: true },
  { key: "tax", label: "税" },
  { key: "afterTax", label: "税の後（BS の今期の利益へ）", bold: true },
];

export default function MqMonthlyBsPanel({ bs, year }: { bs: UnitMonthlyBs; year: string }) {
  const cols = bs.columns.filter((c) => c.month.startsWith(year));
  if (cols.length === 0) {
    return (
      <p className="meta" style={{ marginTop: 12 }}>
        月次BSは2026年1月からです。
      </p>
    );
  }
  const used = (k: BsLineKey) => cols.some((c) => c.lines[k] !== 0 || c.estimated.includes(k)) || k === "receivables";
  const lineRow = (k: BsLineKey) =>
    used(k) ? (
      <tr key={k}>
        <td>{BS_LINE_LABELS[k]}</td>
        {cols.map((c) => (
          <td key={c.month} className="num" title={yenText(c.lines[k])}>
            {man(c.lines[k])}
            {c.estimated.includes(k) ? <span className="meta"> 推定</span> : null}
          </td>
        ))}
      </tr>
    ) : null;
  const totalRow = (label: string, pick: (c: MonthlyBsColumn) => number) => (
    <tr>
      <td>
        <strong>{label}</strong>
      </td>
      {cols.map((c) => (
        <td key={c.month} className="num" title={yenText(pick(c))}>
          <strong>{man(pick(c))}</strong>
        </td>
      ))}
    </tr>
  );
  const head = (first: string) => (
    <thead>
      <tr>
        <th>{first}</th>
        {cols.map((c) => (
          <th key={c.month} className="num">
            {monthLabel(c)}
          </th>
        ))}
      </tr>
    </thead>
  );
  const land = bs.landReference;

  return (
    <>
      <div className="card" style={{ marginTop: 12 }}>
        <header>
          <span className="lvl">月次BS</span>
          <strong>
            {bs.label} · {year}年
          </strong>
        </header>
        <p className="meta" style={{ marginTop: 8 }}>
          事業の口座だけの現金です（家計は入れません）。物件は簿価（買値−償却）。計算は円、表示は万円。
        </p>
        <div className="mq-cashflow-scroll" style={{ marginTop: 10 }}>
          <table className="mq-table">
            {head("項目")}
            <tbody>
              {BS_ASSET_LINES.map(lineRow)}
              {totalRow("資産合計", (c) => c.totalAssets)}
              {BS_LIAB_LINES.map(lineRow)}
              {totalRow("負債合計", (c) => c.totalLiabilities)}
              {BS_EQUITY_LINES.map(lineRow)}
              {totalRow("自己資本", (c) => c.totalEquity)}
              <tr>
                <td>差（資産 − 負債 − 自己資本）</td>
                {cols.map((c) => (
                  <td
                    key={c.month}
                    className="num"
                    style={c.diff !== 0 ? { color: "var(--high)" } : undefined}
                  >
                    {yenText(c.diff)}
                  </td>
                ))}
              </tr>
            </tbody>
          </table>
        </div>
        <p className="meta" style={{ marginTop: 10 }}>
          時価の参考（路線価の積算・合計には足さない）:{" "}
          {land.known.length
            ? land.known.map((k) => `${k.label} ${man(k.yen)}（${k.year}）`).join("、")
            : "まだ登録がありません"}
          {land.missing.length
            ? `。足りない物件: ${land.missing.join("、")}（路線価と土地面積）`
            : ""}
        </p>
      </div>

      <div className="card" style={{ marginTop: 12 }}>
        <header>
          <span className="lvl">その月のもうけ</span>
          <strong>PQ − VQ − F = G</strong>
        </header>
        <div className="mq-cashflow-scroll" style={{ marginTop: 10 }}>
          <table className="mq-table">
            {head("項目")}
            <tbody>
              {PL_ROWS.map((r) => (
                <tr key={r.key}>
                  <td>{r.bold ? <strong>{r.label}</strong> : r.label}</td>
                  {cols.map((c) => (
                    <td key={c.month} className="num" title={yenText(c.pl[r.key])}>
                      {man(c.pl[r.key])}
                    </td>
                  ))}
                </tr>
              ))}
              <tr>
                <td>元金の返済（F に入れない）</td>
                {cols.map((c) => (
                  <td key={c.month} className="num" title={yenText(c.principalPaid)}>
                    {man(c.principalPaid)}
                  </td>
                ))}
              </tr>
            </tbody>
          </table>
        </div>
      </div>

      <div className="card" style={{ marginTop: 12 }}>
        <header>
          <span className="lvl">推定</span>
          <strong>どこが推定か・何があれば実数になるか</strong>
        </header>
        {cols.map((c) => (
          <details key={c.month} style={{ marginTop: 8 }} open={c === cols[cols.length - 1]}>
            <summary>
              {monthLabel(c)}: 推定は
              {c.estimated.length
                ? `「${c.estimated.map((k) => BS_LINE_LABELS[k]).join("」「")}」`
                : "ありません"}
              {c.notes.length ? ` → 要る物: ${[...new Set(c.notes.map((n) => n.need))].join("、")}` : ""}
            </summary>
            <ul className="meta" style={{ marginTop: 4, paddingLeft: 18 }}>
              {c.notes.map((n, i) => (
                <li key={i}>
                  {n.fields.length ? `${n.fields.map((k) => BS_LINE_LABELS[k]).join("・")}: ` : ""}
                  {n.why} → 要る物: {n.need}
                </li>
              ))}
            </ul>
          </details>
        ))}
      </div>
    </>
  );
}
