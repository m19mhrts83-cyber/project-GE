import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";
import {
  HTML_HEADERS, findMaterial, isInlineHtml, isYear, materialHref, needsSaveLink, saveName, withSaveName,
} from "../lib/privateMaterials.ts";

const files = {
  "v3/index.html": { key: "2026/a.html", type: "text/html", size: 1 },
  "v3/まとめ.pdf": { key: "2026/b.pdf", type: "application/pdf", size: 1 },
};

test("台帳に載っている物だけ開く。日本語の名前は符号化・分解形でも同じ物になる", () => {
  assert.equal(findMaterial(files, ["v3", "index.html"])?.key, "2026/a.html");
  assert.equal(findMaterial(files, ["v3", encodeURIComponent("まとめ.pdf")])?.key, "2026/b.pdf");
  assert.equal(findMaterial({ "v3/が.pdf": files["v3/index.html"] }, ["v3", "が.pdf".normalize("NFD")])?.key, "2026/a.html");
  for (const p of [["v3"], ["manifest.json"], ["..", "2025", "x"], ["__proto__"], ["constructor"], ["%E3%81"]]) {
    assert.equal(findMaterial(files, p), null);
  }
});

test("年とリンクの形", () => {
  assert.ok(isYear("2026"));
  for (const y of ["26", "2026x", "../2", ""]) assert.ok(!isYear(y));
  assert.equal(materialHref("2026", "v3/まとめ.pdf"), `/materials/year/2026/v3/${encodeURIComponent("まとめ.pdf")}`);
});

test("HTML は sandbox で返し、同じ出どころを許さない", () => {
  assert.ok(isInlineHtml(files["v3/index.html"]) && !isInlineHtml(files["v3/まとめ.pdf"]));
  assert.match(HTML_HEADERS["Content-Security-Policy"], /^sandbox /);
  assert.doesNotMatch(HTML_HEADERS["Content-Security-Policy"], /allow-same-origin/);
});

test("保存の名前: zip はいつも、PDF・画像は頼まれた時だけ元の名前で保存する", () => {
  assert.equal(saveName(["v3", encodeURIComponent("一式.zip")], false), "一式.zip");
  assert.equal(saveName(["v3", "a.pdf"], false), false);
  assert.equal(saveName(["v3", encodeURIComponent("まとめ.pdf")], true), "まとめ.pdf");
  assert.ok(needsSaveLink("v3/a.pdf") && needsSaveLink("v3/a.png") && !needsSaveLink("v3/a.html"));
});

test("保存の名前は1回だけ変換して URL に付ける（日本語・記号も元に戻る）", () => {
  const base = "https://x.example/object/sign/b/k.pdf?token=t";
  for (const n of ["まとめ_v3.pdf", "a.pdf", "一式 & 100%.zip"]) {
    const u = withSaveName(base, n);
    assert.equal(new URL(u).searchParams.get("download"), n);
    assert.equal(new URL(u).searchParams.get("token"), "t");
  }
  assert.equal(withSaveName(base, false), base);
  // 部品の download に渡すと二重に変換される
  const route = readFileSync(new URL("../app/materials/year/[year]/[...path]/route.ts", import.meta.url), "utf8");
  assert.match(route, /createSignedUrl\(file\.key, SIGNED_URL_SECONDS\)/);
});

test("名簿を確かめてから資料に触れる。middleware の素通しにも入れない", () => {
  const read = (p) => readFileSync(new URL(`../${p}`, import.meta.url), "utf8");
  for (const p of ["app/materials/year/[year]/page.tsx", "app/materials/year/[year]/[...path]/route.ts"]) {
    const s = read(p);
    const guard = s.indexOf("if (!(await isMaterialsMember()))");
    assert.ok(guard > 0 && guard < s.indexOf("await loadManifest("));
  }
  const store = read("lib/privateMaterialsStore.ts");
  const check = store.slice(store.indexOf("isMaterialsMember"), store.indexOf("loadManifest"));
  assert.match(check, /await createClient\(\)/); // 本人のログインで読む（service_role だと素通しになる）
  assert.doesNotMatch(check, /createServiceClient/);
  assert.doesNotMatch(read("middleware.ts"), /\/materials/);
});
