/**
 * iPhone 幅の2枚目から: 件数とリンクだけ（4者協議の締めの分 C4・アイテム592）。
 * 広い画面では出さない（出す・たたむは CSS の幅だけで切り替える。Mac の画面は変えない）。
 */
import type { PhoneDigest } from "@/lib/kpiBoards";

export default function PhoneDigestCard({ digest }: { digest: PhoneDigest }) {
  if (!digest.counts.length) return null;
  return (
    <section className="kb-phone" aria-label="件数と詳細へのリンク">
      <ul className="kb-phone-counts">
        {digest.counts.map((c) => (
          <li key={c.id} className={`sig-${c.sig}`}>
            <span className="kb-phone-label">{c.label}</span>
            <strong>
              {c.n}
              <small>件</small>
            </strong>
            <span className="kb-phone-note">{c.note}</span>
          </li>
        ))}
      </ul>
      <nav className="kb-phone-links" aria-label="詳細へ">
        {digest.links.map((l) => (
          <a key={l.href} className={l.main ? "is-main" : undefined} href={l.href}>
            <span>{l.label}</span>
            <span aria-hidden="true">→</span>
          </a>
        ))}
      </nav>
      <p className="kb-phone-foot">グラフと一覧は、広い画面（Mac）で出ます。</p>
    </section>
  );
}
