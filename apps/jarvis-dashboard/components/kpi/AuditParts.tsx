/** 監査の表示（本人の役だけに出す。出すかどうかは呼ぶ側が loadAuditForViewer で決める） */
import { auditCounts, auditQuery, RULE_LABEL, SAMPLE_MARK, type AuditData } from "@/lib/kpiAudit";

const FMT = new Intl.DateTimeFormat("ja-JP", { timeZone: "Asia/Tokyo", month: "numeric", day: "numeric", hour: "2-digit", minute: "2-digit" });
const when = (v: string | null) => (v && Number.isFinite(Date.parse(v)) ? FMT.format(Date.parse(v)) : "読めた記録なし");

export function AuditLine({ data, variant }: { data: AuditData | null; variant?: string }) {
  // どの記録元も読めた時刻が無い時は、0件ではなく未取得
  const c = data ? auditCounts(data) : null;
  return (
    <p className="kb-quiet">
      {data?.sample ? <strong>【{SAMPLE_MARK}】</strong> : null}
      監査: {c?.lastReadAt ? `疑い ${c.suspect}件・判定不能 ${c.unknown}件・最後に読めた時刻 ${when(c.lastReadAt)}${data?.sample ? "（架空の時刻）" : ""}${c.down.length ? `・収集停止 ${c.down.join("、")}` : ""}` : `未取得（0件という意味ではありません）${c?.down.length ? `・収集停止 ${c.down.join("、")}` : ""}`}
      {"　"}
      <a href={`/kpi/audit${auditQuery(variant)}`}>監査の画面を開く</a>
    </p>
  );
}

export function AuditView({ data }: { data: AuditData | null }) {
  const down = data ? auditCounts(data).down : [];
  if (!data || !auditCounts(data).lastReadAt)
    return (
      <p className="kb-empty">
        監査の記録は未取得です（疑いが0件という意味ではありません）{down.length ? `・収集停止 ${down.join("、")}` : ""}
      </p>
    );
  const open = data.findings.filter((f) => f.verdict !== "正常");
  const c = auditCounts(data);
  return (
    <>
      {data.sample ? (
        <p className="kb-conclusion">
          <strong>【{SAMPLE_MARK}】</strong>
        </p>
      ) : null}
      <p className="kb-conclusion">
        疑い {c.suspect}件・判定不能 {c.unknown}件{c.down.length ? `・収集停止 ${c.down.length}件` : ""}
      </p>
      <section className="kb-list" aria-label="確認が要る操作">
        <h2>
          確認が要る操作<small>判定不能は、違反ではなく記録が足りない物です</small>
        </h2>
        {open.length ? (
          <table className="kb-tok-table">
            <thead>
              <tr>
                <th>事象</th>
                <th>判定</th>
                <th>根拠（元の記録）</th>
                <th>担当</th>
                <th>対応状況</th>
              </tr>
            </thead>
            <tbody>
              {open.map((f) => (
                <tr key={`${f.id}/${f.rule}`}>
                  <td>
                    {RULE_LABEL[f.rule] ?? f.rule}
                    <small>{f.id}</small>
                  </td>
                  <td>{f.verdict}</td>
                  <td>
                    {f.evidence.map((e) => (
                      <small key={e.key}>{e.href?.startsWith("https://") ? <a href={e.href}>{e.key}</a> : e.key}</small>
                    ))}
                  </td>
                  <td>{f.owner ?? "未定"}</td>
                  <td>{f.status ?? "未対応"}</td>
                </tr>
              ))}
            </tbody>
          </table>
        ) : (
          <p className="kb-empty">読めた記録の中では、確認が要る操作はありません</p>
        )}
      </section>
      <section className="kb-list" aria-label="記録元">
        <h2>記録元ごとの計測率</h2>
        <table className="kb-tok-table">
          <thead>
            <tr>
              <th>記録元</th>
              <th>状態</th>
              <th>計測率</th>
              <th>最後に読めた時刻</th>
            </tr>
          </thead>
          <tbody>
            {data.sources.map((s) => (
              <tr key={s.source}>
                <td>{s.source}</td>
                <td>{s.ok ? "読めた" : "収集停止"}</td>
                <td>{s.total && s.judged != null ? `${Math.round((s.judged / s.total) * 100)}%（${s.judged}/${s.total}）` : "未計測"}</td>
                <td>{when(s.last_read_at)}{data.sample && s.last_read_at ? "（架空の時刻）" : ""}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </section>
    </>
  );
}
