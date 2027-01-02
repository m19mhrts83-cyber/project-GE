import Link from "next/link";
import { loadHoshitori } from "@/lib/hoshitoriLoad";
import { NO_DUE, movingRows, seatThreads, type MovingRow, type SeatRow } from "@/lib/reDealMoving";
import { createClient } from "@/lib/supabase/server";
import PropertyNoTags from "@/components/PropertyNoTags";
import { loadPropertyNumbers } from "@/lib/propertyNumberLoad";
import { tagView, type TagMap } from "@/lib/propertyNumberTags";

async function load(): Promise<{ rows: MovingRow[]; seatError: boolean; tags: TagMap } | null> {
  try {
    const sb = await createClient();
    const {
      data: { user },
    } = await sb.auth.getUser();
    const [input, seats, numbers] = await Promise.all([
      loadHoshitori(sb),
      sb.from("sync_meta").select("key, value").like("key", "purchase_thread:%").limit(1000),
      user ? loadPropertyNumbers() : Promise.resolve(null),
    ]);
    return { rows: movingRows(input, seatThreads((seats.data || []) as SeatRow[])), seatError: !!seats.error, tags: numbers?.tags ?? null };
  } catch {
    return null;
  }
}

/** 動いている物件（アイテム740 PR5）。点数・タブ・絞り込みに関係なく /deals の先頭に出す。判定は lib/reDealMoving.ts。 */
export default async function MovingDealsSection() {
  const got = await load();
  if (!got) {
    return (
      <div className="card mv-card">
        <strong>動いている物件</strong>
        <p className="mv-red">読めませんでした（0件ではありません）。少し待って開き直してください。</p>
      </div>
    );
  }
  const { rows, seatError, tags } = got;
  const waiting = rows.filter((r) => r.waiting).length;
  return (
    <div className="card mv-card" id="moving-deals">
      <header>
        <strong>動いている物件（{rows.length}）</strong>{" "}
        <span className={waiting ? "mv-wait" : "meta"}>松野さん待ち {waiting}件</span>
      </header>
      <p className="meta">
        点数や絞り込みに関係なく、動いている物を全部出します。段階・担当・次の一手・期限は{" "}
        <Link href="/realestate/hoshitori">星取表</Link> と同じです。
        {seatError ? " Slack の一部のリンクを読めませんでした。" : ""}
      </p>
      {rows.length ? (
        <div className="mv-scroll">
          <table>
            <thead>
              <tr>
                <th className="rowno">#</th>
                <th>物件</th>
                <th>段階</th>
                <th>担当</th>
                <th>次の一手</th>
                <th>期限</th>
                <th>松野さん待ち</th>
                <th>Slack</th>
              </tr>
            </thead>
            <tbody>
              {rows.map((r, i) => (
                <tr key={r.id}>
                  <td className="rowno">{i + 1}</td>
                  <td className="mv-title">
                    <PropertyNoTags view={tagView(tags, [r.id])} />
                    <Link href={`/realestate/deals?deal=${encodeURIComponent(r.id)}`}>{r.title}</Link>
                  </td>
                  <td>{r.stage}</td>
                  <td>{r.owner}</td>
                  <td className="mv-next">{r.next}</td>
                  <td className={!r.due || r.overdue ? "mv-red" : undefined}>
                    {r.due || NO_DUE}
                    {r.overdue ? "（過ぎています）" : ""}
                  </td>
                  <td>{r.waiting ? <span className="mv-wait" title={r.waiting}>松野さん待ち</span> : "—"}</td>
                  <td>
                    {r.slackUrl ? (
                      <a href={r.slackUrl} target="_blank" rel="noreferrer">
                        開く
                      </a>
                    ) : (
                      <span className="meta">なし</span>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ) : (
        <p className="meta">いま動いている物件はありません。</p>
      )}
    </div>
  );
}
