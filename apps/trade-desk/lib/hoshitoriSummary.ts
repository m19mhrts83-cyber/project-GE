/**
 * 大家業の要約（Jarvis ホームのカード・KURASHIFT の物件ページの1行）。数の定義はここ1か所。
 * 純関数だけ。判定そのものは hoshitori.ts。
 *
 * 星取1行の4つ: ○＝出来事・控えの根拠あり／要確認＝根拠が足りない・食い違い／見送り（理由1行）／まだ＝未着手・途中。
 * 数の定義:
 * - 進行中＝見送り以外で星取表に載る物件
 * - 判断待ち＝次の一手の担当に松野さんが入っている物件
 * - 期限超過＝「要確認」が出てから期限（3日）を過ぎた物件（物件の数。段の数ではない）
 */
import { STEPS, type Board, type Card, type Cell, type NextAction, type StepKey } from "./hoshitori";

export const ALL_PROPERTIES_PATH = "/realestate/hoshitori";

/** 1行に並べる段（資料請求→運営相談→内見→指値・買付→融資）。指値と買付は同じ出来事（offer_made）で1つ。 */
export const ROW_STEPS: { key: StepKey; label: string }[] = [
  { key: "inquiry", label: "資料請求" },
  { key: "consult", label: "運営相談" },
  { key: "viewing", label: "内見" },
  { key: "offer", label: "指値・買付" },
  { key: "loan", label: "融資" },
];

export type RowMark = "ok" | "check" | "pass" | "todo";
export const ROW_MARK_TEXT: Record<RowMark, string> = { ok: "○", check: "要確認", pass: "見送り", todo: "まだ" };

export type RowCell = { key: StepKey; label: string; mark: RowMark; text: string; reason: string };
export type StarRow = {
  id: string;
  title: string;
  /** KURASHIFT の物件ページ（deals?deal=id） */
  href: string;
  current: string;
  passed: boolean;
  lastAt: string | null;
  cells: RowCell[];
  next: NextAction;
};
export type ReSummary = {
  generatedAt: string;
  counts: { active: number; waiting: number; overdue: number };
  latest: StarRow | null;
  top: StarRow[];
  allPath: string;
};

const oneLine = (s: string, max = 40) => {
  const t = s.replace(/\s+/g, " ").trim();
  return t.length > max ? `${t.slice(0, max)}…` : t;
};

export function rowCell(cell: Cell): { mark: RowMark; text: string } {
  if (cell.mark === "ok") return { mark: "ok", text: "○" };
  if (cell.mark === "unknown") return { mark: "check", text: "要確認" };
  if (cell.mark === "ng") {
    const why = oneLine(cell.reason.replace(/^見送り（(.*)）$/, "$1").replace(/^見送り$/, ""));
    return { mark: "pass", text: why ? `見送り（${why}）` : "見送り" };
  }
  return { mark: "todo", text: "まだ" };
}

export function starRow(card: Card): StarRow {
  return {
    id: card.id,
    title: card.title,
    href: card.href,
    current: STEPS.find((s) => s.key === card.current)?.label || "",
    passed: card.passed,
    lastAt: card.lastAt,
    next: card.next,
    cells: ROW_STEPS.map((s) => {
      const c = card.cells[s.key];
      return { key: s.key, label: s.label, ...rowCell(c), reason: oneLine(c.reason || "", 60) };
    }),
  };
}

export const isWaitingOwner = (card: Card) => !card.passed && /松野/.test(card.next.owner);

const t = (iso: string | null) => (iso ? Date.parse(iso) || 0 : 0);

export function summarize(board: Board, now: number = Date.now(), topN = 5): ReSummary {
  const latest = [...board.active].sort((a, b) => t(b.lastAt) - t(a.lastAt))[0];
  return {
    generatedAt: new Date(now).toISOString(),
    counts: {
      active: board.active.length,
      waiting: board.active.filter(isWaitingOwner).length,
      overdue: new Set(board.overdue.map((o) => o.card.id)).size,
    },
    latest: latest ? starRow(latest) : null,
    top: board.active.slice(0, topN).map(starRow),
    allPath: ALL_PROPERTIES_PATH,
  };
}
