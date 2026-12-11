/**
 * 物件の一次調査ログの地図（アイテム365 1週目）: 絞り込み・市区町村ごとの集計・地図の投影。
 * 画面は app/property-map/page.tsx。データは v_re_prop_latest / v_re_prop_history（service_role）。
 * 地図の材料は国土数値情報の行政区域（N03 2025・愛知・岐阜・三重を簡略化）の静的ファイル。有料の地図 API は使わない。
 */

export type LatestRow = {
  property_id: string;
  address_raw: string;
  pref_code: string;
  pref_name: string;
  muni_code: string | null;
  city_name: string | null;
  ward_name: string | null;
  town: string | null;
  block: string | null;
  addr_precision: "lot" | "chome" | "town" | "city";
  lat: number | null;
  lon: number | null;
  property_type: string;
  structure: string | null;
  built_ym: string | null;
  land_m2: number | null;
  bldg_m2: number | null;
  /** 対象エリアの表（re_target_areas）から view が出す。unknown＝自治体コードが取れず決められない */
  scope: "target" | "reference" | "unknown";
  scope_is_draft: boolean;
  is_test: boolean;
  first_observed_at: string;
  obs_count: number;
  observed_at: string | null;
  asking_price_jpy: number | null;
  verdict: "ask" | "hold" | "pass" | null;
  verdict_reason: string | null;
  listing_url: string | null;
};

export type HistoryRow = {
  property_id: string;
  obs_id: number;
  observed_at: string;
  kind: string;
  asking_price_jpy: number | null;
  price_diff_jpy: number | null;
  verdict: string;
  prev_verdict: string | null;
  verdict_reason: string | null;
  field_sources: Record<string, { deal_id?: string; column?: string; basis?: string }>;
};

export type Filters = { pref: string; month: string; price: string; verdict: string; type: string; scope: string };

export const VERDICT_LABEL: Record<string, string> = { ask: "聞く", hold: "保留", pass: "見送り" };
export const TYPE_LABEL: Record<string, string> = {
  kodate: "戸建",
  ap: "アパート",
  mansion_1: "1棟マンション",
  kubun: "区分",
  land: "土地",
  other: "未分類",
};
/** 対象＝買付の対象エリアの一覧の中、参考＝その外（12/11 松野さん決定）。一覧は re_target_areas */
export const SCOPE_LABEL: Record<string, string> = { target: "対象", reference: "参考", unknown: "未判定" };
export const PREF_LABEL: Record<string, string> = { "23": "愛知県", "21": "岐阜県", "24": "三重県" };
export const PRECISION_LABEL: Record<string, string> = { lot: "番地まで", chome: "丁目まで", town: "町・字まで", city: "市区まで" };
export const PRICE_BANDS: { key: string; label: string; min: number; max: number }[] = [
  { key: "u500", label: "500万未満", min: 0, max: 5_000_000 },
  { key: "500-1000", label: "500〜1,000万", min: 5_000_000, max: 10_000_000 },
  { key: "1000-2000", label: "1,000〜2,000万", min: 10_000_000, max: 20_000_000 },
  { key: "o2000", label: "2,000万以上", min: 20_000_000, max: Number.POSITIVE_INFINITY },
];

const pick = (v: string | string[] | undefined) => (Array.isArray(v) ? v[0] : v) ?? "";

export function parseFilters(sp: Record<string, string | string[] | undefined>): Filters {
  const f = { pref: pick(sp.pref), month: pick(sp.month), price: pick(sp.price), verdict: pick(sp.verdict), type: pick(sp.type), scope: pick(sp.scope) };
  return {
    pref: f.pref in PREF_LABEL ? f.pref : "",
    month: /^\d{4}-\d{2}$/.test(f.month) ? f.month : "",
    price: PRICE_BANDS.some((b) => b.key === f.price) ? f.price : "",
    verdict: f.verdict in VERDICT_LABEL ? f.verdict : "",
    type: f.type in TYPE_LABEL ? f.type : "",
    scope: f.scope in SCOPE_LABEL ? f.scope : "",
  };
}

/** JST の年月（YYYY-MM） */
export function jstMonth(iso: string): string {
  const d = new Date(new Date(iso).getTime() + 9 * 3600 * 1000);
  return d.toISOString().slice(0, 7);
}

export function monthsOf(history: HistoryRow[]): string[] {
  return [...new Set(history.map((h) => jstMonth(h.observed_at)))].sort().reverse();
}

/**
 * 絞り込み。調査月は「その月に調査（初回・再調査・価格変更）があった物件」。
 * 価格帯・判定はその物件の最新の時点で見る。価格が空の物件は価格帯を選ぶと外れる（0 として扱わない）。
 */
export function applyFilters(rows: LatestRow[], history: HistoryRow[], f: Filters): LatestRow[] {
  const inMonth = f.month
    ? new Set(history.filter((h) => jstMonth(h.observed_at) === f.month).map((h) => h.property_id))
    : null;
  const band = PRICE_BANDS.find((b) => b.key === f.price);
  return rows.filter((r) => {
    if (f.pref && r.pref_code !== f.pref) return false;
    if (inMonth && !inMonth.has(r.property_id)) return false;
    if (band) {
      if (r.asking_price_jpy == null) return false;
      if (r.asking_price_jpy < band.min || r.asking_price_jpy >= band.max) return false;
    }
    if (f.verdict && r.verdict !== f.verdict) return false;
    if (f.type && r.property_type !== f.type) return false;
    if (f.scope && r.scope !== f.scope) return false;
    return true;
  });
}

/** 市区町村（政令市は区）ごとの件数 */
export function countByMuni(rows: LatestRow[]): Map<string, number> {
  const m = new Map<string, number>();
  for (const r of rows) if (r.muni_code) m.set(r.muni_code, (m.get(r.muni_code) ?? 0) + 1);
  return m;
}

/** 地図に点を打つのは番地まである物件だけ（町名止まりは点にしない） */
export function mapPoints(rows: LatestRow[]): LatestRow[] {
  return rows.filter((r) => r.addr_precision === "lot" && r.lat != null && r.lon != null);
}

export function median(xs: number[]): number | null {
  const s = xs.filter((x) => Number.isFinite(x)).sort((a, b) => a - b);
  if (!s.length) return null;
  const i = Math.floor(s.length / 2);
  return s.length % 2 ? s[i] : (s[i - 1] + s[i]) / 2;
}

export function man(jpy: number | null | undefined): string {
  if (jpy == null) return "—";
  return `${Math.round(jpy / 10_000).toLocaleString("ja-JP")}万`;
}

// --- 地図（等距円筒・中心緯度で横を縮める簡単な投影。SVG で描く） ---------------------

type Ring = number[][];
type Geom = { type: "Polygon"; coordinates: Ring[] } | { type: "MultiPolygon"; coordinates: Ring[][] };
export type MuniFeature = { properties: { code: string; name: string }; geometry: Geom };

export type Projection = { width: number; height: number; project: (lon: number, lat: number) => [number, number] };

export function makeProjection(features: MuniFeature[], width = 640): Projection {
  let minX = Infinity, maxX = -Infinity, minY = Infinity, maxY = -Infinity;
  for (const f of features) {
    const polys = f.geometry.type === "Polygon" ? [f.geometry.coordinates] : f.geometry.coordinates;
    for (const poly of polys) for (const ring of poly) for (const [x, y] of ring) {
      if (x < minX) minX = x;
      if (x > maxX) maxX = x;
      if (y < minY) minY = y;
      if (y > maxY) maxY = y;
    }
  }
  const k = Math.cos((((minY + maxY) / 2) * Math.PI) / 180);
  const scale = width / ((maxX - minX) * k);
  const height = Math.ceil((maxY - minY) * scale);
  return {
    width,
    height,
    project: (lon, lat) => [(lon - minX) * k * scale, (maxY - lat) * scale],
  };
}

export function pathOf(geom: Geom, proj: Projection): string {
  const polys = geom.type === "Polygon" ? [geom.coordinates] : geom.coordinates;
  let d = "";
  for (const poly of polys) {
    for (const ring of poly) {
      ring.forEach(([lon, lat], i) => {
        const [x, y] = proj.project(lon, lat);
        d += `${i ? "L" : "M"}${x.toFixed(1)} ${y.toFixed(1)}`;
      });
      d += "Z";
    }
  }
  return d;
}

/** 件数 → 塗りの段（0〜4）。0 件は塗らない */
export function shadeStep(n: number, max: number): number {
  if (n <= 0 || max <= 0) return 0;
  return Math.min(4, Math.max(1, Math.ceil((n / max) * 4)));
}

export type Box = { x: number; y: number; w: number; h: number };

/** 投影後の外枠（地図を物件のある範囲に寄せる時に使う） */
export function bboxOf(geom: Geom, proj: Projection): Box {
  const polys = geom.type === "Polygon" ? [geom.coordinates] : geom.coordinates;
  let x0 = Infinity, y0 = Infinity, x1 = -Infinity, y1 = -Infinity;
  for (const poly of polys) for (const ring of poly) for (const [lon, lat] of ring) {
    const [x, y] = proj.project(lon, lat);
    if (x < x0) x0 = x;
    if (x > x1) x1 = x;
    if (y < y0) y0 = y;
    if (y > y1) y1 = y;
  }
  return { x: x0, y: y0, w: x1 - x0, h: y1 - y0 };
}

/**
 * 塗った市区町村と点が入る枠に余白を足す。縦横の比は 0.75〜1.4 に収め、全体より大きくしない。
 * 何も無ければ全体の枠（null）を返す。
 */
export function fitBox(boxes: Box[], full: { width: number; height: number }, pad = 0.08, minSize = 120): Box | null {
  if (!boxes.length) return null;
  let x0 = Math.min(...boxes.map((b) => b.x));
  let y0 = Math.min(...boxes.map((b) => b.y));
  let x1 = Math.max(...boxes.map((b) => b.x + b.w));
  let y1 = Math.max(...boxes.map((b) => b.y + b.h));
  const grow = (lo: number, hi: number, size: number) => {
    const c = (lo + hi) / 2;
    return [c - size / 2, c + size / 2];
  };
  let w = Math.max(x1 - x0, minSize) * (1 + 2 * pad);
  let h = Math.max(y1 - y0, minSize) * (1 + 2 * pad);
  if (h / w > 1.4) w = h / 1.4;
  if (h / w < 0.75) h = w * 0.75;
  w = Math.min(w, full.width);
  h = Math.min(h, full.height);
  [x0, x1] = grow(x0, x1, w);
  [y0, y1] = grow(y0, y1, h);
  // 全体の外へはみ出したら内側へ寄せる
  const shift = (lo: number, size: number, max: number) => Math.min(Math.max(lo, 0), max - size);
  return { x: shift(x0, w, full.width), y: shift(y0, h, full.height), w, h };
}
