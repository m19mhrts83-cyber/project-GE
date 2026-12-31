import Link from "next/link";
import Shell from "@/components/Shell";
import { CHANNEL_LABEL, clip, cleanBody, jstStamp } from "@/lib/commHistory";
import { loadPartySummaries } from "@/lib/commHistoryServer";
import { MatterLinks, PartnerChips } from "@/components/PartnerStatus";
import { matterText } from "@/lib/partnerMatters";
import { boardCounts, boardFor, loadPartnerBoard, offList } from "@/lib/partnerMattersServer";

export const dynamic = "force-dynamic";
export const metadata = { title: "パートナーのやり取り｜Jarvis" };

export default async function PartnersPage() {
  const [r, board] = await Promise.all([loadPartySummaries({ perParty: 3 }), loadPartnerBoard()]);
  const n = boardCounts(board);
  const off = r.ok ? offList(board, r.parties) : { unread: 0, matters: [] };
  return (
    <Shell active="/partners">
      <h1>パートナーのやり取り</h1>
      <p className="sub">
        コミュニケーション台帳から、相手ごとの直近のやり取りを最後にやり取りした順に並べています。メール・Chatwork・LINE をまとめて見られます。
        返信は判断デスクで声で頼むと、ここと同じ履歴を踏まえた下書きが作られます。
      </p>
      <p className="partner-chips">
        <span className={`partner-chip ${board.unread?.length ? "attention" : "none"}`}>
          {board.unread ? `未返信 ${board.unread.length}件` : "未返信を読めません"}
        </span>
        <span className={`partner-chip ${n.stalled ? "attention" : "none"}`}>
          {board.mattersOk ? `止まり ${n.stalled}件（追っている用件 ${n.open}件）` : "用件を読めません"}
        </span>
      </p>
      {off.unread ? <p className="meta">このほか、下の一覧の相手に結びつかない未返信が {off.unread}件あります（判断デスクで見られます）。</p> : null}
      {off.matters.map((m) => (
        <p key={m.id} className="meta">
          一覧に無い相手の用件: {m.label}（{matterText(m)}） <MatterLinks m={m} />
        </p>
      ))}
      {!r.ok ? <p className="empty">読み込みに失敗: {r.error}</p> : null}
      {r.ok && r.parties.length === 0 ? <p className="empty">台帳にやり取りがまだありません。</p> : null}
      {r.ok ? (
        <div className="watch-grid">
          {r.parties.map((p) => {
            const st = boardFor(board, p.name, p.latestAt);
            const linked = st.matters.filter((m) => m.todoist.length || m.orca.length);
            return (
            <div key={p.name} className="card watch-card">
              <Link href={`/partners/${encodeURIComponent(p.name)}`} className="watch-card-main">
              <header>
                <strong title={p.folder}>{p.name}</strong>
                <span className="meta">
                  最終 {jstStamp(p.latestAt).slice(5, 10)}・30日で{p.last30}件
                </span>
              </header>
              <PartnerChips s={st} />
              {p.latest.map((it) => (
                <p key={it.id} className="sum">
                  <span className="meta">
                    {jstStamp(it.occurred_at).slice(5, 10)} {CHANNEL_LABEL[it.channel] || it.channel}{" "}
                    {it.direction === "outbound" ? "自分→" : "←相手"}
                  </span>{" "}
                  {clip(cleanBody(it.summary || it.subject || "").replace(/\s+/g, " "), 70)}
                </p>
              ))}
              </Link>
              {linked.length ? (
                <p className="watch-todoist partner-links">
                  {linked.map((m) => (
                    <MatterLinks key={m.id} m={m} />
                  ))}
                </p>
              ) : null}
            </div>
            );
          })}
        </div>
      ) : null}
    </Shell>
  );
}
