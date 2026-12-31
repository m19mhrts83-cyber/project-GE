import { matterText, REASON_LABEL, type CompanyStatus, type MatterView } from "@/lib/partnerMatters";

/** 社ごとの状態の札（一覧・詳細で共通） */
export function PartnerChips({ s }: { s: CompanyStatus }) {
  return (
    <p className="partner-chips">
      {s.chips.map((c, i) => (
        <span key={i} className={`partner-chip ${c.tone}`}>
          {c.text}
        </span>
      ))}
    </p>
  );
}

const TODOIST_READ = { open: "未完了", done: "完了済み", unreadable: "状態を読めません" } as const;

export function MatterLinks({ m }: { m: MatterView }) {
  if (!m.todoist.length && !m.orca.length) return null;
  return (
    <span>
      {m.todoist.map((t) => (
        <a key={t.id} href={t.url} target="_blank" rel="noopener noreferrer">
          Todoist（{TODOIST_READ[t.read]}）
        </a>
      ))}
      {m.orca.map((o) => (
        <a key={o.n} href={o.url}>
          Orca {o.n}
        </a>
      ))}
    </span>
  );
}

/** 詳細の「用件」。残り・待ち・期限・次の一手・確かめた根拠・担当のフォローの結果 */
export function MatterList({ s, watchedAt }: { s: CompanyStatus; watchedAt: string | null }) {
  if (!s.matters.length) return null;
  return (
    <section className="card partner-matters">
      <strong>用件 {s.matters.length}件</strong>
      {s.matters.map((m) => (
        <div key={m.id} id={`matter-${m.id.slice(0, 8)}`}>
          <p>
            <strong>{m.label}</strong>
            <br />
            {m.state === "done" || m.state === "unconfirmed" ? m.stateLabel : matterText(m)}
            {m.reasons.length ? `　止まり: ${m.reasons.map((r) => REASON_LABEL[r]).join("・")}` : ""}
          </p>
          {m.next ? <p className="sum">次の一手: {m.next}</p> : null}
          {m.owner ? <p className="meta">担当: {m.owner}</p> : null}
          {m.confirmed ? (
            <p className="meta">
              確かめた日 {m.confirmed.at}・根拠: {m.confirmed.basis}
            </p>
          ) : null}
          {m.lastFollowup ? (
            <p className="meta">
              担当のフォロー {m.lastFollowup.at.slice(0, 10)}: {m.lastFollowup.result}
            </p>
          ) : null}
          <p className="partner-links">
            <MatterLinks m={m} />
          </p>
        </div>
      ))}
      <p className="meta">毎朝の見張りが見た時刻: {watchedAt ? new Date(watchedAt).toLocaleString("ja-JP", { timeZone: "Asia/Tokyo" }) : "未確認"}</p>
    </section>
  );
}
