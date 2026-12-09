import assert from "node:assert/strict";
import test from "node:test";
import { countKinds, groupByWeek, isKind, mdw, weekLabel, weekStart } from "../lib/taisaGoroku.ts";

const q = (id, said_on, kind = "mojiri") => ({ id, kind, body: `架空の言葉${id}`, source_label: null, scene: "日々の報告", said_on });

test("週は土〜金。土曜はその日、金曜は前の土曜", () => {
  assert.equal(weekStart("2026-12-05"), "2026-12-05"); // 土
  assert.equal(weekStart("2026-12-11"), "2026-12-05"); // 金
  assert.equal(weekStart("2026-12-04"), "2026-11-28"); // 金
  assert.equal(weekStart("2026-12-01"), "2026-11-28"); // 火（月またぎ）
  assert.equal(weekLabel("2026-12-05"), "12/5（土）〜12/11（金）の週");
  assert.equal(mdw("2026-12-09"), "12/9（水）");
});

test("新しい順・週ごと。種類で絞れる", () => {
  const rows = [q(1, "2026-12-01"), q(2, "2026-12-09", "kakugen"), q(3, "2026-12-05"), q(4, "2026-12-09")];
  const g = groupByWeek(rows);
  assert.deepEqual(g.map((w) => w.start), ["2026-12-05", "2026-11-28"]);
  assert.deepEqual(g[0].quotes.map((x) => x.id), [4, 2, 3]);
  assert.deepEqual(g[0].counts, { mojiri: 2, kakugen: 1 });
  const k = groupByWeek(rows, "kakugen");
  assert.equal(k.length, 1);
  assert.deepEqual(k[0].quotes.map((x) => x.id), [2]);
  assert.deepEqual(countKinds(rows), { mojiri: 3, kakugen: 1 });
  assert.equal(isKind("mojiri"), true);
  assert.equal(isKind("all"), false);
});
