import { BUSINESS_PL_LINKS, kurashiftAsOf } from "@/lib/businessPlLinks";

/** KURASHIFT の損益・貸借の画面へのリンク列。refresh＝sync_meta mq_monthly_refresh の値 */
export default function BusinessPlLinks({ refresh }: { refresh: string | null | undefined }) {
  return (
    <nav className="folder-links" aria-label="損益と貸借（KURASHIFT）">
      {BUSINESS_PL_LINKS.map((l) => (
        <a key={l.url} href={l.url} className="folder-link">
          {l.label}
        </a>
      ))}
      <span className="meta">{kurashiftAsOf(refresh)}</span>
    </nav>
  );
}
