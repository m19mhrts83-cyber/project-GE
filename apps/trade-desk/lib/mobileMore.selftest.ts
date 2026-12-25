import assert from "node:assert/strict";
import { MOBILE_FIRST, mobileHidden } from "./mobileMore";

const plain = Array.from({ length: 45 }, () => false);
const count = (h: boolean[]) => h.filter(Boolean).length;

assert.equal(count(mobileHidden(plain, MOBILE_FIRST)), 25);
assert.equal(mobileHidden(plain, MOBILE_FIRST)[19], false);
assert.equal(mobileHidden(plain, MOBILE_FIRST)[20], true);
assert.equal(count(mobileHidden(plain, MOBILE_FIRST * 2)), 5);
assert.equal(count(mobileHidden(plain, MOBILE_FIRST * 3)), 0);
assert.equal(count(mobileHidden([false, false], MOBILE_FIRST)), 0);

// 急ぎは先頭 20 件より後ろでも隠さない
const urgent = plain.map((_, i) => i === 40);
assert.equal(mobileHidden(urgent, MOBILE_FIRST)[40], false);
assert.equal(count(mobileHidden(urgent, MOBILE_FIRST)), 24);

console.log("mobileMore.selftest ok");
