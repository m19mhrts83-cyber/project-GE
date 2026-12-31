import { notFound } from "next/navigation";
import Shell from "@/components/Shell";
import { isYear, materialHref, needsSaveLink, type MaterialItem } from "@/lib/privateMaterials";
import { isMaterialsMember, loadManifest } from "@/lib/privateMaterialsStore";

export const dynamic = "force-dynamic";
export const metadata = { title: "年の総括｜Jarvis", robots: { index: false, follow: false } };

function Items({ year, items }: { year: string; items: MaterialItem[] }) {
  return (
    <ul className="mail-skim">
      {items.map((it) => (
        <li key={it.path}>
          <a
            href={materialHref(year, it.path)}
            className="mail-row"
            target="_blank"
            rel="noopener noreferrer"
          >
            <span className="mail-row-main">
              <span className="mail-subject">{it.title}</span>
              {it.note ? <span className="mail-preview">{it.note}</span> : null}
            </span>
            <span className="mail-chevron" aria-hidden>
              ↗
            </span>
          </a>
          {needsSaveLink(it.path) ? (
            <a href={`${materialHref(year, it.path)}?save=1`} className="meta">
              ファイルを保存
            </a>
          ) : null}
        </li>
      ))}
    </ul>
  );
}

export default async function YearMaterialsPage({
  params,
}: {
  params: Promise<{ year: string }>;
}) {
  const { year } = await params;
  if (!isYear(year)) notFound();
  if (!(await isMaterialsMember())) notFound();
  const loaded = await loadManifest(year);
  if (!loaded.ok) {
    return (
      <Shell active="/materials">
        <h1>{year}年の総括</h1>
        <p className="empty">資料を読めません（{loaded.reason}）。</p>
      </Shell>
    );
  }
  const m = loaded.manifest;
  return (
    <Shell active="/materials">
      <h1>{m.title}</h1>
      {m.note ? <p className="sub">{m.note}</p> : null}
      <p className="meta">
        更新 {m.updated} ・ このページと資料は、ログインした人だけが開けます
      </p>
      {m.sections.map((s) =>
        s.collapsed ? (
          <details key={s.id} className="home-section">
            <summary style={{ cursor: "pointer", fontWeight: 700 }}>＋ {s.title}</summary>
            {s.note ? <p className="meta">{s.note}</p> : null}
            <Items year={year} items={s.items} />
          </details>
        ) : (
          <section key={s.id} className="home-section">
            <div className="home-section-head">
              <h2 style={{ fontSize: "1.08rem", margin: 0 }}>{s.title}</h2>
            </div>
            {s.note ? <p className="meta">{s.note}</p> : null}
            <Items year={year} items={s.items} />
          </section>
        ),
      )}
      <p className="meta" style={{ marginTop: 24 }}>
        <a href="/materials">← 資料ハブ</a>
      </p>
    </Shell>
  );
}
