import assert from "node:assert/strict";
import test from "node:test";
import { NAV_GROUPS } from "../lib/nav.ts";
import { SIDEBAR_GROUPS, parseSidebarExpanded, sidebarItems } from "../lib/sidebarNav.ts";

test("左ナビは既存の全入口を重複なく5見出しに残す", () => {
  const before = NAV_GROUPS.flatMap((g) => g.items.map((n) => n.href)).sort();
  const after = SIDEBAR_GROUPS.flatMap((g) => sidebarItems(g, true, "/").map((n) => n.href)).sort();
  assert.equal(SIDEBAR_GROUPS.length, 5);
  assert.deepEqual(after, before);
  assert.equal(new Set(after).size, after.length);
  for (const g of SIDEBAR_GROUPS) {
    assert.ok(g.frequent.length >= 1 && g.frequent.length <= 2);
    assert.ok(g.frequent.every((href) => g.hrefs.includes(href)));
    assert.deepEqual(sidebarItems(g, false, "/").map((n) => n.href), g.frequent);
  }
});

test("閉じた見出しでも現在ページと子ページの入口は残り、よく使う入口は重複しない", () => {
  const g = SIDEBAR_GROUPS.find((g) => g.id === "property");
  assert.deepEqual(sidebarItems(g, false, "/property-map/area").map((n) => n.href), [...g.frequent, "/property-map"]);
  assert.deepEqual(sidebarItems(g, false, "/properties/detail").map((n) => n.href), g.frequent);
  assert.deepEqual(sidebarItems(g, false, "/property-map-other").map((n) => n.href), g.frequent);
});

test("保存状態は既知の見出しの真偽値だけ読み、壊れた保存値でも既定に戻る", () => {
  assert.deepEqual(parseSidebarExpanded('{"daily":true,"money":false,"ai":"yes","unknown":true}'), {daily:true,money:false});
  for (const raw of [null, "broken", "null", "[]", "1", '"daily"']) {
    assert.deepEqual(parseSidebarExpanded(raw), {});
  }
});
