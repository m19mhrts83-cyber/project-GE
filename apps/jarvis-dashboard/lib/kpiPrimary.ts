/**
 * /kpi の1枚目（要対応）の上段: 主要 KPI の札と、要対応の行との紐付け（アイテム592・2027-01-02 松野さん）。
 * 「主要な KPI の数字で対象を変えながら、要マークのところを見て対応する」ための純関数。読むだけ。
 *
 * 決まり:
 * - 主要 KPI＝テーマの枚の大きな数字に使っているカード（lib/kpiBoards.ts の PRIMARY_KPIS）。
 * - 札には 実績・期待値（カードの数の目標 goal）・差・値の日付 を出す。数は実行時にカード（記録から読んだ物）から取る。
 * - 数の目標が無いカードは推測で埋めず「期待値 未設定」。差も出さない。
 * - 「要」の印＝期待値から外れている（カードの判定が目標割れ）。元が無い数字には付けない（0 と偽らない）。
 * - 要対応の行 → KPI は、行の元のカード（rowCardId）。元のカードが無い行（任せる候補・段を進める問い）は「紐付けなし」。
 * - 絞り込みは URL の ?k=<カードの id>（紐付けなしは ?k=none）。知らない値は「すべて」として扱う。
 */
import { kpiSignal, type KpiCard, type KpiSignal } from "./kpi.ts";
import { NO_SOURCE, PRIMARY_KPIS, rowCardId, splitValue, tileName, type ThemeBoardId, type TurnItem, isMine } from "./kpiBoards.ts";

/** 紐付けなしの行を選ぶ時の ?k= の値 */
export const UNLINKED = "none";
export const UNLINKED_LABEL = "紐付けなし";
export const NO_GOAL = "期待値 未設定";

export type PrimaryTile = {
  id: string;
  label: string;
  board: ThemeBoardId;
  /** 実績（数字の部分と単位）。元が無ければ「元なし」 */
  value: string;
  unit: string;
  /** 期待値（目標）の字。無ければ null（画面は「期待値 未設定」） */
  goal: string | null;
  /** 期待値との差（「+2件」「−3.5pt」）。出せなければ null */
  gap: string | null;
  /** 差が悪い向きか（true＝期待値から外れている） */
  off: boolean;
  /** 「要」の印（期待値から外れている） */
  need: boolean;
  /** 値の日付（カードの鮮度の字。無ければ null） */
  asOf: string | null;
  sig: KpiSignal;
  /** 元が無い（未接続・準備中・カードが無い） */
  missing: boolean;
  /** この KPI に紐付く要対応（松野さんの番の数・担当が持っている数） */
  mine: number;
  tantou: number;
};

const noSource = (c: KpiCard | undefined) => !c || c.state === "unconnected" || c.state === "preparing";

const fmt = (n: number, digits: number) => n.toLocaleString("ja-JP", { maximumFractionDigits: digits, minimumFractionDigits: 0 });

/** 期待値の字（数の目標がある時だけ） */
export function goalText(c: Pick<KpiCard, "goal" | "unit" | "digits">): string | null {
  if (c.goal == null || !Number.isFinite(c.goal)) return null;
  return `${fmt(c.goal, c.digits ?? 1)}${c.unit ?? ""}`;
}

/** 期待値との差（実績−期待値）。% は pt。向き（better）が無い時は、悪い向きを決めない（off=false） */
export function gapOf(c: Pick<KpiCard, "num" | "goal" | "unit" | "digits" | "better">): { text: string; off: boolean } | null {
  if (c.num == null || c.goal == null || !Number.isFinite(c.num) || !Number.isFinite(c.goal)) return null;
  const d = c.num - c.goal;
  const digits = c.digits ?? 1;
  const unit = c.unit === "%" ? "pt" : c.unit ?? "";
  const r = Number(d.toFixed(digits));
  const text = r === 0 ? `±0${unit}` : `${r > 0 ? "+" : "−"}${fmt(Math.abs(r), digits)}${unit}`;
  const off = c.better === "down" ? r > 0 : c.better === "up" ? r < 0 : false;
  return { text, off };
}

/** 行 → 紐付く KPI（カード）の id。元のカードが無ければ null＝紐付けなし */
export const kpiOf = (item: Pick<TurnItem, "id">): string | null => rowCardId(item.id);

/** 上段の主要 KPI の札（PRIMARY_KPIS の順）。items は押したボタンを効かせた後の一覧 */
export function primaryTiles(cards: KpiCard[], items: TurnItem[]): PrimaryTile[] {
  const byId = new Map(cards.map((c) => [c.id, c]));
  return PRIMARY_KPIS.map(({ id, label, board }) => {
    const c = byId.get(id);
    const linked = items.filter((i) => kpiOf(i) === id);
    const counts = { mine: linked.filter(isMine).length, tantou: linked.filter((i) => i.turn === "tantou").length };
    if (!c || noSource(c))
      return { id, label, board, value: NO_SOURCE, unit: "", goal: c ? goalText(c) : null, gap: null, off: false, need: false, asOf: c ? dateText(c) : null, sig: "none" as KpiSignal, missing: true, ...counts };
    const gap = gapOf(c);
    const goal = goalText(c);
    const off = gap?.off ?? false;
    return {
      id,
      label,
      board,
      ...splitValue(c.value),
      goal,
      gap: gap?.text ?? null,
      off,
      // 数の目標がある物だけ「期待値から外れている」と言える（目標が無い物は推測で要を付けない）
      need: goal != null && (off || c.state === "behind"),
      asOf: dateText(c),
      sig: kpiSignal(c),
      missing: false,
      ...counts,
    };
  });
}

function dateText(c: Pick<KpiCard, "freshness">): string | null {
  const t = (c.freshness ?? "").trim();
  return t && t !== "—" ? t : null;
}

/** 期待値が記録に無い主要 KPI（松野さんに聞く材料） */
export function missingGoals(tiles: PrimaryTile[]): { id: string; label: string }[] {
  return tiles.filter((t) => t.goal == null).map(({ id, label }) => ({ id, label }));
}

/** ?k= の値を確かめる。主要 KPI・要対応の行の元のカード・紐付けなしのどれでもなければ null（すべて） */
export function kpiParam(k: string | null | undefined, items: TurnItem[]): string | null {
  if (!k) return null;
  if (k === UNLINKED) return items.some((i) => kpiOf(i) == null) ? UNLINKED : null;
  if (PRIMARY_KPIS.some((p) => p.id === k)) return k;
  return items.some((i) => kpiOf(i) === k) ? k : null;
}

/** 選んだ KPI に紐付く行だけ。null は全部 */
export function filterByKpi(items: TurnItem[], k: string | null): TurnItem[] {
  if (!k) return items;
  return items.filter((i) => (k === UNLINKED ? kpiOf(i) == null : kpiOf(i) === k));
}

/** 行に出す「効く KPI」の札の字。主要 KPI はその見出し、ほかはカードの名前、元が無ければ「紐付けなし」 */
export function kpiLabelOf(item: Pick<TurnItem, "id">, cards: KpiCard[]): string {
  const id = kpiOf(item);
  if (id == null) return UNLINKED_LABEL;
  const p = PRIMARY_KPIS.find((x) => x.id === id);
  if (p) return p.label;
  const c = cards.find((x) => x.id === id);
  return c ? tileName(c) : id;
}

export type OtherChip = { id: string; label: string; mine: number; tantou: number };

/**
 * 主要 KPI の札に入らない要対応の行の行き先（小さな札）。主要でない数字から来た行と、紐付けなしの行。
 * どの行も上段のどれか1つの札で選べるようにする（見落としを作らない）。
 */
export function otherChips(items: TurnItem[], cards: KpiCard[]): OtherChip[] {
  const primary = new Set(PRIMARY_KPIS.map((p) => p.id));
  const out = new Map<string, OtherChip>();
  for (const i of items) {
    const id = kpiOf(i) ?? UNLINKED;
    if (primary.has(id)) continue;
    const chip = out.get(id) ?? { id, label: id === UNLINKED ? UNLINKED_LABEL : kpiLabelOf(i, cards), mine: 0, tantou: 0 };
    if (isMine(i)) chip.mine += 1;
    else if (i.turn === "tantou") chip.tantou += 1;
    out.set(id, chip);
  }
  // 紐付けなしは最後
  return [...out.values()].sort((a, b) => (a.id === UNLINKED ? 1 : 0) - (b.id === UNLINKED ? 1 : 0));
}

/** 札を押した先。選んでいる札をもう一度押すと「すべて」に戻る。ほかの URL の値（audit）は残す */
export function kpiHref(k: string | null, current: string | null, keep: Record<string, string | undefined> = {}): string {
  const q = new URLSearchParams();
  for (const [key, v] of Object.entries(keep)) if (v) q.set(key, v);
  if (k && k !== current) q.set("k", k);
  const s = q.toString();
  return s ? `/kpi?${s}` : "/kpi";
}

/** 選んでいる KPI の見出し（絞り込みの1行に出す） */
export function kpiTitle(k: string | null, cards: KpiCard[]): string | null {
  if (!k) return null;
  if (k === UNLINKED) return UNLINKED_LABEL;
  return kpiLabelOf({ id: k }, cards);
}
