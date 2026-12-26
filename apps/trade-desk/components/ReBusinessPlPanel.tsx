import type {
  ReBsColumn,
  ReBusinessPlModel,
  RePlColumn,
  SourcedAmount,
} from "@/lib/reBusinessPlTypes";
import { fmtMqMan } from "@/lib/mqUnits";

function fmtAmt(a: SourcedAmount): string {
  if (a.man == null || !Number.isFinite(a.man)) return "—";
  return fmtMqMan(a.man);
}

function fmtPct(r: number | null): string {
  if (r == null || !Number.isFinite(r)) return "—";
  return `${(r * 100).toFixed(1)}%`;
}

function fmtYears(r: number | null): string {
  if (r == null || !Number.isFinite(r)) return "—";
  return `${r.toFixed(1)}年`;
}

const PL_ROWS: { key: keyof RePlColumn; label: string; bold?: boolean }[] = [
  { key: "rentIncome", label: "不動産収入" },
  { key: "expenseExDep", label: "経費（減価償却除く）", bold: true },
  { key: "expenseManagement", label: "　外注管理費" },
  { key: "expenseTaxPublic", label: "　租税公課" },
  { key: "expenseRepair", label: "　修繕費用" },
  { key: "expenseOther", label: "　他" },
  { key: "depreciation", label: "減価償却費", bold: true },
  { key: "depreciationBuilding", label: "　建物" },
  { key: "depreciationEquipment", label: "　付属設備" },
  { key: "interest", label: "支払利息" },
  { key: "pretaxProfit", label: "税前利益", bold: true },
  { key: "tax", label: "税金" },
  { key: "afterTaxProfit", label: "税後利益", bold: true },
  { key: "taxPaid", label: "税金支払" },
  { key: "principalRepay", label: "元金返済" },
  { key: "cashFlow", label: "キャッシュフロー", bold: true },
];

const BS_ROWS: { key: keyof ReBsColumn; label: string; bold?: boolean }[] = [
  { key: "cash", label: "現預金" },
  { key: "receivables", label: "未収入金" },
  { key: "currentAssets", label: "流動資産", bold: true },
  { key: "building", label: "建物" },
  { key: "equipment", label: "付属設備" },
  { key: "land", label: "土地" },
  { key: "investments", label: "投資・法人への貸し" },
  { key: "fixedAssets", label: "固定資産", bold: true },
  { key: "totalAssets", label: "資産合計", bold: true },
  { key: "stLoan", label: "1年内返済" },
  { key: "payables", label: "未払金" },
  { key: "currentLiab", label: "流動負債", bold: true },
  { key: "ltLoan", label: "長期借入金" },
  { key: "deposits", label: "預敷金" },
  { key: "officerLoan", label: "役員借入（別掲）" },
  { key: "fixedLiab", label: "固定負債", bold: true },
  { key: "totalLiab", label: "負債合計", bold: true },
  { key: "capital", label: "資本金" },
  { key: "retained", label: "利益剰余金" },
  { key: "equity", label: "純資産", bold: true },
  { key: "totalLiabEquity", label: "負債・純資産合計", bold: true },
];

function isSourced(v: unknown): v is SourcedAmount {
  return (
    !!v &&
    typeof v === "object" &&
    "man" in (v as object) &&
    "source" in (v as object)
  );
}

export default function ReBusinessPlPanel({
  model,
}: {
  model: ReBusinessPlModel;
}) {
  const plCols = [...model.columns, model.totalPl];
  const bsCols = [...model.bsColumns, model.totalBs];

  return (
    <div className="re-pl-root" style={{ marginTop: 12 }}>
      <div className="card">
        <header>
          <span className="lvl">事業評価</span>
          <strong>
            不動産事業 BS・PL · {model.year}年（税率{" "}
            {(model.taxRate * 100).toFixed(0)}%）
          </strong>
        </header>
        <p className="meta" style={{ marginTop: 8 }}>
          ファイナンス戦略ゼミの行立て。単位は万円。MQ会計・資金繰り・家計BSとは役割が違います。
        </p>
        <ul className="meta" style={{ marginTop: 6, paddingLeft: 18 }}>
          {model.notes.map((n) => (
            <li key={n}>{n}</li>
          ))}
        </ul>
      </div>

      <div className="card" style={{ marginTop: 12, overflowX: "auto" }}>
        <header>
          <span className="lvl">PL → CF</span>
          <strong>損益とキャッシュフロー橋渡し</strong>
        </header>
        <table className="data" style={{ marginTop: 10, minWidth: 640 }}>
          <thead>
            <tr>
              <th>項目</th>
              {plCols.map((c) => (
                <th key={c.propertyId} style={{ textAlign: "right" }}>
                  {c.label}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {PL_ROWS.map((row) => (
              <tr key={row.key}>
                <td style={row.bold ? { fontWeight: 600 } : undefined}>
                  {row.label}
                </td>
                {plCols.map((c) => {
                  const cell = c[row.key];
                  return (
                    <td
                      key={c.propertyId}
                      style={{
                        textAlign: "right",
                        fontWeight: row.bold ? 600 : undefined,
                      }}
                    >
                      {isSourced(cell) ? fmtAmt(cell) : "—"}
                    </td>
                  );
                })}
              </tr>
            ))}
          </tbody>
        </table>
      </div>

      <div className="card" style={{ marginTop: 12, overflowX: "auto" }}>
        <header>
          <span className="lvl">BS</span>
          <strong>貸借対照表（期末・簿価ベース）</strong>
        </header>
        <table className="data" style={{ marginTop: 10, minWidth: 640 }}>
          <thead>
            <tr>
              <th>項目</th>
              {bsCols.map((c) => (
                <th key={c.propertyId} style={{ textAlign: "right" }}>
                  {c.label}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {BS_ROWS.map((row) => (
              <tr key={row.key}>
                <td style={row.bold ? { fontWeight: 600 } : undefined}>
                  {row.label}
                </td>
                {bsCols.map((c) => {
                  const cell = c[row.key];
                  return (
                    <td
                      key={c.propertyId}
                      style={{
                        textAlign: "right",
                        fontWeight: row.bold ? 600 : undefined,
                      }}
                    >
                      {isSourced(cell) ? fmtAmt(cell) : "—"}
                    </td>
                  );
                })}
              </tr>
            ))}
            <tr>
              <td>差（資産 − 負債・純資産）</td>
              {bsCols.map((c) => (
                <td key={c.propertyId} style={{ textAlign: "right" }}>
                  {c.diffMan == null
                    ? "—"
                    : `${Math.round(c.diffMan * 10_000).toLocaleString("ja-JP")}円`}
                </td>
              ))}
            </tr>
          </tbody>
        </table>
      </div>

      <div className="card" style={{ marginTop: 12 }}>
        <header>
          <span className="lvl">指標</span>
          <strong>自己資本比率・流動比率・債務償還・ROI</strong>
        </header>
        <div
          style={{
            display: "grid",
            gridTemplateColumns: "repeat(auto-fit,minmax(140px,1fr))",
            gap: 12,
            marginTop: 10,
          }}
        >
          <div>
            <div className="meta">自己資本比率</div>
            <strong>{fmtPct(model.ratios.equityRatio)}</strong>
          </div>
          <div>
            <div className="meta">流動比率</div>
            <strong>{fmtPct(model.ratios.currentRatio)}</strong>
          </div>
          <div>
            <div className="meta">債務償還年数</div>
            <strong>{fmtYears(model.ratios.debtPaybackYears)}</strong>
          </div>
          <div>
            <div className="meta">ROI（CF÷資本金）</div>
            <strong>{fmtPct(model.ratios.roi)}</strong>
          </div>
        </div>
        <p className="meta" style={{ marginTop: 10 }}>
          見方の整理: 事業PLの税後利益と資金繰りCFの差は元本・償却の見え方の差。MQのGは構造評価用でゼミ税前利益の代替ではない。家計BSには事業合計を二重に載せない。
        </p>
      </div>

      {model.corporateOverlay ? (
        <>
          <div className="card" style={{ marginTop: 12 }}>
            <header>
              <span className="lvl">Kneesbee</span>
              <strong>
                整合・KPI
                {model.corporateOverlay.statementLabel
                  ? ` · ${model.corporateOverlay.statementLabel}`
                  : ""}
              </strong>
            </header>
            <div
              style={{
                display: "grid",
                gridTemplateColumns: "repeat(auto-fit,minmax(140px,1fr))",
                gap: 12,
                marginTop: 10,
              }}
            >
              <div>
                <div className="meta">満室賃料（年）</div>
                <strong>
                  {model.corporateOverlay.kpis.fullRentMan != null
                    ? fmtMqMan(model.corporateOverlay.kpis.fullRentMan)
                    : "—"}
                </strong>
              </div>
              <div>
                <div className="meta">簿価債務超過目安</div>
                <strong>
                  {model.corporateOverlay.kpis.bookDebtExcessMan != null
                    ? fmtMqMan(model.corporateOverlay.kpis.bookDebtExcessMan)
                    : "—"}
                </strong>
              </div>
              <div>
                <div className="meta">役員借入</div>
                <strong>
                  {model.corporateOverlay.kpis.officerLoanMan != null
                    ? fmtMqMan(model.corporateOverlay.kpis.officerLoanMan)
                    : "—"}
                </strong>
              </div>
            </div>
            {model.corporateOverlay.kpis.substantiveEquityNote ? (
              <p className="meta" style={{ marginTop: 8 }}>
                {model.corporateOverlay.kpis.substantiveEquityNote}
              </p>
            ) : null}
            {model.corporateOverlay.reconcileNotes ? (
              <p className="meta" style={{ marginTop: 6 }}>
                {model.corporateOverlay.reconcileNotes}
              </p>
            ) : null}
          </div>

          {model.corporateOverlay.plans.length > 0 ? (
            <div className="card" style={{ marginTop: 12, overflowX: "auto" }}>
              <header>
                <span className="lvl">計画</span>
                <strong>事業計画（期次見込）</strong>
              </header>
              <table className="data" style={{ marginTop: 10, minWidth: 480 }}>
                <thead>
                  <tr>
                    <th>期</th>
                    <th style={{ textAlign: "right" }}>売上</th>
                    <th style={{ textAlign: "right" }}>税前</th>
                    <th style={{ textAlign: "right" }}>手残り</th>
                    <th style={{ textAlign: "right" }}>稼働%</th>
                  </tr>
                </thead>
                <tbody>
                  {model.corporateOverlay.plans.map((p) => (
                    <tr
                      key={p.fiscalYear}
                      style={
                        p.fiscalYear === model.year
                          ? { fontWeight: 600 }
                          : undefined
                      }
                    >
                      <td>{p.label || `${p.fiscalYear}年5月期`}</td>
                      <td style={{ textAlign: "right" }}>
                        {p.revenueMan != null ? fmtMqMan(p.revenueMan) : "—"}
                      </td>
                      <td style={{ textAlign: "right" }}>
                        {p.pretaxMan != null ? fmtMqMan(p.pretaxMan) : "—"}
                      </td>
                      <td style={{ textAlign: "right" }}>
                        {p.cashFlowMan != null ? fmtMqMan(p.cashFlowMan) : "—"}
                      </td>
                      <td style={{ textAlign: "right" }}>
                        {p.occupancyPct != null
                          ? `${Number(p.occupancyPct).toFixed(1)}%`
                          : "—"}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          ) : null}

          {model.corporateOverlay.glAccountTop.length > 0 ? (
            <div className="card" style={{ marginTop: 12, overflowX: "auto" }}>
              <header>
                <span className="lvl">明細</span>
                <strong>総勘定元帳 · 科目別（件数上位）</strong>
              </header>
              <table className="data" style={{ marginTop: 10, minWidth: 420 }}>
                <thead>
                  <tr>
                    <th>科目</th>
                    <th style={{ textAlign: "right" }}>件数</th>
                    <th style={{ textAlign: "right" }}>純額（万円）</th>
                  </tr>
                </thead>
                <tbody>
                  {model.corporateOverlay.glAccountTop.map((g) => (
                    <tr key={g.account}>
                      <td>{g.account}</td>
                      <td style={{ textAlign: "right" }}>{g.count}</td>
                      <td style={{ textAlign: "right" }}>
                        {g.netMan != null ? fmtMqMan(g.netMan) : "—"}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
              <p className="meta" style={{ marginTop: 8 }}>
                元帳は MyKomon 取込（kurashift_re_gl_lines）。科目突合・割り切り検証用。
              </p>
            </div>
          ) : null}
        </>
      ) : null}
    </div>
  );
}
