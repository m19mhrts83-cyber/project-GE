/**
 * 月次BS（/mq?view=bs-month）の月ごとの保存（アイテム699）。
 * 表 kurashift_mq_monthly_bs_snapshots は追記だけ・版つき。前の最新版と中身（指紋）が同じなら新しい版は作らない。
 * 指紋に入れるもの: 全欄（円）・合計・差・推定の欄・推定の理由と要る資料・月の途中か。
 * 入れないもの: 取込の基準日（data_through）。月が変わるたびに全月が変わった扱いになるのを避ける。
 */

import { createHash } from "node:crypto";
import { BS_UNITS, type BsUnit, type MonthlyBsModel } from "./mqMonthlyBs";

export type MonthlyBsSnapshotRow = {
  unit: BsUnit;
  as_of_month: string;
  data_through: string;
  partial: boolean;
  lines: Record<string, number>;
  total_assets: number;
  total_liabilities: number;
  total_equity: number;
  diff_jpy: number;
  estimated_fields: string[];
  notes: { fields: string[]; why: string; need: string }[];
  lines_hash: string;
};

export type LatestSavedRow = {
  unit: string;
  as_of_month: string;
  revision: number;
  lines_hash: string;
};

function stable(v: unknown): string {
  if (Array.isArray(v)) return `[${v.map(stable).join(",")}]`;
  if (v && typeof v === "object") {
    const o = v as Record<string, unknown>;
    return `{${Object.keys(o)
      .sort()
      .map((k) => `${JSON.stringify(k)}:${stable(o[k])}`)
      .join(",")}}`;
  }
  return JSON.stringify(v);
}

export function linesHash(
  r: Omit<MonthlyBsSnapshotRow, "lines_hash" | "data_through" | "unit" | "as_of_month">
): string {
  const body = {
    lines: r.lines,
    total_assets: r.total_assets,
    total_liabilities: r.total_liabilities,
    total_equity: r.total_equity,
    diff_jpy: r.diff_jpy,
    estimated_fields: [...r.estimated_fields].sort(),
    notes: r.notes,
    partial: r.partial,
  };
  return createHash("sha256").update(stable(body)).digest("hex").slice(0, 32);
}

/** モデルの全月×全事業を保存用の行にする */
export function snapshotRowsFromModel(model: MonthlyBsModel): MonthlyBsSnapshotRow[] {
  const out: MonthlyBsSnapshotRow[] = [];
  for (const unit of BS_UNITS) {
    for (const c of model.units[unit].columns) {
      const base = {
        partial: c.partial,
        lines: { ...c.lines } as Record<string, number>,
        total_assets: c.totalAssets,
        total_liabilities: c.totalLiabilities,
        total_equity: c.totalEquity,
        diff_jpy: c.diff,
        estimated_fields: [...c.estimated] as string[],
        notes: c.notes.map((n) => ({ fields: [...n.fields] as string[], why: n.why, need: n.need })),
      };
      out.push({
        unit,
        as_of_month: c.month,
        data_through: model.dataThrough,
        ...base,
        lines_hash: linesHash(base),
      });
    }
  }
  return out;
}

export type PlannedInsert = MonthlyBsSnapshotRow & { revision: number };

/** 前の最新版と指紋が違う月（または初めての月）だけ、次の版として入れる */
export function planInserts(rows: MonthlyBsSnapshotRow[], latest: LatestSavedRow[]): {
  inserts: PlannedInsert[];
  unchanged: number;
} {
  const key = (u: string, m: string) => `${u}|${m}`;
  const last = new Map(latest.map((r) => [key(r.unit, r.as_of_month), r]));
  const inserts: PlannedInsert[] = [];
  let unchanged = 0;
  for (const r of rows) {
    const prev = last.get(key(r.unit, r.as_of_month));
    if (prev && prev.lines_hash === r.lines_hash) {
      unchanged += 1;
      continue;
    }
    inserts.push({ ...r, revision: prev ? prev.revision + 1 : 1 });
  }
  return { inserts, unchanged };
}
