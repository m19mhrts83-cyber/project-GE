/**
 * 星取表・全物件（読むだけ・アイテム607／652）。判定は lib/hoshitori.ts、数の定義は lib/hoshitoriSummary.ts。
 * 出来事を足すのは scripts/jarvis_hoshitori.py だけ（画面から○は付けない）。
 */
import Shell from "@/components/Shell";
import RealEstateLaneNav from "@/components/RealEstateLaneNav";
import { createClient } from "@/lib/supabase/server";
import { formatJstDateTime } from "@/lib/format";
import { MARK_CHAR, STEPS, buildBoard, type Board, type Card, type Cell, type StepKey } from "@/lib/hoshitori";
import { loadHoshitori } from "@/lib/hoshitoriLoad";
import { isWaitingOwner } from "@/lib/hoshitoriSummary";
import PropertyNoTags from "@/components/PropertyNoTags";
import { loadPropertyNumbers } from "@/lib/propertyNumberLoad";
import { countLabel, rowNumbers, tagMatches, tagView, type TagMap, type TagView } from "@/lib/propertyNumberTags";

export const dynamic = "force-dynamic";
export const metadata = { title: "星取表｜KURASHIFT" };

const formatJstMmDdHm = (iso: string) => formatJstDateTime(iso).slice(5);

const SHOWN = STEPS.filter((s) => !s.folded);
const MARK_NAME: Record<Cell["mark"], string> = { ok: "済", partial: "途中・不足", ng: "見送り・不可", none: "未着手", unknown: "要確認" };
const stepLabel = (k: StepKey) => STEPS.find((s) => s.key === k)!.label;
const price = (n: number | null) => (n == null ? "価格未確認" : `${n.toLocaleString("ja-JP")}万`);
const md = (iso: string | null) => (iso ? iso.slice(5, 10).replace("-", "/") : "—");

async function load(): Promise<{ board: Board | null; error: string | null; email: string | null; tags: TagMap }> {
  const sb = await createClient();
  const {
    data: { user },
  } = await sb.auth.getUser();
  const email = user?.email ?? null;
  // 番号の表はサーバーの鍵で読むだけ。ログインした人の画面の裏でだけ読む
  const numbers = user ? await loadPropertyNumbers() : null;
  const tags = numbers?.tags ?? null;
  try {
    return { board: buildBoard(await loadHoshitori(sb)), error: null, email, tags };
  } catch (e) {
    return { board: null, error: e instanceof Error ? e.message : String(e), email, tags };
  }
}

type Shown = { n: number; card: Card; view: TagView };
const viewOf = (tags: TagMap, card: Card) => tagView(tags, [card.id, ...card.memberIds.filter((id) => id !== card.id)]);
/** 探す語で絞り、見えている順に1から # を振る */
function pick(cards: Card[], tags: TagMap, q: string): Shown[] {
  const got = cards.map((card) => ({ card, view: viewOf(tags, card) })).filter((x) => tagMatches(q, x.card.title, x.card.memberIds, x.view));
  return rowNumbers(got).map(({ n, row }) => ({ n, ...row }));
}

function MarkBadge({ cell }: { cell: Cell }) {
  return (
    <span className={`hs-mark hs-${cell.mark}`} aria-label={MARK_NAME[cell.mark]}>
      {MARK_CHAR[cell.mark]}
    </span>
  );
}

function NextLine({ card }: { card: Card }) {
  return (
    <>
      {card.next.text}
      <span className="hs-small">
        担当 {card.next.owner}・期限 {card.next.due ? md(card.next.due) : "なし"}
      </span>
    </>
  );
}

function Steps({ card }: { card: Card }) {
  return (
    <ol className="hs-steps">
      {STEPS.map((s) => {
        const c = card.cells[s.key];
        return (
          <li key={s.key}>
            <div className="hs-step-head">
              <MarkBadge cell={c} />
              <strong>{s.label}</strong>
              <span>{c.reason || MARK_NAME[c.mark]}</span>
            </div>
            {c.unknown ? (
              <div className={`hs-small${c.unknown.overdue ? " hs-over" : ""}`}>
                ？の担当 {c.unknown.owner}・期限 {md(c.unknown.due)}
                {c.unknown.overdue ? "（過ぎています）" : ""}
              </div>
            ) : null}
            {c.evidence.length ? (
              <ul className="hs-evidence">
                {c.evidence.map((e, i) => (
                  <li key={i}>
                    <a href={e.href} target="_blank" rel="noreferrer">
                      {e.at ? formatJstMmDdHm(e.at) : "日時なし"}｜{e.source}｜{e.by}
                    </a>
                    <span className="hs-small">
                      {e.label}
                      {e.note ? `（根拠: ${e.note}）` : ""}
                    </span>
                  </li>
                ))}
              </ul>
            ) : null}
          </li>
        );
      })}
    </ol>
  );
}

function PropertyCard({ card, n, view }: { card: Card; n: number; view: TagView }) {
  return (
    <details className={`card hs-card${card.consultStop ? " hs-stop" : ""}`} id={`p-${card.id}`}>
      <summary>
        <div className="hs-title">
          <span className="rowno-badge" aria-label={`行の番号 ${n}`}>#{n}</span>
          <PropertyNoTags view={view} status={card.passed ? "見送り" : null} />
          <strong>{card.title}</strong>
          <span className="hs-small">
            {price(card.priceMan)}・{card.area.label}
          </span>
        </div>
        <div className="hs-now">
          現在地 {stepLabel(card.current)} {MARK_CHAR[card.cells[card.current].mark]}
          <span className="hs-small">最後に動いた {card.lastAt ? formatJstMmDdHm(card.lastAt) : "—"}</span>
        </div>
        {card.passed ? null : (
          <div className="hs-next">
            次の一手: <NextLine card={card} />
          </div>
        )}
        {card.stops.length ? <div className="hs-why">止まっている理由: {card.stops[0]}</div> : null}
        <div className="hs-strip">
          {SHOWN.map((s) => (
            <span key={s.key}>
              <MarkBadge cell={card.cells[s.key]} />
              <small>{s.short}</small>
            </span>
          ))}
        </div>
        <div className="hs-small">押すと12段と証拠</div>
      </summary>
      {card.stops.length > 1 ? (
        <ul className="hs-stops">
          {card.stops.slice(1).map((x) => (
            <li key={x}>{x}</li>
          ))}
        </ul>
      ) : null}
      <Steps card={card} />
      <p className="meta">
        <a href={`/realestate/deals?deal=${encodeURIComponent(card.id)}`}>物件ページ →</a>
        　物件ID {card.id.slice(0, 8)}
        {card.memberIds.length > 1 ? `（同じ物件の行 ${card.memberIds.length}件をまとめた）` : ""}
      </p>
    </details>
  );
}

function Matrix({ rows }: { rows: Shown[] }) {
  return (
    <div className="hs-matrix">
      <table>
        <thead>
          <tr>
            <th className="rowno">#</th>
            <th>物件</th>
            {SHOWN.map((s) => (
              <th key={s.key} title={s.label}>
                {s.short}
              </th>
            ))}
            <th>次の一手・担当・期限</th>
            <th>最後に動いた</th>
          </tr>
        </thead>
        <tbody>
          {rows.map(({ n, card, view }) => (
            <tr key={card.id} className={card.consultStop ? "hs-stop" : undefined}>
              <td className="rowno">{n}</td>
              <th scope="row">
                <PropertyNoTags view={view} />
                <a href={`#p-${card.id}`}>{card.title}</a>
                <span className="hs-small">
                  {price(card.priceMan)}・{card.area.label}
                </span>
                {card.consultStop ? <span className="hs-why">{card.stops[0]}</span> : null}
              </th>
              {SHOWN.map((s) => {
                const c = card.cells[s.key];
                return (
                  <td key={s.key} title={c.reason || MARK_NAME[c.mark]}>
                    <MarkBadge cell={c} />
                    {c.mark !== "none" ? <span className="hs-reason">{c.reason}</span> : null}
                  </td>
                );
              })}
              <td className="hs-next-cell">
                <NextLine card={card} />
              </td>
              <td className="hs-nowrap">{card.lastAt ? formatJstMmDdHm(card.lastAt) : "—"}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

export default async function HoshitoriPage({ searchParams }: { searchParams?: Promise<Record<string, string | string[] | undefined>> }) {
  const sp = (await searchParams) || {};
  const q = typeof sp.q === "string" ? sp.q.slice(0, 40).trim() : "";
  const { board, error, email, tags } = await load();
  if (!board) {
    return (
      <Shell active="/realestate" email={email}>
        <RealEstateLaneNav active="b-hoshitori" />
        <h1>星取表</h1>
        <p className="empty">読み込みに失敗しました（0件ではありません）: {error}</p>
      </Shell>
    );
  }
  const stopped = board.active.filter((c) => c.consultStop).length;
  const active = pick(board.active, tags, q);
  const passed = pick(board.passed, tags, q);
  const excluded = rowNumbers(board.excluded);
  return (
    <Shell active="/realestate" email={email}>
      <RealEstateLaneNav active="b-hoshitori" />
      <div className="hs-page">
        <h1>星取表</h1>
        <p className="sub">
          物件ごとの進み具合。今ある記録（物件の行・判断履歴・仲介とのメール・融資の記録）から毎回組み立てます。資料請求の○は出来事と控えだけで付け、物件の行の送信日の列だけなら？にします。○証拠あり／△途中・不足／×見送り・不可／空欄は未着手／？は証拠不足・食い違い。
        </p>
        <div className="stats">
          <div className="stat">
            進行中<strong>{board.active.length}</strong>
          </div>
          <div className="stat">
            判断待ち（松野さん）<strong>{board.active.filter(isWaitingOwner).length}</strong>
          </div>
          <div className="stat">
            運営相談がまだで止める<strong>{stopped}</strong>
          </div>
          <div className="stat">
            3日を超えた？<strong>{board.overdue.length}</strong>
          </div>
        </div>

        {board.overdue.length ? (
          <section className="card">
            <strong>3日を超えた「？」（声で読む候補は上から5件）</strong>
            <ul className="hs-stops">
              {board.overdue.map(({ card, step, cell }) => (
                <li key={`${card.id}-${step}`}>
                  <a href={`#p-${card.id}`}>{card.title}</a>｜{stepLabel(step)}｜{cell.reason}
                  <span className="hs-small">
                    担当 {cell.unknown!.owner}・期限 {md(cell.unknown!.due)}
                  </span>
                </li>
              ))}
            </ul>
          </section>
        ) : null}

        <form method="get" className="pn-search" role="search">
          <label className="meta">
            番号で探す（物件の番号 KD-0076・元の番号 No.336・行の頭8桁・「保留」・題名の一部）
            <br />
            <input name="q" defaultValue={q} inputMode="search" aria-label="番号で探す" />
          </label>
          <button type="submit" className="btn">
            探す
          </button>
          {q ? (
            <a href="/realestate/hoshitori" className="meta">
              解除
            </a>
          ) : null}
        </form>
        {tags ? null : <p className="hs-error">番号の表を読めませんでした（番号が無いのではありません）。</p>}

        <h2 className="pn-count">
          進行中 {countLabel(active.length, board.active.length, !!q)}
        </h2>
        {active.length ? (
          <>
            <Matrix rows={active} />
            {active.map(({ n, card, view }) => (
              <PropertyCard key={card.id} card={card} n={n} view={view} />
            ))}
            <p className="pn-count">
              最後の # {active.at(-1)?.n ?? 0}｜進行中 {countLabel(active.length, board.active.length, !!q)}
            </p>
          </>
        ) : (
          <p className="empty">{q ? "進行中には当たりませんでした。" : "進行中の物件は0件です。"}</p>
        )}

        {board.passed.length ? (
          <details className="hs-more" open={!!q}>
            <summary>
              見送り {countLabel(passed.length, board.passed.length, !!q)}
            </summary>
            {passed.map(({ n, card, view }) => (
              <PropertyCard key={card.id} card={card} n={n} view={view} />
            ))}
            <p className="pn-count">
              最後の # {passed.at(-1)?.n ?? 0}｜見送り {countLabel(passed.length, board.passed.length, !!q)}
            </p>
          </details>
        ) : null}
        {board.excluded.length ? (
          <details className="hs-more">
            <summary>
              配信メール由来で外した行 {countLabel(excluded.length, board.excluded.length, false)}
            </summary>
            <ul className="hs-stops" style={{ listStyle: "none", paddingLeft: 0 }}>
              {excluded.map(({ n, row: x }) => (
                <li key={x.id}>
                  <span className="rowno-badge">#{n}</span>
                  {x.title}
                  <span className="hs-small">物件ID {x.id.slice(0, 8)}</span>
                </li>
              ))}
            </ul>
          </details>
        ) : null}
        <p className="meta">
          載せるのは、資料請求より先に進んだ物件と、松野さんが「進める」とした物件。出来事を足すのは scripts/jarvis_hoshitori.py（記録係はワムウ）。
        </p>
      </div>
    </Shell>
  );
}
