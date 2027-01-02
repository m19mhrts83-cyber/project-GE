/** 物件の番号の札・探す・行の番号（ミッション013・アイテム861）。データは全部作り物。 実行: npx --yes tsx lib/propertyNumberTags.selftest.ts */
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import { DEALS_PAGE_SIZE, paginateDeals } from "./reDealsListUi";
import { buildTags, countLabel, originLabel, rowNumbers, tagMatches, tagText, tagView, type PnInput } from "./propertyNumberTags";

const D1 = "11111111-aaaa-4000-8000-000000000001"; // 番号あり・元の行（テスト No.1）
const D2 = "22222222-bbbb-4000-8000-000000000002"; // 同じ物件の写し
const D3 = "33333333-cccc-4000-8000-000000000003"; // 番号保留（物件でない・再送の保留）
const D4 = "44444444-dddd-4000-8000-000000000004"; // 番号の対象の外
const input: PnInput = {
  numbers: [
    { property_no: "KD-0010", property_id: "p1" },
    { property_no: "KB-0002", property_id: "p2" },
  ],
  links: [
    { deal_id: D1, property_id: "p1", link_kind: "source" },
    { deal_id: D2, property_id: "p1", link_kind: "duplicate_mail" },
  ],
  aliases: [
    { deal_id: D1, kind: "kamiooya", value: "テスト地域#1#2026-01" },
    { deal_id: D1, kind: "kamiooya", value: "テスト地域#1#2026-01" },
    { deal_id: D1, kind: "portal", value: "example:123" },
  ],
  holds: [{ deal_id: D3, reason: "not_property", resend_hold: true }],
};
const tags = buildTags(input);

test("元の番号は神大家の別名から No. を作る。形が違えば値のまま", () => {
  assert.equal(originLabel("テスト地域#336#2026-12"), "No.336");
  assert.equal(originLabel("テスト地域#0042#2026-12"), "No.42");
  assert.equal(originLabel("変な形"), "変な形");
});

test("番号あり・番号保留・対象の外・読めなかった、を分ける", () => {
  const v1 = tagView(tags, [D1]);
  assert.equal(v1.state, "numbered");
  assert.deepEqual(v1.nos, ["KD-0010"]);
  assert.deepEqual(v1.origins, ["No.1"]); // 同じ別名は1つ・portal は元の番号に出さない
  const v3 = tagView(tags, [D3]);
  assert.equal(v3.state, "hold");
  assert.equal(v3.holdLabel, "番号保留・物件でない・再送の保留");
  assert.deepEqual(v3.holdIds, ["33333333"]);
  assert.equal(tagView(tags, [D4]).state, "none");
  const unread = tagView(null, [D1]);
  assert.equal(unread.state, "unread");
  assert.match(tagText(unread), /読めませんでした/); // 「番号なし」と見せない
});

test("カードは同じ物件の行をまとめた組。番号は重ねずに1つ", () => {
  const v = tagView(tags, [D2, D1]);
  assert.deepEqual(v.nos, ["KD-0010"]);
  assert.deepEqual(v.origins, ["No.1"]);
});

test("探す：物件の番号・元の番号・行の頭8桁・「保留」・題名の一部", () => {
  const v1 = tagView(tags, [D1]);
  const v3 = tagView(tags, [D3]);
  const v4 = tagView(tags, [D4]);
  for (const q of ["KD-0010", "kd10", "ＫＤ－００１０", "kd-010"]) assert.equal(tagMatches(q, "テスト No.1", [D1], v1), true, q);
  assert.equal(tagMatches("KB-0010", "テスト No.1", [D1], v1), false);
  assert.equal(tagMatches("KD-0100", "テスト No.1", [D1], v1), false);
  for (const q of ["No.1", "no1", "1", "#1"]) assert.equal(tagMatches(q, "別の題名", [D1], v1), true, q);
  assert.equal(tagMatches("No.1", "テスト No.11", [D4], v4), false); // No.11 には当てない
  assert.equal(tagMatches("No.11", "テスト No.11", [D4], v4), true); // 題名の No. でも当たる
  assert.equal(tagMatches("33333333", "配信メール", [D3], v3), true);
  assert.equal(tagMatches("333333", "配信メール", [D3], v3), true);
  assert.equal(tagMatches("保留", "配信メール", [D3], v3), true);
  assert.equal(tagMatches("保留", "テスト No.1", [D1], v1), false);
  assert.equal(tagMatches("配信", "配信メール", [D3], v3), true);
  assert.equal(tagMatches("", "x", [D4], v4), true);
});

test("行の番号（#）：見えている順に1から。見出しの件数と最後の番号が同じ", () => {
  const rows = rowNumbers(Array.from({ length: 24 }, (_, i) => `テスト No.${i + 1}`));
  assert.equal(rows[0].n, 1);
  assert.equal(rows.at(-1)!.n, 24);
  assert.equal(countLabel(rows.length, 24, false), "全 24 件");
  assert.ok(countLabel(rows.length, 24, false).includes(String(rows.at(-1)!.n)));
});

test("絞り込んだ時はその中で1から・見出しは「69 件中 3 件」", () => {
  const all = Array.from({ length: 69 }, (_, i) => i + 1);
  const hit = rowNumbers(all.filter((x) => x % 23 === 0));
  assert.deepEqual(hit.map((x) => x.n), [1, 2, 3]);
  assert.equal(countLabel(hit.length, 69, true), "69 件中 3 件");
});

test("ページをまたぐ時は前のページの続きから（2ページ目は21から）", () => {
  const all = Array.from({ length: 45 }, (_, i) => i);
  const p2 = paginateDeals(all, 2, DEALS_PAGE_SIZE);
  const nums = rowNumbers(p2.slice, p2.from);
  assert.equal(nums[0].n, DEALS_PAGE_SIZE + 1);
  const p3 = paginateDeals(all, 3, DEALS_PAGE_SIZE);
  assert.equal(rowNumbers(p3.slice, p3.from).at(-1)!.n, 45);
});

test("見出しの合計は元の表の件数。行が抜けていたら合わないと出す（隠さない）", () => {
  assert.equal(countLabel(68, 69, false), "全 69 件（出せたのは 68 件・合いません）");
  assert.equal(countLabel(3, null, false), "3 件（全体の件数を読めませんでした）");
});

test("番号の読み込みは select だけ（書く呼び出しを持たない）・鍵はサーバー側だけ", () => {
  const src = ["./propertyNumberLoad.ts", "./propertyNumberTags.ts", "../components/PropertyNoTags.tsx"]
    .map((f) => readFileSync(new URL(f, import.meta.url), "utf8"))
    .join("\n");
  for (const w of [".insert(", ".update(", ".delete(", ".upsert(", ".rpc("]) assert.equal(src.includes(w), false, w);
  const tagsSrc = readFileSync(new URL("./propertyNumberTags.ts", import.meta.url), "utf8");
  assert.equal(tagsSrc.includes("SERVICE_ROLE"), false); // 画面の部品から読む方には鍵を持たせない
  assert.equal(src.includes("NEXT_PUBLIC_KURASHIFT_SUPABASE_SERVICE_ROLE_KEY"), false);
});
