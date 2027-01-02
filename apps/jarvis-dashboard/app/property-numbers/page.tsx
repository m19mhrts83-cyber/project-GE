/**
 * 物件の番号（読むだけ・ミッション013・アイテム861）。番号ごとに、今つながっている行（取引の一覧の行）と、番号を付けずに残した行（保留）を出す。
 * 番号の表は service_role だけが読めるので、サーバーの鍵で読む（/property-map と同じ）。書く所は持たない。
 */
import Shell from "@/components/Shell";
import { createServiceClient } from "@/lib/supabase/admin";
import { KURASHIFT_URL } from "@/lib/nav";
import {
  HOLD_LABEL,
  STATUS_LABEL,
  countLabel,
  rowNumbers,
  groupHolds,
  groupNumbers,
  matches,
  type DealRow,
  type HoldRow,
  type LinkRow,
  type NumberRow,
} from "@/lib/propertyNumbers";

export const dynamic = "force-dynamic";
export const metadata = { title: "物件の番号｜Jarvis" };

const dealHref = (id: string) => `${KURASHIFT_URL}/realestate/deals?deal=${encodeURIComponent(id)}`;
const status = (d: DealRow) => (d.status ? STATUS_LABEL[d.status] || d.status : "—");

export default async function PropertyNumbersPage({ searchParams }: { searchParams: Promise<Record<string, string | string[] | undefined>> }) {
  const sp = await searchParams;
  const q = typeof sp.q === "string" ? sp.q.slice(0, 40) : "";
  const sb = createServiceClient();
  let nums: NumberRow[] = [];
  let links: LinkRow[] = [];
  let holds: HoldRow[] = [];
  let deals: DealRow[] = [];
  // 元の表の件数（サーバーで数えた数）。画面に出した行からは数えない
  let numTotal: number | null = null;
  let holdTotal: number | null = null;
  let readError = "";
  if (sb) {
    const [n, l, h] = await Promise.all([
      sb.from("v_re_property_numbers").select("property_no,property_id,property_type,open_links", { count: "exact" }).limit(5000),
      sb.from("re_property_deal_links").select("deal_id,property_id,link_kind").is("closed_at", null).eq("is_test", false).limit(20000),
      sb.from("re_property_holds").select("deal_id,reason,resend_hold", { count: "exact" }).limit(5000),
    ]);
    numTotal = n.error ? null : n.count ?? null;
    holdTotal = h.error ? null : h.count ?? null;
    readError = (n.error || l.error || h.error)?.message || "";
    nums = (n.data || []) as NumberRow[];
    links = (l.data || []) as LinkRow[];
    holds = (h.data || []) as HoldRow[];
    const ids = [...new Set([...links.map((x) => x.deal_id), ...holds.map((x) => x.deal_id)])];
    for (let i = 0; i < ids.length && !readError; i += 150) {
      const d = await sb.from("kurashift_re_deals").select("id,title,status,stage").in("id", ids.slice(i, i + 150));
      if (d.error) readError = d.error.message;
      deals.push(...((d.data || []) as DealRow[]));
    }
  } else {
    readError = "サーバーの鍵が無いので番号の表を読めませんでした";
  }
  const groups = rowNumbers(groupNumbers(nums, links, deals).filter((g) => matches(g.deals.map((d) => d.title).join(" "), g.no, q)));
  const held = rowNumbers(groupHolds(holds, deals).filter((h) => matches(h.title, "", q) || q.trim() === "保留" || (!!q.trim() && h.id.startsWith(q.trim().toLowerCase()))));
  const filtered = !!q.trim();

  return (
    <Shell active="/property-numbers">
      <h1>物件の番号</h1>
      <p className="sub">
        物件ごとの番号（例 KD-0076）と、その番号につながっている取引の一覧の行です。番号を付けずに残した行（保留）は下にまとめています。読むだけの画面です。
      </p>
      {readError ? <p className="meta">番号の表を読めませんでした：{readError}</p> : null}
      <form method="get" className="card" style={{ display: "flex", gap: 8, alignItems: "end", flexWrap: "wrap" }}>
        <label className="meta">
          番号か題名の一部（例 KD-0076・No.336）
          <br />
          <input name="q" defaultValue={q} style={{ minWidth: 220 }} />
        </label>
        <button type="submit" className="btn">探す</button>
        <a href="/property-numbers" className="meta">解除</a>
      </form>

      <section className="card">
        <p className="meta" style={{ margin: "0 0 8px" }}>
          番号 {countLabel(groups.length, numTotal, filtered)}・つながっている行 {groups.reduce((s, { row: g }) => s + g.deals.length, 0)} 行（左端の # は表の行の番号で、物件の番号とは別）
        </p>
        <table style={{ width: "100%", borderCollapse: "collapse", fontSize: 14 }}>
          <thead>
            <tr>
              <th style={{ textAlign: "right", width: "2.5rem" }}>#</th>
              <th style={{ textAlign: "left" }}>番号</th>
              <th style={{ textAlign: "left" }}>種別</th>
              <th style={{ textAlign: "left" }}>つながっている行（取引の一覧で開く）</th>
            </tr>
          </thead>
          <tbody>
            {groups.map(({ n, row: g }) => (
              <tr key={g.no} id={g.no} style={{ borderTop: "1px solid var(--line, #ddd)", verticalAlign: "top" }}>
                <td className="meta" style={{ textAlign: "right" }}>{n}</td>
                <td><strong>{g.no}</strong></td>
                <td>{g.type}</td>
                <td>
                  <ul style={{ margin: 0, paddingLeft: 16 }}>
                    {g.deals.map((d) => (
                      <li key={d.id}>
                        <a href={dealHref(d.id)} target="_blank" rel="noreferrer">{d.title || d.id.slice(0, 8)}</a>
                        <span className="meta">｜{status(d)}｜{d.kind}</span>
                      </li>
                    ))}
                  </ul>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
        <p className="meta" style={{ margin: "8px 0 0" }}>最後の # {groups.at(-1)?.n ?? 0}｜番号 {countLabel(groups.length, numTotal, filtered)}</p>
      </section>

      <section className="card">
        <h2 style={{ marginTop: 0 }}>番号を付けずに残した行（保留） {countLabel(held.length, holdTotal, filtered)}</h2>
        <p className="meta">物件の行や出来事はそのままです。星取表・取引の一覧・返事の照合にはこれまでどおり出ます。</p>
        <table style={{ width: "100%", borderCollapse: "collapse", fontSize: 14 }}>
          <thead>
            <tr>
              <th style={{ textAlign: "right", width: "2.5rem" }}>#</th>
              <th style={{ textAlign: "left" }}>理由</th>
              <th style={{ textAlign: "left" }}>行（取引の一覧で開く）</th>
              <th style={{ textAlign: "left" }}>状態</th>
            </tr>
          </thead>
          <tbody>
            {held.map(({ n, row: h }) => (
              <tr key={h.id} style={{ borderTop: "1px solid var(--line, #ddd)" }}>
                <td className="meta" style={{ textAlign: "right" }}>{n}</td>
                <td>{HOLD_LABEL[h.reason] || h.reason}{h.resend_hold ? "・再送の保留" : ""}</td>
                <td>
                  <a href={dealHref(h.id)} target="_blank" rel="noreferrer">{h.title || h.id.slice(0, 8)}</a>
                  <span className="meta">｜行 {h.id.slice(0, 8)}</span>
                </td>
                <td>{status(h)}</td>
              </tr>
            ))}
          </tbody>
        </table>
        <p className="meta" style={{ margin: "8px 0 0" }}>最後の # {held.at(-1)?.n ?? 0}｜保留 {countLabel(held.length, holdTotal, filtered)}</p>
      </section>
    </Shell>
  );
}
