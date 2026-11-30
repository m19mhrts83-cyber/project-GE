import assert from "node:assert/strict";
import test from "node:test";

import {
  parsePropertyUnits,
  sumTotals,
  unitStatusLabel,
} from "../lib/rentStepPropertyUnits.ts";

// 値はすべて架空
const sample = {
  version: 1,
  properties: [
    {
      property_id: "sample",
      title: "サンプル物件",
      units: [
        {
          room: "1",
          status: "occupied",
          parking_fee: 0,
          total: 100,
          move_out_plan: "2030-03",
          next_offer: { rent: 90 },
        },
        { room: "2", status: "vacant", total: 200, rent: "300" },
      ],
    },
  ],
};

test("行が無いときは空（エラーにしない）", () => {
  assert.deepEqual(parsePropertyUnits(undefined), { ok: true, properties: [] });
  assert.deepEqual(parsePropertyUnits(null), { ok: true, properties: [] });
});

test("壊れた値や欠けた項目は「該当なし」にせず失敗にする", () => {
  assert.equal(parsePropertyUnits("{").ok, false);
  assert.equal(parsePropertyUnits("").ok, false);
  assert.equal(parsePropertyUnits('{"version":2,"properties":[]}').ok, false);
  assert.equal(
    parsePropertyUnits(
      '{"version":1,"properties":[{"property_id":"a","title":"b","units":[{}]}]}',
    ).ok,
    false,
  );
});

test("不明は null のまま、駐車場 0 は残し、募集条件は明示がなければ未確定", () => {
  const r = parsePropertyUnits(JSON.stringify(sample));
  assert.equal(r.ok, true);
  const [a, b] = r.properties[0].units;
  assert.equal(a.parking_fee, 0);
  assert.equal(a.rent, null);
  assert.equal(a.move_in, null);
  assert.equal(a.next_offer.confirmed, false);
  assert.equal(a.next_offer.common_fee, null);
  assert.equal(b.rent, null);
  assert.equal(b.next_offer, null);
});

test("状況の表示と合計", () => {
  const r = parsePropertyUnits(JSON.stringify(sample));
  const units = r.properties[0].units;
  assert.equal(unitStatusLabel(units[0]), "入居中・2030年3月退去予定");
  assert.equal(unitStatusLabel(units[1]), "空室");
  assert.equal(sumTotals(units), 300);
  assert.equal(sumTotals([...units, { ...units[0], total: null }]), null);
});
