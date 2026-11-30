/**
 * /rent-step の「物件別の号室一覧」。
 * 値（物件名・金額・契約期間）はコードに持たず、sync_meta の 1 行（value は JSON 文字列）から読む。
 * 段の判定・入金フォロー下書き（watch_status の rent_step）には混ぜない。
 */

export const RENT_STEP_PROPERTY_UNITS_KEY = "rent_step_property_units";

export type NextOffer = {
  confirmed: boolean;
  rent: number | null;
  year1_rent: number | null;
  year1_label: string | null;
  common_fee: number | null;
  town_fee: number | null;
  catv_fee: number | null;
  parking_fee: number | null;
};

export type PropertyUnit = {
  room: string;
  status: "occupied" | "vacant" | null;
  rent: number | null;
  common_fee: number | null;
  town_fee: number | null;
  catv_fee: number | null;
  /** 0 は「駐車場なし」、null は不明 */
  parking_fee: number | null;
  total: number | null;
  layout: string | null;
  area_sqm: number | null;
  /** 当初の賃貸借契約書の期間（更新後の期間ではない） */
  contract_start: string | null;
  contract_end: string | null;
  move_in: string | null;
  /** 退去予定の年月（YYYY-MM） */
  move_out_plan: string | null;
  next_offer: NextOffer | null;
};

export type PropertyBlock = {
  property_id: string;
  title: string;
  manager: string | null;
  amounts_as_of: string | null;
  source: string | null;
  blank_note: string | null;
  units: PropertyUnit[];
};

export type ParsedPropertyUnits =
  | { ok: true; properties: PropertyBlock[] }
  | { ok: false; error: string };

function obj(v: unknown): Record<string, unknown> | null {
  return v && typeof v === "object" && !Array.isArray(v)
    ? (v as Record<string, unknown>)
    : null;
}

function str(v: unknown): string | null {
  return typeof v === "string" && v.trim() ? v.trim() : null;
}

function num(v: unknown): number | null {
  return typeof v === "number" && Number.isFinite(v) ? v : null;
}

function parseOffer(v: unknown): NextOffer | null {
  const o = obj(v);
  if (!o) return null;
  return {
    // 明示的に true でなければ「案・未確定」扱い
    confirmed: o.confirmed === true,
    rent: num(o.rent),
    year1_rent: num(o.year1_rent),
    year1_label: str(o.year1_label),
    common_fee: num(o.common_fee),
    town_fee: num(o.town_fee),
    catv_fee: num(o.catv_fee),
    parking_fee: num(o.parking_fee),
  };
}

function parseUnit(v: unknown): PropertyUnit | null {
  const u = obj(v);
  const room = str(u?.room);
  if (!u || !room) return null;
  return {
    room,
    status:
      u.status === "occupied" || u.status === "vacant" ? u.status : null,
    rent: num(u.rent),
    common_fee: num(u.common_fee),
    town_fee: num(u.town_fee),
    catv_fee: num(u.catv_fee),
    parking_fee: num(u.parking_fee),
    total: num(u.total),
    layout: str(u.layout),
    area_sqm: num(u.area_sqm),
    contract_start: str(u.contract_start),
    contract_end: str(u.contract_end),
    move_in: str(u.move_in),
    move_out_plan: str(u.move_out_plan),
    next_offer: parseOffer(u.next_offer),
  };
}

/** 行が無い（undefined / null）場合は空。形が違う場合は「該当なし」にせず失敗を返す。 */
export function parsePropertyUnits(
  raw: string | null | undefined,
): ParsedPropertyUnits {
  if (raw == null) return { ok: true, properties: [] };
  let data: unknown;
  try {
    data = JSON.parse(raw);
  } catch {
    return { ok: false, error: "JSON として読めません" };
  }
  const root = obj(data);
  if (!root || root.version !== 1 || !Array.isArray(root.properties)) {
    return { ok: false, error: "想定した形式ではありません" };
  }
  const properties: PropertyBlock[] = [];
  for (const item of root.properties) {
    const p = obj(item);
    const id = str(p?.property_id);
    const title = str(p?.title);
    if (!p || !id || !title || !Array.isArray(p.units)) {
      return { ok: false, error: "物件の必須項目が欠けています" };
    }
    const units: PropertyUnit[] = [];
    for (const rawUnit of p.units) {
      const unit = parseUnit(rawUnit);
      if (!unit) return { ok: false, error: "号室番号の無い行があります" };
      units.push(unit);
    }
    properties.push({
      property_id: id,
      title,
      manager: str(p.manager),
      amounts_as_of: str(p.amounts_as_of),
      source: str(p.source),
      blank_note: str(p.blank_note),
      units,
    });
  }
  return { ok: true, properties };
}

export function formatMonth(ym: string | null): string | null {
  const m = ym?.match(/^(\d{4})-(\d{2})$/);
  return m ? `${m[1]}年${Number(m[2])}月` : ym;
}

export function unitStatusLabel(u: PropertyUnit): string {
  if (u.status === "vacant") return "空室";
  if (u.status !== "occupied") return "—";
  const out = formatMonth(u.move_out_plan);
  return out ? `入居中・${out}退去予定` : "入居中";
}

/** 全室の合計が揃っているときだけ足す（欠けがあれば null） */
export function sumTotals(units: PropertyUnit[]): number | null {
  if (units.length === 0 || units.some((u) => u.total == null)) return null;
  return units.reduce((s, u) => s + (u.total as number), 0);
}
