/**
 * 口座ごとの「最新の残高」を読む共通の道（アイテム822 段5）。
 *
 * 読むのは view `liquidity_latest`（口座ごとの最新1行＋取れた時刻＋古さ）。
 * view がまだ無い（migration 適用前）・読めない時は、従来の「as_of の新しい順に80行」に戻す（fromView=false）。
 * 戻した時の行は freshness="legacy"・count_in_assets=true（今までと同じ見え方・同じ合計）。
 *
 * 表示の決まり:
 *  - 必ず「◯/◯ 時点」を出す（取れた時刻があればその日、無ければ記録の日）
 *  - stale は「古い」、unknown は「取れた時刻不明」を添える（古い残高で言い切らない）
 *  - 合計は count_in_assets が true の口座だけ。false は外、null は「未決」（合計の外・別表示）
 */

export type Freshness = "fresh" | "stale" | "unknown" | "none" | "legacy";

export type LiquidityLatestRow = {
  account_id: string;
  name: string;
  kind: string;
  sort_order: number;
  /** true=合計に入れる／false=入れない／null=未決（合計の外） */
  count_in_assets: boolean | null;
  as_of: string | null;
  balance_jpy: number | null;
  source: string | null;
  /** 銀行から取れた時刻（ISO）。不明は null */
  source_fetched_at: string | null;
  freshness: Freshness;
};

// supabase-js の型に依存しない最小の形（server・script のどちらの client でも渡せる）
// eslint-disable-next-line @typescript-eslint/no-explicit-any
type Sb = { from: (table: string) => any };

type RawView = Partial<Omit<LiquidityLatestRow, "balance_jpy" | "sort_order">> & {
  account_id?: string;
  balance_jpy?: number | string | null;
  sort_order?: number | string | null;
};

function toNum(v: unknown): number | null {
  if (v == null || v === "") return null;
  const n = Number(v);
  return Number.isFinite(n) ? n : null;
}

const FRESHNESS = new Set(["fresh", "stale", "unknown", "none"]);

/** view の1行を型にそろえる。形が合わない行は捨てる（null を返す） */
export function normalizeViewRow(raw: RawView): LiquidityLatestRow | null {
  const id = typeof raw.account_id === "string" ? raw.account_id : "";
  if (!id) return null;
  const f = typeof raw.freshness === "string" && FRESHNESS.has(raw.freshness) ? (raw.freshness as Freshness) : "unknown";
  return {
    account_id: id,
    name: typeof raw.name === "string" && raw.name ? raw.name : id,
    kind: typeof raw.kind === "string" ? raw.kind : "",
    sort_order: toNum(raw.sort_order) ?? 100,
    count_in_assets: typeof raw.count_in_assets === "boolean" ? raw.count_in_assets : null,
    as_of: typeof raw.as_of === "string" ? raw.as_of : null,
    balance_jpy: toNum(raw.balance_jpy),
    source: typeof raw.source === "string" ? raw.source : null,
    source_fetched_at: typeof raw.source_fetched_at === "string" ? raw.source_fetched_at : null,
    freshness: f,
  };
}

type LegacyAccount = { id: string; name: string; kind?: string | null; sort_order?: number | null };
type LegacySnap = { account_id: string; as_of: string; balance_jpy: number | string | null; source?: string | null };

/** 従来の読み方（口座の一覧＋as_of の新しい順の行）から、view と同じ形の「口座ごとの最新1行」を作る */
export function legacyLatest(accounts: LegacyAccount[], snaps: LegacySnap[]): LiquidityLatestRow[] {
  const latest = new Map<string, LegacySnap>();
  for (const s of snaps) if (!latest.has(s.account_id)) latest.set(s.account_id, s);
  return accounts.map((a) => {
    const s = latest.get(a.id);
    return {
      account_id: a.id,
      name: a.name,
      kind: a.kind ?? "",
      sort_order: a.sort_order ?? 100,
      count_in_assets: true,
      as_of: s?.as_of ?? null,
      balance_jpy: s ? toNum(s.balance_jpy) : null,
      source: s?.source ?? null,
      source_fetched_at: null,
      freshness: s ? "legacy" : "none",
    };
  });
}

/**
 * 口座ごとの最新の残高を読む。view が読めれば view、読めなければ従来の読み方。
 * 戻り値の fromView が false の間は、古さ・未決の表示は出ない（今までの見え方）。
 */
export async function loadLiquidityLatest(sb: Sb): Promise<{ rows: LiquidityLatestRow[]; fromView: boolean }> {
  try {
    const res = await sb
      .from("liquidity_latest")
      .select("account_id, name, kind, sort_order, count_in_assets, as_of, balance_jpy, source, source_fetched_at, freshness")
      .order("sort_order");
    if (!res.error && Array.isArray(res.data)) {
      const rows = (res.data as RawView[]).map(normalizeViewRow).filter((r): r is LiquidityLatestRow => r !== null);
      if (rows.length > 0) return { rows, fromView: true };
    }
  } catch {
    /* view が無い・読めない: 従来の読み方へ */
  }
  const [acc, snaps] = await Promise.all([
    sb.from("liquidity_accounts").select("id, name, kind, sort_order").eq("active", true).order("sort_order"),
    sb.from("liquidity_snapshots").select("account_id, as_of, balance_jpy, source").order("as_of", { ascending: false }).limit(80),
  ]);
  return { rows: legacyLatest((acc.data ?? []) as LegacyAccount[], (snaps.data ?? []) as LegacySnap[]), fromView: false };
}

/** "2026-12-09T10:00:00+09:00" や "2026-12-09" → 12/9（日本時間の日付） */
export function fmtMonthDay(iso: string | null | undefined): string | null {
  if (!iso) return null;
  const d = /^\d{4}-\d{2}-\d{2}$/.test(iso) ? new Date(`${iso}T00:00:00+09:00`) : new Date(iso);
  if (Number.isNaN(d.getTime())) return null;
  const jst = new Date(d.getTime() + 9 * 3600_000);
  return `${jst.getUTCMonth() + 1}/${jst.getUTCDate()}`;
}

/** 取れた時刻の日（日本時間の YYYY-MM-DD）。無ければ null */
export function fetchedDayJst(iso: string | null | undefined): string | null {
  if (!iso) return null;
  const d = /^\d{4}-\d{2}-\d{2}$/.test(iso) ? new Date(`${iso}T00:00:00+09:00`) : new Date(iso);
  if (Number.isNaN(d.getTime())) return null;
  return new Date(d.getTime() + 9 * 3600_000).toISOString().slice(0, 10);
}

/** 残高の「◯/◯ 時点」。取れた時刻があればその日、無ければ記録の日。 */
export function asOfLabel(r: Pick<LiquidityLatestRow, "as_of" | "source_fetched_at">): string | null {
  const md = fmtMonthDay(r.source_fetched_at) ?? fmtMonthDay(r.as_of);
  return md ? `${md} 時点` : null;
}

/** 古さ・未決の添え書き。出す物が無ければ null（fresh・legacy・none） */
export function freshnessNote(r: Pick<LiquidityLatestRow, "freshness" | "count_in_assets">, fromView = true): string | null {
  if (!fromView) return null;
  const parts: string[] = [];
  if (r.freshness === "stale") parts.push("古い");
  else if (r.freshness === "unknown") parts.push("取れた時刻不明");
  if (r.count_in_assets === null) parts.push("未決・合計の外");
  else if (r.count_in_assets === false) parts.push("合計の外");
  return parts.length ? parts.join("・") : null;
}

/** 画面用の1行ぶんの添え書き: 「12/9 時点（古い）」 */
export function liquidityStamp(r: LiquidityLatestRow, fromView = true): string {
  const at = asOfLabel(r) ?? "時点不明";
  const note = freshnessNote(r, fromView);
  return note ? `${at}（${note}）` : at;
}

export type LiquiditySummary = {
  /** 合計（count_in_assets が true で残高のある口座だけ） */
  totalJpy: number;
  countedN: number;
  /** 合計に入れている口座のうち、古い・取れた時刻不明の数 */
  staleN: number;
  unknownTimeN: number;
  /** 未決（count_in_assets が null）の口座数。合計の外 */
  undecidedN: number;
};

export function summarizeLiquidity(rows: LiquidityLatestRow[]): LiquiditySummary {
  const s: LiquiditySummary = { totalJpy: 0, countedN: 0, staleN: 0, unknownTimeN: 0, undecidedN: 0 };
  for (const r of rows) {
    if (r.count_in_assets === null && r.balance_jpy != null) s.undecidedN += 1;
    if (r.count_in_assets !== true || r.balance_jpy == null) continue;
    s.totalJpy += r.balance_jpy;
    s.countedN += 1;
    if (r.freshness === "stale") s.staleN += 1;
    if (r.freshness === "unknown") s.unknownTimeN += 1;
  }
  return s;
}

/** 「うち古い残高 N 口座」「未決 N 口座（合計の外）」の添え書き。無ければ null */
export function summaryNote(s: LiquiditySummary, fromView = true): string | null {
  if (!fromView) return null;
  const parts: string[] = [];
  const old = s.staleN + s.unknownTimeN;
  if (old > 0) parts.push(`うち古い・時刻不明の残高 ${old} 口座`);
  if (s.undecidedN > 0) parts.push(`未決 ${s.undecidedN} 口座（合計の外）`);
  return parts.length ? parts.join("／") : null;
}

/** 家計 B/S の合成（composeHouseholdBs）に渡す形。view から読めた時だけ、古さ・合計に入れるかを付ける */
export function toBsInputs(rows: LiquidityLatestRow[], fromView: boolean) {
  return {
    liquiditySnaps: rows
      .filter((r) => r.balance_jpy != null && r.as_of)
      .map((r) => ({
        account_id: r.account_id,
        as_of: r.as_of as string,
        balance_jpy: r.balance_jpy as number,
        ...(fromView
          ? { count_in_assets: r.count_in_assets, freshness: r.freshness, source_fetched_at: r.source_fetched_at }
          : {}),
      })),
    liquidityLabels: new Map(rows.map((r) => [r.account_id, r.name] as [string, string])),
  };
}
