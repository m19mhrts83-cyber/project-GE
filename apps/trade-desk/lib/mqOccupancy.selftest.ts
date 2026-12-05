/**
 * Run: npx tsx lib/mqOccupancy.selftest.ts
 * 仮の物件・仮の値だけを使う。
 */
import {
  buildOccupancyUnits,
  buildPqRows,
  fmtDelta,
  fmtManUnit,
  isUnitVacantInMonth,
  occupancyForMonth,
  occupancyRecordedThrough,
  parseVacancySpans,
  type PropertyMasterLite,
} from "./mqOccupancy";

function assert(cond: unknown, msg: string): asserts cond {
  if (!cond) throw new Error(msg);
}

// --- メモの読み取り
const a = parseVacancySpans("空室 25/12\n→26/2入居");
assert(a.length === 1 && a[0]!.from === "2025-12" && a[0]!.to === "2026-02", "空室→YY/M入居");
const b = parseVacancySpans("空室 24/5\n→入居 25/8");
assert(b[0]!.from === "2024-05" && b[0]!.to === "2025-08", "空室→入居 YY/M");
const c = parseVacancySpans("空室 26/3");
assert(c.length === 1 && c[0]!.to === null, "入居未記録は開いたまま");
assert(parseVacancySpans("入居中").length === 0, "入居中は空室なし");
assert(parseVacancySpans(null).length === 0, "null");

// --- 仮マスタ（法人4戸・個人2戸、個人は 2026-03 取得）
const masters: PropertyMasterLite[] = [
  { id: "test-corp", entity: "corporate", acquired: "2025-01" },
  { id: "test-pers", entity: "personal", acquired: "2026-03" },
];
const matchName = (n: string) => (n === "仮物件A" ? "test-corp" : n === "仮物件B" ? "test-pers" : null);
const upd = "2026-09-07T00:00:00Z";
const rows = [
  { property_id: "x1", property_name: "仮物件A", room: "101", status: "occupied", rent: 50000, updated_at: upd, payload: { status_raw: "入居中" } },
  { property_id: "x1", property_name: "仮物件A", room: "102", status: "occupied", rent: 60000, updated_at: upd, payload: { status_raw: "空室 26/1\n→26/3入居" } },
  { property_id: "x1", property_name: "仮物件A", room: "103", status: "occupied", rent: 50000, updated_at: upd, payload: { status_raw: "空室 26/2\n→入居 26/5" } },
  { property_id: "x1", property_name: "仮物件A", room: "104", status: "occupied", rent: 50000, updated_at: "2026-08-14", payload: {} },
  { property_id: "x2", property_name: "仮物件B", room: "1", status: "occupied", rent: 40000, updated_at: upd, payload: {} },
  { property_id: "x2", property_name: "仮物件B", room: "2", status: "vacant", rent: 40000, updated_at: upd, payload: {} },
  { property_id: "zz", property_name: "マスタ外", room: "1", status: "occupied", rent: 1, updated_at: upd, payload: {} },
];
const { units, unmatched } = buildOccupancyUnits(rows, { masters, matchName });
assert(units.length === 6 && unmatched === 1, "マスタ外は除外して数える");
assert(occupancyRecordedThrough(units) === "2026-09", "記録は最終更新の月まで");

// 入居月は入居中に数える
const u102 = units[1]!;
assert(isUnitVacantInMonth(u102, "2026-01"), "空室月");
assert(isUnitVacantInMonth(u102, "2026-02"), "空室中");
assert(!isUnitVacantInMonth(u102, "2026-03"), "入居月から入居中");

const jan = occupancyForMonth(units, "2026-01", "combined", []);
assert(jan.total === 4 && jan.occupied === 3, "取得前の個人物件は総戸数に入れない");
const feb = occupancyForMonth(units, "2026-02", "combined", []);
assert(feb.occupied === 2 && feb.vacant === 2, "2月は2戸空室");
// 現況空室（期間メモなし）は記録月から空室
const sep = occupancyForMonth(units, "2026-09", "combined", []);
assert(sep.total === 6 && sep.occupied === 5, "現況空室は記録月から");
const aug = occupancyForMonth(units, "2026-08", "combined", []);
assert(aug.occupied === 6, "記録月より前は入居中");
assert(sep.byEntity.corporate.occupied === 4 && sep.byEntity.personal.occupied === 1, "名義の内訳");
const sepCorp = occupancyForMonth(units, "2026-09", "corporate", []);
assert(sepCorp.total === 4 && sepCorp.occupied === 4, "法人だけ");
assert(sep.contractRentAvgYen === Math.round((50000 + 60000 + 50000 + 50000 + 40000) / 5), "契約賃料の平均は入居中だけ");

// 本人申告の空室
const notes = [{ entity: "corporate" as const, from: "2026-12", to: null, vacantUnits: 1, note: "仮の申告" }];
const dec = occupancyForMonth(units, "2026-12", "combined", notes);
assert(dec.occupied === 4 && dec.vacant === 2, "申告ぶん空室に回す");
const nov = occupancyForMonth(units, "2026-11", "combined", notes);
assert(nov.occupied === 5, "申告前の月は影響なし");

// --- P×Q=PQ 表
const pqRows = buildPqRows(
  units,
  ["2026-03", "2026-01", "2026-02", "2026-12"],
  { "2026-01": 15, "2026-02": 10, "2026-03": 26, "2026-12": null },
  {
    ownerNotes: notes,
    pqByEntityMonth: { corporate: { "2026-03": 20 }, personal: { "2026-03": 6 } },
  }
);
assert(pqRows.map((r) => r.month).join(",") === "2026-01,2026-02,2026-03,2026-12", "月順");
assert(pqRows[0]!.q === 3 && pqRows[0]!.p === 5, "P=PQ÷Q");
assert(pqRows[0]!.qDelta === null, "最初の月は前月比なし");
assert(pqRows[1]!.qDelta === -1, "前月比 −1");
assert(pqRows[2]!.q === 5 && pqRows[2]!.total === 6 && pqRows[2]!.qDelta === 3, "取得で総戸数・Qが増える");
assert(Math.abs(pqRows[2]!.byEntity.corporate.p! - 20 / 3) < 1e-9 && pqRows[2]!.byEntity.personal.p === 3, "内訳のP");
assert(pqRows[3]!.qDelta === null, "月が飛んだら前月比なし");
assert(pqRows[3]!.p === null && pqRows[3]!.beyondRecord, "PQなし・記録外");
assert(pqRows[3]!.ownerNotes[0] === "仮の申告", "注記が載る");

assert(fmtManUnit(5.84) === "5.8万", "fmt 1桁");
assert(fmtManUnit(null) === "—", "fmt null");
assert(fmtDelta(2) === "+2" && fmtDelta(-1) === "−1" && fmtDelta(0) === "±0", "delta");

console.log("mqOccupancy.selftest: ok");
