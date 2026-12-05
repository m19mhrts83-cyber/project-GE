/**
 * MQ会計 — 不動産の Q（入居戸数）を月ごとに数える。DB 書き込みなし・画面計算のみ。
 *
 * 決め（2026-12-06 松野さん・大佐了承）:
 * - 月単位。号室メモの「空室 YY/M → 入居 YY/M」は、空室月〜入居月の前月までを空室、入居月から入居中に数える。
 * - 空室履歴の出どころは property_units の号室メモ（payload.status_raw）＋現況 status だけ。
 *   メール由来の property_occupancy_events は使わない（一斉空室→入居などぶれが大きいため）。
 * - P は PQ÷Q（入金ベースの平均）を主に、契約賃料の平均は参考。
 * - 名義（個人／法人）と取得月は物件マスタ（rePropertyMaster）に従う。取得前の月は総戸数に入れない。
 */

export { fmtManUnit, fmtDelta } from "./mqUnits";
import { matchPropertyIdByNotionName, RE_PROPERTY_MASTER } from "./rePropertyMaster";

export type OccupancyEntity = "personal" | "corporate";

export type PropertyUnitLite = {
  property_id: string;
  property_name?: string | null;
  room: string;
  status: string;
  rent?: number | string | null;
  updated_at?: string | null;
  payload?: Record<string, unknown> | null;
};

/** [from, to) 月キー YYYY-MM。to=null は記録終わりまで空室のまま */
export type VacancySpan = { from: string; to: string | null };

export type OccupancyUnit = {
  propertyId: string;
  entity: OccupancyEntity;
  /** 取得月 YYYY-MM（この月から総戸数に数える） */
  acquired: string;
  rentYen: number | null;
  vacancies: VacancySpan[];
  /** 現況が空室なのに期間メモがない（記録月から空室として扱う） */
  currentVacant: boolean;
  recordedMonth: string | null;
};

export type OccupancyCounts = {
  total: number;
  occupied: number;
  vacant: number;
  /** 0..1。総戸数0なら null */
  rate: number | null;
  /** 入居中の契約賃料平均（円）。参考 */
  contractRentAvgYen: number | null;
};

export type OccupancyMonth = OccupancyCounts & {
  month: string;
  byEntity: Record<OccupancyEntity, OccupancyCounts>;
};

function ym(y: number, m: number): string {
  return `${y}-${String(m).padStart(2, "0")}`;
}

function yy(two: string): number {
  const n = Number(two);
  return n < 100 ? 2000 + n : n;
}

/**
 * 号室メモから空室期間を読む。
 * 例: 「空室 25/12\n→26/2入居」「空室 24/5\n→入居 25/8」「空室 26/3」（入居未記録）
 */
export function parseVacancySpans(raw: string | null | undefined): VacancySpan[] {
  const s = String(raw || "");
  const out: VacancySpan[] = [];
  const re =
    /空室\s*(\d{2,4})\s*[/／]\s*(\d{1,2})(?:[\s\S]*?(?:→|->)\s*(?:入居\s*)?(\d{2,4})\s*[/／]\s*(\d{1,2})\s*(?:入居)?)?/g;
  let m: RegExpExecArray | null;
  while ((m = re.exec(s))) {
    const from = ym(yy(m[1]!), Number(m[2]));
    const to = m[3] && m[4] ? ym(yy(m[3]), Number(m[4])) : null;
    out.push({ from, to });
  }
  return out;
}

function monthOf(iso: string | null | undefined): string | null {
  if (!iso) return null;
  const t = String(iso).slice(0, 7);
  return /^\d{4}-\d{2}$/.test(t) ? t : null;
}

function normalizeAcquired(v: string | null | undefined): string {
  const t = String(v || "").slice(0, 7);
  return /^\d{4}-\d{2}$/.test(t) ? t : "0000-01";
}

function num(v: unknown): number | null {
  if (v == null || v === "") return null;
  const n = Number(v);
  return Number.isFinite(n) ? n : null;
}

export type PropertyMasterLite = {
  id: string;
  entity: OccupancyEntity;
  acquired: string;
};

function resolveMaster(
  u: PropertyUnitLite,
  masters: PropertyMasterLite[],
  matchName: (name: string) => string | null
): PropertyMasterLite | null {
  const byId = masters.find((p) => p.id === u.property_id);
  if (byId) return byId;
  const id =
    matchName(String(u.property_name || "")) || matchName(String(u.property_id || ""));
  return id ? masters.find((p) => p.id === id) || null : null;
}

/** property_units → 月数え用。マスタに無い物件は名義が決まらないので除外し、件数を返す */
export function buildOccupancyUnits(
  rows: PropertyUnitLite[],
  opts?: {
    masters?: PropertyMasterLite[];
    matchName?: (name: string) => string | null;
  }
): { units: OccupancyUnit[]; unmatched: number } {
  const masters =
    opts?.masters ??
    RE_PROPERTY_MASTER.map((p) => ({ id: p.id, entity: p.entity, acquired: p.acquired }));
  const matchName = opts?.matchName ?? matchPropertyIdByNotionName;
  const units: OccupancyUnit[] = [];
  let unmatched = 0;
  for (const r of rows) {
    const master = resolveMaster(r, masters, matchName);
    if (!master) {
      unmatched += 1;
      continue;
    }
    const payload = (r.payload || {}) as Record<string, unknown>;
    const vacancies = parseVacancySpans(String(payload.status_raw ?? ""));
    const currentVacant = r.status === "vacant";
    units.push({
      propertyId: master.id,
      entity: master.entity,
      acquired: normalizeAcquired(master.acquired),
      rentYen: num(r.rent),
      vacancies,
      currentVacant,
      recordedMonth: monthOf(r.updated_at),
    });
  }
  return { units, unmatched };
}

/** 空室記録がどの月まで反映済みか（号室の最終更新の最大月） */
export function occupancyRecordedThrough(units: OccupancyUnit[]): string | null {
  let max: string | null = null;
  for (const u of units) {
    if (u.recordedMonth && (!max || u.recordedMonth > max)) max = u.recordedMonth;
  }
  return max;
}

export function isUnitVacantInMonth(u: OccupancyUnit, month: string): boolean {
  for (const v of u.vacancies) {
    if (month >= v.from && (v.to == null || month < v.to)) return true;
  }
  if (u.currentVacant) {
    // 期間メモが開いていない現況空室: 記録月（無ければ常に）から空室
    const open = u.vacancies.some((v) => v.to == null);
    if (!open && (!u.recordedMonth || month >= u.recordedMonth)) return true;
  }
  return false;
}

function emptyCounts(): OccupancyCounts {
  return { total: 0, occupied: 0, vacant: 0, rate: null, contractRentAvgYen: null };
}

function finish(c: OccupancyCounts, rentSum: number, rentN: number): OccupancyCounts {
  return {
    ...c,
    vacant: c.total - c.occupied,
    rate: c.total > 0 ? c.occupied / c.total : null,
    contractRentAvgYen: rentN > 0 ? Math.round(rentSum / rentN) : null,
  };
}

/**
 * 号室メモが追いついていない間の、本人申告の空室（DB には書かない・画面計算と注記だけ）。
 * 記録を更新し続ける仕組みができたら、号室メモ側に反映された月以降は外す。
 */
export type OwnerVacancyNote = {
  /** 公開リポに物件名を書かないため、名義単位で持つ */
  entity: OccupancyEntity;
  /** YYYY-MM から */
  from: string;
  /** YYYY-MM の前月まで。null は継続 */
  to: string | null;
  vacantUnits: number;
  note: string;
};

export const OWNER_VACANCY_NOTES: OwnerVacancyNote[] = [
  {
    entity: "personal",
    from: "2026-12",
    to: null,
    vacantUnits: 1,
    note: "12月から空室1室（松野さん 12/6）",
  },
];

export function ownerNotesForMonth(
  notes: OwnerVacancyNote[],
  month: string
): OwnerVacancyNote[] {
  return notes.filter((n) => month >= n.from && (n.to == null || month < n.to));
}

export function occupancyForMonth(
  units: OccupancyUnit[],
  month: string,
  entity: OccupancyEntity | "combined" = "combined",
  ownerNotes: OwnerVacancyNote[] = OWNER_VACANCY_NOTES
): OccupancyMonth {
  const acc: Record<OccupancyEntity | "all", { c: OccupancyCounts; rs: number; rn: number }> = {
    all: { c: emptyCounts(), rs: 0, rn: 0 },
    personal: { c: emptyCounts(), rs: 0, rn: 0 },
    corporate: { c: emptyCounts(), rs: 0, rn: 0 },
  };
  // 本人申告の空室: 名義ごとに、記録上入居中の号室から申告数ぶんを空室へ回す
  const forced = new Map<string, number>();
  for (const n of ownerNotesForMonth(ownerNotes, month)) {
    forced.set(n.entity, (forced.get(n.entity) ?? 0) + n.vacantUnits);
  }
  for (const u of units) {
    if (month < u.acquired) continue;
    let vacant = isUnitVacantInMonth(u, month);
    if (!vacant && (forced.get(u.entity) ?? 0) > 0) {
      forced.set(u.entity, forced.get(u.entity)! - 1);
      vacant = true;
    }
    for (const key of ["all", u.entity] as const) {
      if (key === "all" && entity !== "combined" && u.entity !== entity) continue;
      const a = acc[key];
      a.c.total += 1;
      if (!vacant) {
        a.c.occupied += 1;
        if (u.rentYen != null && u.rentYen > 0) {
          a.rs += u.rentYen;
          a.rn += 1;
        }
      }
    }
  }
  const all = finish(acc.all.c, acc.all.rs, acc.all.rn);
  return {
    month,
    ...all,
    byEntity: {
      personal: finish(acc.personal.c, acc.personal.rs, acc.personal.rn),
      corporate: finish(acc.corporate.c, acc.corporate.rs, acc.corporate.rn),
    },
  };
}

export type PqRow = {
  month: string;
  /** 万円 */
  pq: number | null;
  q: number;
  total: number;
  vacant: number;
  rate: number | null;
  /** 万円（小数あり）。Q=0 or PQ なしは null */
  p: number | null;
  /** 前月比の入居戸数増減。前月なしは null */
  qDelta: number | null;
  contractRentAvgYen: number | null;
  /** 空室記録の反映月より後（現況のまま延長） */
  beyondRecord: boolean;
  /** その月に効いている本人申告の注記 */
  ownerNotes: string[];
  byEntity: Record<OccupancyEntity, { q: number; total: number; pq: number | null; p: number | null }>;
};

/**
 * 月ごとの P×Q=PQ 表。pqByMonth は万円（実績 facts の PQ）。
 * pqByEntityMonth があれば内訳の P も出す。
 */
export function buildPqRows(
  units: OccupancyUnit[],
  months: string[],
  pqByMonth: Record<string, number | null>,
  opts?: {
    entity?: OccupancyEntity | "combined";
    ownerNotes?: OwnerVacancyNote[];
    pqByEntityMonth?: Partial<Record<OccupancyEntity, Record<string, number | null>>>;
    recordedThrough?: string | null;
  }
): PqRow[] {
  const entity = opts?.entity ?? "combined";
  const through = opts?.recordedThrough ?? occupancyRecordedThrough(units);
  const sorted = [...months].sort();
  const rows: PqRow[] = [];
  let prevQ: number | null = null;
  let prevMonth: string | null = null;
  for (const month of sorted) {
    const notes = opts?.ownerNotes ?? OWNER_VACANCY_NOTES;
    const o = occupancyForMonth(units, month, entity, notes);
    const noteTexts = ownerNotesForMonth(notes, month).map((n) => n.note);
    const pq = pqByMonth[month] ?? null;
    const p = pq != null && o.occupied > 0 ? pq / o.occupied : null;
    const contiguous = prevMonth != null && nextMonth(prevMonth) === month;
    const byEntity = {} as PqRow["byEntity"];
    for (const e of ["personal", "corporate"] as const) {
      const ePq = opts?.pqByEntityMonth?.[e]?.[month] ?? null;
      const eq = o.byEntity[e].occupied;
      byEntity[e] = {
        q: eq,
        total: o.byEntity[e].total,
        pq: ePq,
        p: ePq != null && eq > 0 ? ePq / eq : null,
      };
    }
    rows.push({
      month,
      pq,
      q: o.occupied,
      total: o.total,
      vacant: o.vacant,
      rate: o.rate,
      p,
      qDelta: contiguous && prevQ != null ? o.occupied - prevQ : null,
      contractRentAvgYen: o.contractRentAvgYen,
      beyondRecord: through != null && month > through,
      ownerNotes: noteTexts,
      byEntity,
    });
    prevQ = o.occupied;
    prevMonth = month;
  }
  return rows;
}

export function nextMonth(month: string): string {
  const [y, m] = month.split("-").map(Number);
  return m === 12 ? ym(y! + 1, 1) : ym(y!, m! + 1);
}

