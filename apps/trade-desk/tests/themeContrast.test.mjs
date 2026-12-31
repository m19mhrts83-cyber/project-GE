// E「若葉」の配色：文字と下地の組が WCAG AA（4.5以上）を満たすかを、theme-kurashift.css の値から計算する
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";

const css = readFileSync(new URL("../app/theme-kurashift.css", import.meta.url), "utf8");
const root = css.slice(css.indexOf(":root {"), css.indexOf("\n}", css.indexOf(":root {")));
const vars = Object.fromEntries([...root.matchAll(/^\s*--([\w-]+):\s*([^;]+);/gm)].map((m) => [m[1], m[2].trim()]));
const hex = (name) => {
  const v = vars[name];
  assert.ok(v, `--${name} がありません`);
  const ref = /^var\(--([\w-]+)\)$/.exec(v);
  if (ref) return hex(ref[1]);
  assert.match(v, /^#[0-9a-f]{6}$/i, `--${name} は6桁の色で書く`);
  return v;
};
const lum = (h) => {
  const [r, g, b] = [1, 3, 5].map((i) => {
    const c = parseInt(h.slice(i, i + 2), 16) / 255;
    return c <= 0.04045 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4;
  });
  return 0.2126 * r + 0.7152 * g + 0.0722 * b;
};
const ratio = (a, b) => {
  const [x, y] = [lum(a), lum(b)].sort((p, q) => q - p);
  return (x + 0.05) / (y + 0.05);
};

const PAPER = ["bg", "card", "card-soft", "surface-2"];
const SOFT = ["ok-soft", "warn-soft", "bad-soft", "info-soft", "plum-soft"];
const PAIRS = [
  ...["ink", "muted"].flatMap((t) => [...PAPER, ...SOFT].map((b) => [t, b])),
  ...["accent", "accent-deep", "high", "med", "info", "plum"].flatMap((t) => PAPER.map((b) => [t, b])),
  ["ok", "ok-soft"], ["med", "warn-soft"], ["high", "bad-soft"], ["info", "info-soft"], ["plum", "plum-soft"],
  ["accent-deep", "accent-soft"], ["accent", "accent-soft"],
  ["side-text", "side-bg"], ["side-muted", "side-bg"], ["side-text", "side-active"], ["side-active-text", "side-active"],
];

test("文字と下地は 4.5 以上", () => {
  const bad = PAIRS.map(([t, b]) => [t, b, ratio(hex(t), hex(b))]).filter((p) => p[2] < 4.5);
  assert.deepEqual(bad.map(([t, b, r]) => `${t} / ${b} = ${r.toFixed(2)}`), []);
});
test("白い文字を置く塗りは 4.5 以上", () => {
  for (const b of ["accent", "accent-deep", "high", "med", "muted", "info", "plum"]) {
    assert.ok(ratio("#ffffff", hex(b)) >= 4.5, b);
  }
});
test("入力欄の枠とグラフの線は 3 以上", () => {
  for (const c of ["line-strong", "chart-1", "chart-2", "chart-3", "chart-4", "chart-5"]) {
    assert.ok(ratio(hex(c), hex("card")) >= 3, c);
  }
});
