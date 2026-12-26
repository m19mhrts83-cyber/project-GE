import Shell from "@/components/Shell";
import { createServiceClient } from "@/lib/supabase/admin";
import { formatJstMmDdHm } from "@/lib/formatJst";
import {
  KIND_LABEL,
  SEVERITY_LABEL,
  SEVERITY_MARK,
  STATUS_LABEL,
  countsText,
  lightSummaryText,
  sortFindings,
  unconfirmedText,
  type SecurityRunRow,
} from "@/lib/appSecurity319";

export const dynamic = "force-dynamic";
export const metadata = { title: "319 アプリ安全点検｜Jarvis" };

async function load() {
  const sb = createServiceClient();
  if (!sb) return null;
  const runs = await sb
    .from("app_security_319_runs")
    .select("run_id,ran_at,kind,target,status,findings_total,high,mid,low,findings,unconfirmed,weekly,head_line")
    .order("ran_at", { ascending: false })
    .limit(30);
  return { error: runs.error?.message || null, rows: (runs.data || []) as SecurityRunRow[] };
}

export default async function AppSecurity319Page() {
  const d = await load();
  if (!d) {
    return (
      <Shell active="/agent-team">
        <h1>319 アプリ安全点検</h1>
        <p className="empty">Supabase が未設定のため読めません。</p>
      </Shell>
    );
  }
  const latestDeep = d.rows.find((r) => r.kind === "deep");
  const latestLight = d.rows.find((r) => r.kind === "light");
  const latest = d.rows[0];
  const items = sortFindings(latestDeep?.findings);
  return (
    <Shell active="/agent-team">
      <p className="meta">
        <a href="/agent-team/319">← 319 アプリ安全点検係</a>
      </p>
      <h1>319 アプリ安全点検</h1>
      <p className="sub">
        頼まれた時の深い点検の記録です（読むだけ・直しは別の作業）。軽い点検は毎週月曜の週次点検がしています。
        ここには件数・種類・場所・重さだけを出します（鍵の値や本文は出しません）。直す／見送る／次回また は判断ログに残します。
      </p>
      {d.error ? <p className="empty">読み込みに失敗: {d.error}</p> : null}

      {!latest ? (
        <p className="empty">まだ記録がありません（最初の記録は次に深い点検を頼まれた時）。</p>
      ) : (
        <>
          {latestDeep ? (
            <section className="card" style={{ padding: "12px 14px", margin: "12px 0" }}>
              <div style={{ fontSize: 15 }}>
                <strong>{STATUS_LABEL[latestDeep.status] || latestDeep.status}</strong>　{countsText(latestDeep)}
              </div>
              <div className="sub" style={{ fontSize: 13 }}>
                最新の深い点検 {formatJstMmDdHm(latestDeep.ran_at)}（{latestDeep.target}）
                {unconfirmedText(latestDeep) ? `・${unconfirmedText(latestDeep)}` : ""}
              </div>
            </section>
          ) : (
            <p className="empty">深い点検の記録はまだありません。</p>
          )}

          {latestLight ? (
            <section className="card" style={{ padding: "10px 14px", margin: "0 0 12px" }}>
              <div style={{ fontSize: 14 }}>
                最新の軽い点検（週次の結果）　{STATUS_LABEL[latestLight.status] || latestLight.status}　
                {lightSummaryText(latestLight)}
              </div>
              <div className="sub" style={{ fontSize: 13 }}>
                {formatJstMmDdHm(latestLight.ran_at)}
                {unconfirmedText(latestLight) ? `・${unconfirmedText(latestLight)}` : ""}
              </div>
            </section>
          ) : null}

          {items.length ? (
            <div style={{ overflowX: "auto", border: "1px solid var(--line)", borderRadius: 10, marginBottom: 12 }}>
              <table className="prop-event-table">
                <thead>
                  <tr>
                    <th>重さ</th>
                    <th>種類</th>
                    <th>場所</th>
                    <th>番号</th>
                  </tr>
                </thead>
                <tbody>
                  {items.map((it) => (
                    <tr key={it.id}>
                      <td style={{ whiteSpace: "nowrap" }}>
                        {SEVERITY_MARK[it.severity]} {SEVERITY_LABEL[it.severity]}
                      </td>
                      <td style={{ whiteSpace: "nowrap" }}>{it.category}</td>
                      <td style={{ wordBreak: "break-all" }}>
                        <code>{it.location}</code>
                      </td>
                      <td>{it.id}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          ) : null}

          <details className="card" style={{ padding: "4px 14px" }}>
            <summary style={{ cursor: "pointer", padding: "10px 0", minHeight: 44 }}>これまでの点検（{d.rows.length}回）</summary>
            <table className="prop-event-table">
              <thead>
                <tr>
                  <th>日時</th>
                  <th>種別</th>
                  <th>結果</th>
                  <th>件数</th>
                </tr>
              </thead>
              <tbody>
                {d.rows.map((r) => (
                  <tr key={r.run_id}>
                    <td style={{ whiteSpace: "nowrap" }}>{formatJstMmDdHm(r.ran_at)}</td>
                    <td>{KIND_LABEL[r.kind] || r.kind}</td>
                    <td style={{ whiteSpace: "nowrap" }}>{STATUS_LABEL[r.status] || r.status}</td>
                    <td>
                      {countsText(r)}
                      {unconfirmedText(r) ? `／${unconfirmedText(r)}` : ""}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </details>
        </>
      )}
      <p className="meta">データ元: Supabase app_security_319_runs（scripts/jarvis_app_security_319.py run・手動のみ）</p>
    </Shell>
  );
}
