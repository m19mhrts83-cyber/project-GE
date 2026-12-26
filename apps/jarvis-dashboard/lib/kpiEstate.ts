/**
 * KPI ボード 7枚目「大家業とお金」（アイテム592・2026-12-25 松野さん）— 大きな数字の札だけを作る純関数。読むだけ。
 *
 * 決まり:
 * - 札は 6つまで。グラフ・表は置かない（推移の線も出さない）。札を押すと元の画面へ飛ぶ。
 * - 数字は全部、実行時に記録から読む（lib/kpiEstateLoad.ts）。ここに金額・物件名・取引先名は書かない。
 * - 札ごとに「いつの値か」を小さく出す。読めない・記録が無い数字は 0 にせず「元なし」（未取得）の札にする。
 * - 赤・黄の行（松野さんの番）は増やさない。この枚の札は見るだけ。
 */
import { deltaLine, kpiSignal, type KpiCard } from "./kpi.ts";
import { NO_SOURCE, splitValue, type Ban } from "./kpiBoards.ts";

export const ESTATE_MAX = 6;
/** 未取得の札の「いつの値か」 */
export const ESTATE_MISSING = "未取得";

/** 段階（kurashift_re_deals.stage）。見送り（passed）は数えない。apps/trade-desk/lib/reDealStage.ts と同じ並び・呼び名 */
export const STAGE_LABEL: Record<string, string> = {
  candidate: "候補",
  inquiry: "問い合わせ中",
  replied: "返事あり",
  researching: "調べ中",
  viewing: "内見",
  offer: "買付",
  loan: "融資",
  closing: "決済",
};
export const ESTATE_STAGES = Object.keys(STAGE_LABEL);

/** 札にまとめる段階の組（3つ） */
export const STAGE_GROUPS: { id: string; label: string; stages: string[] }[] = [
  { id: "candidate", label: "候補の物件", stages: ["candidate"] },
  { id: "working", label: "問い合わせ〜内見の物件", stages: ["inquiry", "replied", "researching", "viewing"] },
  { id: "closing", label: "買付〜決済の物件", stages: ["offer", "loan", "closing"] },
];

/* ---------- 15%の検算（修繕後利回り） ---------- */

/** 検算に使う項目（kurashift_re_deal_field_values.field_id）。apps/trade-desk/lib/reDealFields.ts と同じ */
export const CLOSING_COST_PARTS = [
  "closing_cost_registration_man",
  "closing_cost_brokerage_man",
  "closing_cost_acquisition_tax_man",
  "closing_cost_property_tax_man",
  "closing_cost_fire_insurance_man",
  "closing_cost_disposal_man",
];
export const YIELD_FIELDS = ["rent_basis_man", "offer_plan_man", "repair_cost_real_man", "closing_costs_man", ...CLOSING_COST_PARTS];
/** 線（%）。年家賃 ÷（指値の案＋修繕の実費＋諸費用） */
export const YIELD_LINE_PCT = 15;

export type FieldRow = { deal_id: string; field_id: string; value_text?: string | null; value_number?: number | string | null; updated_at?: string | null };

function numberOf(r: FieldRow | undefined): number | null {
  if (!r) return null;
  const raw = r.value_number ?? r.value_text;
  if (raw == null) return null;
  const t = String(raw).replace(/,/g, "").trim();
  if (t === "") return null;
  const n = Number(t);
  return Number.isFinite(n) ? n : null;
}

/**
 * 1件の物件の修繕後利回り（%）。trade-desk の yieldAfterRepairCheck と同じ式。
 * 諸費用は内訳が1つでもあれば内訳の合計、無ければ手で入れた合計。足りない項目があれば null（0 として扱わない）。
 */
export function yieldPct(rows: FieldRow[]): number | null {
  const m = new Map(rows.map((r) => [r.field_id, r]));
  const rent = numberOf(m.get("rent_basis_man"));
  const offer = numberOf(m.get("offer_plan_man"));
  const repair = numberOf(m.get("repair_cost_real_man"));
  const parts = CLOSING_COST_PARTS.map((id) => numberOf(m.get(id))).filter((n): n is number => n != null);
  const cost = parts.length ? parts.reduce((a, b) => a + b, 0) : numberOf(m.get("closing_costs_man"));
  if (rent == null || offer == null || repair == null || cost == null || offer + repair + cost <= 0) return null;
  return Math.round(((rent * 12) / (offer + repair + cost)) * 1000) / 10;
}

export type YieldSum = { checked: number; over: number; latest: string | null };

/** 物件ごとに検算し、検算できた件数・線を越えた件数・一番新しい記録の時刻を返す。skip＝見送った物件の id（数えない） */
export function yieldSummary(rows: FieldRow[], skip: Set<string> = new Set()): YieldSum {
  const byDeal = new Map<string, FieldRow[]>();
  for (const r of rows) {
    if (skip.has(r.deal_id)) continue;
    byDeal.set(r.deal_id, [...(byDeal.get(r.deal_id) ?? []), r]);
  }
  let checked = 0;
  let over = 0;
  let latest: string | null = null;
  for (const list of byDeal.values()) {
    const pct = yieldPct(list);
    if (pct == null) continue;
    checked += 1;
    if (pct >= YIELD_LINE_PCT) over += 1;
    for (const r of list) if (r.updated_at && (!latest || r.updated_at > latest)) latest = r.updated_at;
  }
  return { checked, over, latest };
}

/* ---------- 札 ---------- */

export type EstateInput = {
  /** 段階ごとの件数。null＝読めなかった */
  stages: { counts: Record<string, number>; lastMoved: string | null } | null;
  /** 今週（月曜から）案件の表に入った件数。null＝読めなかった */
  week: { all: number; kept: number; weekStart: string } | null;
  /** 15%の検算。null＝読めなかった */
  yields: YieldSum | null;
  /** 月 CF のカード（lib/kpiLoad.ts の landlord_cf）。無ければ未取得 */
  cf: KpiCard | undefined;
  /** 読んだ時刻（ms） */
  now: number;
  /** 飛び先 */
  href: { pipeline: string; intake: string; finance: string };
};

const fmt = (ms: number, o: Intl.DateTimeFormatOptions) => new Intl.DateTimeFormat("ja-JP", { timeZone: "Asia/Tokyo", ...o }).format(ms);
/** 「12/25」 */
export const mdJst = (iso: string | number) => fmt(typeof iso === "number" ? iso : Date.parse(iso), { month: "numeric", day: "numeric" });
/** 「12/25 09:05」 */
export const mdhmJst = (ms: number) => fmt(ms, { month: "numeric", day: "numeric", hour: "2-digit", minute: "2-digit" });

const missing = (label: string, note: string, href: string | null): Ban => ({ label, value: NO_SOURCE, unit: "", sig: "none", note, spark: [], goal: null, href, asOf: ESTATE_MISSING });

/**
 * 札を並べる（6つまで）: 段階の組 3つ・今週入った物件・15%を越えた物件・月 CF。
 * 量の札は状態の色を付けない（灰）。月 CF だけ、元のカードの色（目標に対する状態）をそのまま使う。
 */
export function estateTiles(i: EstateInput): Ban[] {
  const read = `${mdhmJst(i.now)} に読んだ値`;
  const out: Ban[] = [];
  for (const g of STAGE_GROUPS) {
    if (!i.stages) {
      out.push(missing(g.label, "段階の記録を読めませんでした", i.href.pipeline));
      continue;
    }
    const c = i.stages.counts;
    const n = g.stages.reduce((a, s) => a + (c[s] ?? 0), 0);
    out.push({
      label: g.label,
      value: String(n),
      unit: "件",
      sig: "none",
      note: g.stages.length > 1 ? g.stages.map((s) => `${STAGE_LABEL[s]} ${c[s] ?? 0}`).join("・") : "段階が「候補」の物件",
      spark: [],
      goal: null,
      href: i.href.pipeline,
      asOf: `${read}${i.stages.lastMoved ? `・段階が最後に動いた日 ${mdJst(i.stages.lastMoved)}` : ""}`,
    });
  }
  out.push(
    i.week
      ? {
          label: "今週入った物件",
          value: String(i.week.all),
          unit: "件",
          sig: "none",
          note: `うち見送らず残っている ${i.week.kept}件`,
          spark: [],
          goal: null,
          href: i.href.intake,
          asOf: `${read}・今週（${mdJst(`${i.week.weekStart}T00:00:00+09:00`)} 月曜から）`,
        }
      : missing("今週入った物件", "案件の表を読めませんでした", i.href.intake),
  );
  const label15 = `${YIELD_LINE_PCT}%を越えた物件`;
  out.push(
    !i.yields
      ? missing(label15, "検算の記録を読めませんでした", i.href.pipeline)
      : !i.yields.checked
        ? // 検算の記録が1件も無い時は 0件と出さない（越えた物件が無い、とは言えない）
          missing(label15, "修繕後利回りを検算できた物件がまだ無い", i.href.pipeline)
        : {
            label: label15,
            value: String(i.yields.over),
            unit: "件",
            sig: "none",
            note: `修繕後利回りを検算できた ${i.yields.checked}件のうち`,
            spark: [],
            goal: null,
            href: i.href.pipeline,
            asOf: `${read}${i.yields.latest ? `・検算の記録の最新 ${mdJst(i.yields.latest)}` : ""}`,
          },
  );
  out.push(cfTile(i.cf, i.href.finance));
  return out.slice(0, ESTATE_MAX);
}

/** 月 CF の札。月と、財務の写しの時刻（カードの鮮度）を「いつの値か」に出す。推移の線は出さない */
export function cfTile(c: KpiCard | undefined, href: string): Ban {
  const label = "大家業の月 CF（法人＋個人）";
  if (!c || c.num == null || c.state === "unconnected" || c.state === "preparing") return missing(label, "手残りの記録が無い", href);
  const ym = c.sparkDates?.length ? c.sparkDates[c.sparkDates.length - 1] : null;
  const d = deltaLine(c);
  const fresh = (c.freshness ?? "").trim();
  return {
    label,
    ...splitValue(c.value),
    sig: kpiSignal(c),
    note: [d?.text.replace(/^（|）$/g, ""), /一部の記録だけ/.test(c.valueLabel ?? "") ? "一部の記録だけ" : null].filter(Boolean).join("・") || null,
    spark: [],
    goal: null,
    href,
    asOf: [ym ? `${ym} の月（済んだ月の最新）` : null, fresh && fresh !== "—" ? fresh : null].filter(Boolean).join("・") || "いつの値か分からない",
  };
}

/** 結論の1行。数えた数だけで作る（AI は呼ばない）。読めなかった時はそう書く */
export function estateConclusion(i: Pick<EstateInput, "stages" | "week">): string {
  const s = i.stages;
  const head = s
    ? (() => {
        const n = STAGE_GROUPS.map((g) => g.stages.reduce((a, x) => a + (s.counts[x] ?? 0), 0));
        return `進めている物件は ${n[0] + n[1] + n[2]}件（候補 ${n[0]}・問い合わせ〜内見 ${n[1]}・買付〜決済 ${n[2]}）。`;
      })()
    : "物件の段階は読めませんでした。";
  return `${head}${i.week ? `今週入ったのは ${i.week.all}件。` : ""}`;
}
