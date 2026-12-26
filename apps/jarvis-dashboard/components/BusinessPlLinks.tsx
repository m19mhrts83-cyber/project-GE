import { BUSINESS_PL_LINKS } from "@/lib/businessPlLinks";

/** KURASHIFT の損益・貸借の画面へのリンク列 */
export default function BusinessPlLinks() {
  return (
    <nav className="folder-links" aria-label="損益と貸借（KURASHIFT）">
      {BUSINESS_PL_LINKS.map((l) => (
        <a key={l.url} href={l.url} className="folder-link">
          {l.label}
        </a>
      ))}
    </nav>
  );
}
