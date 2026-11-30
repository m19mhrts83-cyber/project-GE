/**
 * Run: npx tsx lib/rePropertyMaster.selftest.ts
 */
import {
  RE_PROPERTY_MASTER,
  fmtKeyNumber,
  fmtPostalCode,
  formatMasterLocation,
  getRePropertyMaster,
} from "./rePropertyMaster";

function assert(cond: unknown, msg: string): asserts cond {
  if (!cond) throw new Error(msg);
}

assert(RE_PROPERTY_MASTER.length === 3, "3 properties");

const g1 = getRePropertyMaster("grandole-i");
const g2 = getRePropertyMaster("grandole-ii");
const caramel = getRePropertyMaster("caramel");
assert(g1 && g2 && caramel, "ids present");

assert(g1.postalCode === "462-0834", "G1 postal");
assert(g2.postalCode === "462-0834", "G2 postal");
assert(caramel.postalCode === "459-8008", "caramel postal");
assert(fmtPostalCode(g1.postalCode) === "〒462-0834", "fmt G1 postal");
assert(fmtPostalCode("4598008") === "〒459-8008", "digits only");
assert(
  formatMasterLocation(g1).startsWith("〒462-0834 "),
  "location includes postal"
);

for (const p of RE_PROPERTY_MASTER) {
  assert(p.keyNumber === undefined, `${p.id} は鍵番号を持たない`);
}
assert(g1.matchNames.includes("Grandole志賀本通I"), "G1 match");
assert(caramel.matchNames.includes("キャラメル"), "caramel match");
assert(fmtKeyNumber(1111) === "1111", "fmt key");
assert(fmtKeyNumber(null) === "なし", "null key");
assert(fmtKeyNumber(undefined) === "取得できません", "undefined key");

assert(g1.book && g1.book.bodyPriceJpy === 68_532_000, "G1 book body");
assert(g1.entity === "corporate", "G1 entity");
assert(caramel.entity === "personal", "caramel entity");
assert(caramel.book && caramel.book.buildingYears === 19, "caramel years from tax rate");
assert(g1.book?.allocation === "tax_return", "G1 tax_return");
assert(g2.book?.buildingJpy === 32_119_650, "G2 building from 収支内訳");
assert(g2.book?.annualDepBuildingJpy === 2_698_051, "G2 annual dep");
assert(caramel.book?.buildingJpy === 21_090_413, "caramel building");
assert(g1.book?.buildingJpy === 30_956_040, "G1 building from 第1期BS");
assert(g1.book?.landJpy === 37_073_217, "G1 land");

for (const p of RE_PROPERTY_MASTER) {
  assert(/^\d{3}-\d{4}$/.test(p.postalCode), `${p.id} postal format`);
  assert(p.address.length > 8, `${p.id} address`);
  assert(p.book != null, `${p.id} book`);
}

console.log("rePropertyMaster.selftest: ok");
