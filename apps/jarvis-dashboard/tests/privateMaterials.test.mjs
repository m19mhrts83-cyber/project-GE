import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";
import {
  HTML_HEADERS, findMaterial, isInlineHtml, isYear, materialHref,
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

test("ログインを確かめてから資料に触れる。middleware の素通しにも入れない", () => {
  const read = (p) => readFileSync(new URL(`../${p}`, import.meta.url), "utf8");
  for (const p of ["app/materials/year/[year]/page.tsx", "app/materials/year/[year]/[...path]/route.ts"]) {
    const s = read(p);
    assert.ok(s.indexOf("if (!user)") > 0 && s.indexOf("if (!user)") < s.indexOf("await loadManifest"));
  }
  assert.doesNotMatch(read("middleware.ts"), /\/materials/);
});
