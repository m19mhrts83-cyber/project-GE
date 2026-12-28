import type { StarRow } from "@/lib/hoshitoriSummary";

/** 星取1行（資料請求→運営相談→内見→指値・買付→融資）。○は出来事と控えがある時だけ。 */
export default function HoshitoriRow({ row }: { row: StarRow | null }) {
  if (!row) return <p className="meta">星取: この物件の記録はまだありません</p>;
  return (
    <div>
      <ul className="hs-row" aria-label="星取">
        {row.cells.map((c) => (
          <li key={c.key} title={c.reason || c.text}>
            {c.label} <span className={`hs-row-${c.mark}`}>{c.text}</span>
          </li>
        ))}
      </ul>
      {row.passed ? null : (
        <p className="mv-line">
          担当 {row.next.owner}・次の一手 {row.next.text}・
          <span className={row.next.due ? undefined : "mv-red"}>{row.next.due ? `期限 ${row.next.due}` : "期限なし"}</span>
        </p>
      )}
      <a className="meta" href="/realestate/hoshitori">
        全部の物件の星取 →
      </a>
    </div>
  );
}
