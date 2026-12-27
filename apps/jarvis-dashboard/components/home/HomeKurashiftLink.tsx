import { KURASHIFT_URL } from "@/lib/nav";
import { fetchKurashift, kurashiftHref, type ReSummary, type StarRow } from "@/lib/kurashiftSummary";

/**
 * ホームの大家業カード（アイテム652）。数・最新1件・上位5件の星取を1行ずつ。
 * 行を押すと KURASHIFT の物件ページ（deals?deal=id）、「全部の物件」は KURASHIFT の星取表。
 * 読むのはサーバー側だけ（lib/kurashiftSummary.ts）。Jarvis は判定も書き込みも持たない。
 */
const MARK_COLOR: Record<string, string> = { ok: "var(--accent)", check: "var(--high)", pass: "var(--muted)", todo: "var(--muted)" };

function Row({ row }: { row: StarRow }) {
  return (
    <li style={{ listStyle: "none", borderTop: "1px solid var(--line)" }}>
      <a href={row.href} target="_blank" rel="noopener noreferrer" style={{ display: "block", padding: "8px 0", minHeight: 44 }}>
        <strong style={{ display: "block", overflowWrap: "anywhere" }}>{row.title}</strong>
        <span style={{ display: "flex", flexWrap: "wrap", gap: "2px 10px", fontSize: "0.8rem" }}>
          {row.cells.map((c) => (
            <span key={c.key} title={c.reason || c.text} style={{ whiteSpace: "nowrap" }}>
              {c.label}
              <b style={{ color: MARK_COLOR[c.mark], marginLeft: 3 }}>{c.text}</b>
            </span>
          ))}
        </span>
      </a>
    </li>
  );
}

export default async function HomeKurashiftLink() {
  const res = await fetchKurashift<ReSummary>();
  const all = kurashiftHref(res.ok ? res.data.allPath : "/realestate/hoshitori");
  return (
    <article className="card" style={{ marginBottom: 16 }}>
      <header>
        <span className="lvl">大家業</span>
        <strong>物件の進み具合（KURASHIFT）</strong>
      </header>
      {res.ok ? (
        <>
          <p className="sum" style={{ margin: "6px 0 8px" }}>
            進行中 {res.data.counts.active}・判断待ち {res.data.counts.waiting}・期限超過 {res.data.counts.overdue}
          </p>
          {res.data.latest ? (
            <p className="meta" style={{ margin: "0 0 8px" }}>
              最新: <a href={res.data.latest.href} target="_blank" rel="noopener noreferrer">{res.data.latest.title}</a>（{res.data.latest.current}）
            </p>
          ) : null}
          {res.data.top.length ? (
            <ul style={{ margin: "0 0 10px", padding: 0 }}>
              {res.data.top.map((r) => (
                <Row key={r.id} row={r} />
              ))}
            </ul>
          ) : (
            <p className="meta">進行中の物件は0件です。</p>
          )}
        </>
      ) : (
        <p className="sum" style={{ margin: "6px 0 12px" }}>
          物件の要約を読めませんでした（0件ではありません）: {res.error}
        </p>
      )}
      <div style={{ display: "flex", flexWrap: "wrap", gap: 8 }}>
        <a className="btn primary" href={all} target="_blank" rel="noopener noreferrer">
          全部の物件 ↗
        </a>
        <a className="btn" href={KURASHIFT_URL} target="_blank" rel="noopener noreferrer">
          KURASHIFT を開く ↗
        </a>
      </div>
    </article>
  );
}
