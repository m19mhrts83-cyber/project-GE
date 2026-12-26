import Shell from "@/components/Shell";
import { createServiceClient } from "@/lib/supabase/admin";
import { formatJstMmDdHm } from "@/lib/formatJst";
import {
  PRIORITY_LABEL,
  PRIORITY_MARK,
  RULE_TEXT,
  STATUS_LABEL,
  TRIGGER_LABEL,
  countsText,
  displayName,
  reasonText,
  sortItems,
  type StallRunRow,
} from "@/lib/dealStall113";

export const dynamic = "force-dynamic";
export const metadata = { title: "113 停滞の見回り｜Jarvis" };

const DEALS_UI = "https://jarvis-trade-desk.vercel.app/realestate/deals";

async function load() {
  const sb = createServiceClient();
  if (!sb) return null;
  const runs = await sb
    .from("deal_stall_113_runs")
    .select("run_id,ran_at,day,trigger,status,targets,stalled,high,mid,low,due,viewing_overdue,no_date,items,failures,head_line")
    .order("ran_at", { ascending: false })
    .limit(30);
  const rows = (runs.data || []) as StallRunRow[];
  const ids = [...new Set((rows[0]?.items || []).map((i) => i.deal_id).filter((x): x is string => !!x))];
  const titles = new Map<string, string>();
  if (ids.length) {
    const t = await sb.from("kurashift_re_deals").select("id,title").in("id", ids);
    for (const d of t.data || []) titles.set(String(d.id), String(d.title || ""));
  }
  return { error: runs.error?.message || null, rows, titles };
}

export default async function DealStall113Page() {
  const d = await load();
  if (!d) {
    return (
      <Shell active="/agent-team">
        <h1>113 停滞の見回り</h1>
        <p className="empty">Supabase が未設定のため読めません。</p>
      </Shell>
    );
  }
  const latest = d.rows[0];
  const items = sortItems(latest?.items);
  return (
    <Shell active="/agent-team">
      <p className="meta">
        <a href="/agent-team/113">← 113 物件買進め確認係</a>
      </p>
      <h1>113 停滞の見回り</h1>
      <p className="sub">
        KURASHIFT の買い進め中の案件から、止まっている物を数えた記録です（AI は使いません）。月曜朝の #deal-active「どうしますか？」カードの回に1回書きます。
        優先度: {RULE_TEXT}。
      </p>
      {d.error ? <p className="empty">読み込みに失敗: {d.error}</p> : null}

      {!latest ? (
        <p className="empty">まだ記録がありません（最初の記録は次の月曜カードの回）。</p>
      ) : (
        <>
          <section className="card" style={{ padding: "12px 14px", margin: "12px 0" }}>
            <div style={{ fontSize: 15 }}>
              <strong>{STATUS_LABEL[latest.status] || latest.status}</strong>　{countsText(latest)}
            </div>
            <div className="sub" style={{ fontSize: 13 }}>
              最新 {formatJstMmDdHm(latest.ran_at)}（{TRIGGER_LABEL[latest.trigger] || latest.trigger}）
              {latest.viewing_overdue ? `・内見日超過 ${latest.viewing_overdue}` : ""}
              {latest.no_date ? `・動いた日が出せない ${latest.no_date}` : ""}
              {latest.failures?.length ? `・失敗 ${latest.failures.join("、")}` : ""}
            </div>
          </section>

          {items.length ? (
            <div style={{ overflowX: "auto", border: "1px solid var(--line)", borderRadius: 10, marginBottom: 12 }}>
              <table className="prop-event-table">
                <thead>
                  <tr>
                    <th>優先度</th>
                    <th>案件</th>
                    <th>段階</th>
                    <th>止まっている理由</th>
                    <th>開く</th>
                  </tr>
                </thead>
                <tbody>
                  {items.map((it) => (
                    <tr key={it.ref}>
                      <td style={{ whiteSpace: "nowrap" }}>
                        {it.priority ? `${PRIORITY_MARK[it.priority]} ${PRIORITY_LABEL[it.priority]}` : "—"}
                      </td>
                      <td>{displayName(it, d.titles)}</td>
                      <td style={{ whiteSpace: "nowrap" }}>{it.stage || "—"}</td>
                      <td>{reasonText(it)}</td>
                      <td style={{ whiteSpace: "nowrap" }}>
                        {it.deal_id ? (
                          <a href={`${DEALS_UI}?deal=${encodeURIComponent(it.deal_id)}`} target="_blank" rel="noreferrer">
                            KURASHIFT →
                          </a>
                        ) : (
                          "—"
                        )}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          ) : latest.status !== "failed" ? (
            <p className="empty">最新の回は停滞0件でした。</p>
          ) : null}

          <details className="card" style={{ padding: "4px 14px" }}>
            <summary style={{ cursor: "pointer", padding: "10px 0", minHeight: 44 }}>これまでの見回り（{d.rows.length}回）</summary>
            <table className="prop-event-table">
              <thead>
                <tr>
                  <th>日時</th>
                  <th>きっかけ</th>
                  <th>結果</th>
                  <th>件数</th>
                </tr>
              </thead>
              <tbody>
                {d.rows.map((r) => (
                  <tr key={r.run_id}>
                    <td style={{ whiteSpace: "nowrap" }}>{formatJstMmDdHm(r.ran_at)}</td>
                    <td>{TRIGGER_LABEL[r.trigger] || r.trigger}</td>
                    <td style={{ whiteSpace: "nowrap" }}>{STATUS_LABEL[r.status] || r.status}</td>
                    <td>{countsText(r)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </details>
        </>
      )}
      <p className="meta">データ元: Supabase deal_stall_113_runs（scripts/jarvis_deal_stall_113.py・GHA deal-active-113.yml の月曜の回）</p>
    </Shell>
  );
}
