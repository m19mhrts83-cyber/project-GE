import { createServiceClient } from "@/lib/supabase/admin";
import { statusLabel, summarizeRecordHealth, type IntegrityRow } from "@/lib/recordHealth";

/**
 * 記録の健康（ホーム）。毎朝 7:10 の見張り（scripts/jarvis_record_health_watch.py）が
 * integrity_checks に残した結果を出す。2日続けて欠けた項目は赤。既知の欠け（status=known・本人が
 * 直さないと決めた物）は灰色で別に出し、欠けの数に入れない。ここでは何も直さない。
 */
function lvl(status: string): string {
  return status === "escalated" ? "level-attention" : status === "miss" ? "level-warn" : "level-ok";
}

export default async function HomeRecordHealthBand() {
  const sb = createServiceClient();
  if (!sb) return null;
  const since = new Date(Date.now() - 10 * 86400_000).toISOString().slice(0, 10);
  const { data, error } = await sb
    .from("integrity_checks")
    .select("check_date,check_group,check_name,status,detail,metrics,owner_bot,auto_fixed,fixed_at")
    .gte("check_date", since)
    .order("check_date", { ascending: false })
    .limit(500);
  if (error) {
    return (
      <article className="card level-warn" style={{ marginBottom: 16 }}>
        <header>
          <span className="lvl">読めない</span>
          <strong>記録の健康</strong>
        </header>
        <p className="sub">integrity_checks を読めませんでした。</p>
      </article>
    );
  }
  const h = summarizeRecordHealth((data || []) as IntegrityRow[]);
  if (!h.checkDate) {
    return (
      <article className="card" style={{ marginBottom: 16 }}>
        <header>
          <strong>記録の健康</strong>
        </header>
        <p className="empty">まだ見張りの記録がありません（毎朝 7:10）。</p>
      </article>
    );
  }
  const worst = h.escalated ? "escalated" : h.problems.length ? "miss" : "ok";
  return (
    <article className={`card ${lvl(worst)}`} style={{ marginBottom: 16 }}>
      <header>
        <span className="lvl">{h.problems.length ? `欠け ${h.problems.length}` : "OK"}</span>
        <strong>記録の健康</strong>
        <span className="meta">
          {h.checkDate} の見張り{h.target ? `（対象 ${h.target}）` : ""}
        </span>
      </header>

      {h.problems.length ? (
        <ul className="openchat-group-lines">
          {h.problems.map((r) => (
            <li key={r.check_name} style={r.status === "escalated" ? { color: "var(--high)", fontWeight: 700 } : undefined}>
              {statusLabel(r.status)}：{r.check_name} — {r.detail || ""}
              {r.owner_bot ? `（担当 ${r.owner_bot}）` : ""}
            </li>
          ))}
        </ul>
      ) : (
        <p className="sub">欠けなし。</p>
      )}
      {h.known.length ? (
        <ul className="openchat-group-lines" style={{ color: "var(--muted)" }}>
          {h.known.map((r) => (
            <li key={r.check_name}>
              {statusLabel(r.status)}：{r.check_name} — {r.detail || ""}
            </li>
          ))}
        </ul>
      ) : null}

      <p className="sub" style={{ marginTop: 8 }}>
        判断ログ（前日）：{h.day.length ? h.day.map(([k, v]) => `${k} ${v}`).join("・") : "0 件"}
      </p>
      <p className="sub">
        判断ログ（7日）：{h.week.length ? h.week.map(([k, v]) => `${k} ${v}`).join("・") : "0 件"}
      </p>
      {h.zero.length ? <p className="sub">0 件の入口：{h.zero.join("・")}</p> : null}
      <p className="sub">
        アイテムの答えの未記録：{h.unrecorded ?? "—"} 件
        {h.autoInserted ? `（見張りが自動で取り込み ${h.autoInserted} 件）` : ""}
      </p>
      {h.diary.length ? (
        <p className="sub">
          日記：
          {h.diary.map((d) => `${d.date} Mac ${statusLabel(d.mac)}／Drive ${statusLabel(d.drive)}`).join("　")}
        </p>
      ) : (
        <p className="sub">日記：前日の受け渡しなし</p>
      )}
      {h.diaryMatch ? <p className="sub">日記の中身：{h.diaryMatch}</p> : null}
      {h.diaryWeek ? <p className="sub">日記の7日：{h.diaryWeek}</p> : null}
    </article>
  );
}
