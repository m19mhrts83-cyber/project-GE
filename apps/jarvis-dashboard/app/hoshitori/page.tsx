/**
 * 旧 星取表（アイテム652）。next.config.js で KURASHIFT の /realestate/hoshitori へ転送するので、ふだんは開かれない（転送を外せば戻る）。
 * 判定は KURASHIFT（apps/trade-desk/lib/hoshitori.ts）だけが持ち、ここは /api/re/summary?view=board を
 * サーバー側で読んで並べるだけ（鍵は lib/kurashiftSummary.ts・画面には出さない）。
 */
import Shell from "@/components/Shell";
import { formatJstMmDdHm } from "@/lib/formatJst";
import { fetchKurashift, kurashiftHref } from "@/lib/kurashiftSummary";

export const dynamic = "force-dynamic";
export const metadata = { title: "星取表｜Jarvis" };

/** KURASHIFT から受け取る形（判定はしない） */
type Mark = "ok" | "partial" | "ng" | "none" | "unknown";
type StepKey = string;
type Step = { key: StepKey; label: string; short: string; folded: boolean };
type Evidence = { at: string | null; source: string; by: string; label: string; href: string; note?: string };
type Cell = { mark: Mark; reason: string; evidence: Evidence[]; unknown?: { owner: string; since: string; due: string; overdue: boolean } };
type Card = {
  id: string;
  memberIds: string[];
  title: string;
  priceMan: number | null;
  area: { label: string };
  passed: boolean;
  cells: Record<StepKey, Cell>;
  current: StepKey;
  next: { text: string; owner: string; due: string | null };
  stops: string[];
  consultStop: boolean;
  lastAt: string | null;
  href: string;
};
type Board = {
  active: Card[];
  passed: Card[];
  excluded: { id: string; title: string; reason: string }[];
  overdue: { card: Card; step: StepKey; cell: Cell }[];
};
type BoardView = { steps: Step[]; markChar: Record<Mark, string>; board: Board };

let STEPS: Step[] = [];
let MARK_CHAR: Record<Mark, string> = { ok: "○", partial: "△", ng: "×", none: "", unknown: "？" };
let SHOWN: Step[] = [];
const MARK_NAME: Record<Mark, string> = { ok: "済", partial: "途中・不足", ng: "見送り・不可", none: "未着手", unknown: "要確認" };
const stepLabel = (k: StepKey) => STEPS.find((s) => s.key === k)?.label || k;
const price = (n: number | null) => (n == null ? "価格未確認" : `${n.toLocaleString("ja-JP")}万`);
const md = (iso: string | null) => (iso ? iso.slice(5, 10).replace("-", "/") : "—");

async function load(): Promise<{ board: Board | null; error: string | null }> {
  const res = await fetchKurashift<BoardView>("?view=board");
  if (!res.ok) return { board: null, error: res.error };
  // 段と記号も KURASHIFT から受け取る（ここに写しを持たない）。中身は全員同じ定数なので、読み込みごとに置き換えてよい
  STEPS = res.data.steps;
  MARK_CHAR = res.data.markChar;
  SHOWN = STEPS.filter((s) => !s.folded);
  return { board: res.data.board, error: null };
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

function PropertyCard({ card }: { card: Card }) {
  return (
    <details className={`card hs-card${card.consultStop ? " hs-stop" : ""}`} id={`p-${card.id}`}>
      <summary>
        <div className="hs-title">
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
        <a href={card.href} target="_blank" rel="noreferrer">
          KURASHIFT の物件ページ →
        </a>
        　物件ID {card.id.slice(0, 8)}
        {card.memberIds.length > 1 ? `（同じ物件の行 ${card.memberIds.length}件をまとめた）` : ""}
      </p>
    </details>
  );
}

function Matrix({ cards }: { cards: Card[] }) {
  return (
    <div className="hs-matrix">
      <table>
        <thead>
          <tr>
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
          {cards.map((card) => (
            <tr key={card.id} className={card.consultStop ? "hs-stop" : undefined}>
              <th scope="row">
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

export default async function HoshitoriPage() {
  const { board, error } = await load();
  if (!board) {
    return (
      <Shell active="/hoshitori">
        <h1>星取表</h1>
        <p className="empty">読み込みに失敗しました（0件ではありません）: {error}</p>
        <p className="meta">
          <a href={kurashiftHref("/realestate/hoshitori")} target="_blank" rel="noreferrer">
            KURASHIFT の星取表を開く →
          </a>
        </p>
      </Shell>
    );
  }
  const stopped = board.active.filter((c) => c.consultStop).length;
  return (
    <Shell active="/hoshitori">
      <div className="hs-page">
        <h1>星取表</h1>
        <p className="meta">
          正本は KURASHIFT に移りました（ここは読むだけ）。{" "}
          <a href={kurashiftHref("/realestate/hoshitori")} target="_blank" rel="noreferrer">
            KURASHIFT の星取表 →
          </a>
        </p>
        <p className="sub">
          物件ごとの進み具合。今ある記録（物件の行・判断履歴・仲介とのメール・融資の記録）から毎回組み立てます。○証拠あり／△途中・不足／×見送り・不可／空欄は未着手／？は証拠不足・食い違い。
        </p>
        <div className="stats">
          <div className="stat">
            進行中<strong>{board.active.length}</strong>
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

        {board.active.length ? (
          <>
            <Matrix cards={board.active} />
            {board.active.map((c) => (
              <PropertyCard key={c.id} card={c} />
            ))}
          </>
        ) : (
          <p className="empty">進行中の物件は0件です。</p>
        )}

        {board.passed.length ? (
          <details className="hs-more">
            <summary>見送り {board.passed.length}件</summary>
            {board.passed.map((c) => (
              <PropertyCard key={c.id} card={c} />
            ))}
          </details>
        ) : null}
        {board.excluded.length ? (
          <details className="hs-more">
            <summary>配信メール由来で外した行 {board.excluded.length}件</summary>
            <ul className="hs-stops">
              {board.excluded.map((x) => (
                <li key={x.id}>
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
