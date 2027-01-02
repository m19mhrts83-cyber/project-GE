/**
 * 資産（portfolio_snapshots）の読み方の共通の道（618・2027-01-02）。
 *
 * - 手入力の値は source=manual_value・as_of=値の基準日・note の先頭に種類の目印（書く側: scripts/jarvis_asset_618_values.py）。
 * - 旧い手入力（weekly_manual）は、毎週その日の日付で保存された値で、本当の基準日が分からない。
 *   基準日つきの行が1つでもある口座では使わない。無い口座では「基準日不明」と出す。
 * - 「新しい順に N 行」だけで読むと、基準日が古い値や止まっている取得元（ソニー）が一覧から落ちる。
 *   保険と手入力は別に読んで足す。
 */
import { withoutPaperSnapshots } from "./paperSnapshots";

export const MANUAL_SOURCE = "manual_value";
const LEGACY_MANUAL = new Set(["weekly_manual", "manual"]);
/** 毎週取れるとは限らない口座 */
const SLOW_ACCOUNTS = [
  "axa_life",
  "sony_life",
  "sony_life_chikage",
  "sony_life_sovani",
  "sony_life_sovani_kids",
  "sony_life_policy_loan",
  "sony_life_chikage_policy_loan",
];
const AUTO_STALE_DAYS = 14;
const MANUAL_STALE_DAYS = 90;

export type PortfolioSnapRow = {
  account_id: string;
  as_of: string;
  value_jpy: number | string;
  cost_jpy?: number | string | null;
  source: string | null;
  note?: string | null;
};

// supabase-js の型に依存しない最小の形（server・script のどちらの client でも渡せる）
// eslint-disable-next-line @typescript-eslint/no-explicit-any
type Sb = { from: (table: string) => any };

const SELECT = "account_id, as_of, value_jpy, cost_jpy, source, note";

/** 紙の売買と「基準日が分かる値に置き換わった旧い手入力」を除き、重なりを消して新しい順に並べる */
export function pickPortfolioRows(rows: PortfolioSnapRow[]): PortfolioSnapRow[] {
  const dated = new Set(rows.filter((r) => r.source === MANUAL_SOURCE).map((r) => r.account_id));
  const byKey = new Map<string, PortfolioSnapRow>();
  for (const r of withoutPaperSnapshots(rows)) {
    if (dated.has(r.account_id) && LEGACY_MANUAL.has(r.source ?? "")) continue;
    byKey.set(`${r.account_id}|${r.as_of}`, r);
  }
  return [...byKey.values()].sort((a, b) => (a.as_of < b.as_of ? 1 : a.as_of > b.as_of ? -1 : 0));
}

export async function loadPortfolioSnapshots(sb: Sb, recent = 200): Promise<PortfolioSnapRow[]> {
  const base = () => sb.from("portfolio_snapshots").select(SELECT);
  const results = await Promise.all([
    base().order("as_of", { ascending: false }).limit(recent),
    base().in("account_id", SLOW_ACCOUNTS).order("as_of", { ascending: false }).limit(90),
    base().eq("source", MANUAL_SOURCE).order("as_of", { ascending: false }).limit(60),
  ]);
  return pickPortfolioRows(results.flatMap((r) => (r.data ?? []) as PortfolioSnapRow[]));
}

const KIND: Record<string, string> = {
  surrender: "解約返戻金",
  account_value: "積立金",
  market: "時価",
  loan_balance: "貸付残高",
};
const LOAN: Record<string, string> = { before: "貸付控除前", after: "貸付控除後", none: "貸付なし" };

export type ValueBasis = {
  /** 値の基準日。旧い手入力は不明なので null */
  asOf: string | null;
  stale: boolean;
  manual: boolean;
  /** true の時は、貸付を引いた後の額（貸付残高をもう一度引かない） */
  loanDeducted: boolean;
  /** 「解約返戻金・貸付控除前」など。分からない物は「未登録」と書く */
  kindLabel: string;
  /** 画面に出す1行 */
  text: string;
};

export function todayJst(now: Date = new Date()): string {
  return new Date(now.getTime() + 9 * 3600_000).toISOString().slice(0, 10);
}

function kindLabel(row: PortfolioSnapRow): string {
  const m = /^kind=(\w+);loan=(\w+);/.exec(row.note ?? "");
  if (row.account_id.endsWith("_policy_loan")) return KIND.loan_balance;
  const insurance = /^(axa|sony|prudential)_/.test(row.account_id);
  if (!insurance) return KIND.market;
  // アクサの「積立金」・ソニーの「解約時解約返戻金」は取得器が読む欄で決まっている（目印が付く前の行）
  const fallback = row.account_id.startsWith("axa_") ? "account_value" : row.account_id.startsWith("sony_") ? "surrender" : "";
  const kind = KIND[m?.[1] ?? fallback] ?? "種類 未登録";
  return `${kind}・${LOAN[m?.[2] ?? ""] ?? "貸付控除の前後 未登録"}`;
}

export function valueBasis(row: PortfolioSnapRow, today: string = todayJst()): ValueBasis {
  const legacy = LEGACY_MANUAL.has(row.source ?? "");
  const manual = legacy || row.source === MANUAL_SOURCE;
  const label = kindLabel(row);
  const loanDeducted = /^kind=\w+;loan=after;/.test(row.note ?? "");
  if (legacy) {
    return { asOf: null, stale: true, manual, loanDeducted, kindLabel: label, text: `⚠ 基準日不明・古い可能性（手入力）・${label}` };
  }
  const days = Math.floor((Date.parse(today) - Date.parse(row.as_of)) / 86_400_000);
  const stale = !(days <= (manual ? MANUAL_STALE_DAYS : AUTO_STALE_DAYS));
  const parts = [`${row.as_of} 時点`, ...(manual ? ["手入力"] : []), label];
  return { asOf: row.as_of, stale, manual, loanDeducted, kindLabel: label, text: `${stale ? `⚠ 古い（${days}日前）・` : ""}${parts.join("・")}` };
}

/** 合計に「うち古い・基準日不明 N 口座」を添える。無ければ null */
export function staleSummary(rows: PortfolioSnapRow[], today: string = todayJst()): string | null {
  const n = rows.filter((r) => valueBasis(r, today).stale).length;
  return n > 0 ? `うち古い・基準日不明 ${n}口座` : null;
}
