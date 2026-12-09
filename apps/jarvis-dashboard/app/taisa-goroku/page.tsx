import Link from "next/link";
import Shell from "@/components/Shell";
import { createServiceClient } from "@/lib/supabase/admin";
import {
  KIND_LABEL,
  countKinds,
  groupByWeek,
  isKind,
  mdw,
  weekStart,
  type TaisaKind,
  type TaisaQuote,
} from "@/lib/taisaGoroku";

export const dynamic = "force-dynamic";
export const metadata = { title: "大佐語録｜Jarvis" };

const COLS = "id,kind,body,source_label,scene,said_on";
const PAGE = 1000;
const DEFAULT_WEEKS = 4;
const MAX_WEEKS = 104;

function todayJst(): string {
  return new Date(Date.now() + 9 * 3600_000).toISOString().slice(0, 10);
}

function cutoff(weeks: number): string {
  const d = new Date(`${weekStart(todayJst())}T00:00:00Z`);
  d.setUTCDate(d.getUTCDate() - 7 * (weeks - 1));
  return d.toISOString().slice(0, 10);
}

async function load(since: string) {
  const sb = createServiceClient();
  if (!sb) return null;
  const rows: TaisaQuote[] = [];
  for (let from = 0; from < 20 * PAGE; from += PAGE) {
    const r = await sb
      .from("taisa_quotes")
      .select(COLS)
      .gte("said_on", since)
      .order("said_on", { ascending: false })
      .order("id", { ascending: false })
      .range(from, from + PAGE - 1);
    if (r.error) return { error: r.error.message, rows };
    rows.push(...((r.data || []) as TaisaQuote[]));
    if (!r.data || r.data.length < PAGE) break;
  }
  return { error: null as string | null, rows };
}

function href(kind: TaisaKind | null, weeks: number): string {
  const q = new URLSearchParams();
  if (kind) q.set("kind", kind);
  if (weeks !== DEFAULT_WEEKS) q.set("weeks", String(weeks));
  const s = q.toString();
  return s ? `/taisa-goroku?${s}` : "/taisa-goroku";
}

export default async function TaisaGorokuPage({
  searchParams,
}: {
  searchParams: Promise<{ kind?: string; weeks?: string }>;
}) {
  const sp = await searchParams;
  const kind = isKind(sp.kind) ? sp.kind : null;
  const weeks = Math.min(MAX_WEEKS, Math.max(1, Number.parseInt(sp.weeks || "", 10) || DEFAULT_WEEKS));
  const since = cutoff(weeks);
  const d = await load(since);
  if (!d) {
    return (
      <Shell active="/taisa-goroku">
        <h1>大佐語録</h1>
        <p className="empty">Supabase が未設定のため読めません。</p>
      </Shell>
    );
  }
  const total = countKinds(d.rows);
  const groups = groupByWeek(d.rows, kind);
  const tabs: { k: TaisaKind | null; label: string; n: number }[] = [
    { k: null, label: "すべて", n: d.rows.length },
    { k: "mojiri", label: KIND_LABEL.mojiri, n: total.mojiri },
    { k: "kakugen", label: KIND_LABEL.kakugen, n: total.kakugen },
  ];

  return (
    <Shell active="/taisa-goroku">
      <h1>大佐語録</h1>
      <p className="sub">
        大佐（000）が返事に添えた名台詞のもじりと、最後の1行の格言です。毎週土曜の朝に集めます（AI は使いません）。同じ言葉は最初に言った日に1回だけ載せます。
      </p>
      {d.error ? <p className="empty">読み込みに失敗: {d.error}</p> : null}

      <div style={{ display: "flex", flexWrap: "wrap", gap: 6, margin: "14px 0 18px" }}>
        {tabs.map((t) => (
          <Link key={t.k || "all"} href={href(t.k, weeks)} className={t.k === kind ? "btn primary" : "btn ghost"}>
            {t.label}（{t.n}）
          </Link>
        ))}
      </div>

      {groups.length === 0 ? <p className="empty">この期間に載せる言葉はまだありません。</p> : null}

      {groups.map((g) => (
        <section key={g.start} style={{ marginBottom: 24 }}>
          <h2 style={{ marginBottom: 6 }}>
            {g.label}
            <small className="sub" style={{ marginLeft: 8, fontWeight: 400 }}>
              {kind ? `${KIND_LABEL[kind]} ${g.counts[kind]}` : `もじり ${g.counts.mojiri}・格言 ${g.counts.kakugen}`}
            </small>
          </h2>
          {g.quotes.map((q) => (
            <article key={q.id} className="card" style={{ marginBottom: 8, padding: "10px 14px" }}>
              <header style={{ display: "flex", gap: 8, alignItems: "baseline", flexWrap: "wrap" }}>
                {/* .lvl は全体で 0.72rem（11.5px）。読みやすさの線（13px 以上）に合わせてここだけ上げる */}
                <span className="lvl" style={{ fontSize: 13 }}>
                  {KIND_LABEL[q.kind]}
                </span>
                <span className="sub">
                  {mdw(q.said_on)}
                  {q.scene ? `・${q.scene}` : ""}
                </span>
              </header>
              <blockquote style={{ margin: "4px 0 2px", fontSize: 16, lineHeight: 1.7, overflowWrap: "anywhere" }}>
                「{q.body}」
              </blockquote>
              {q.source_label ? (
                <p className="sub" style={{ margin: 0, overflowWrap: "anywhere" }}>
                  {q.kind === "mojiri" ? "元：" : "出典："}
                  {q.source_label}
                </p>
              ) : null}
            </article>
          ))}
        </section>
      ))}

      {weeks < MAX_WEEKS ? (
        <p style={{ margin: "8px 0 24px" }}>
          <Link href={href(kind, Math.min(MAX_WEEKS, weeks + 8))} className="btn ghost">
            もっと前の週も見る（{mdw(since)} より前）
          </Link>
        </p>
      ) : null}
    </Shell>
  );
}
