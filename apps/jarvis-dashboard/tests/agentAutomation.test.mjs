import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";
import { jobCount, visibleGenres, KIND_LABEL, STATE_LABEL } from "../lib/agentAutomation.ts";

const d = JSON.parse(readFileSync(new URL("../data/agentAutomation.json", import.meta.url), "utf8"));
const items = d.genres.flatMap((g) => g.items);
const sum = (o) => Object.values(o).reduce((a, b) => a + b, 0);

test("自動実行の本数が、分野の合計・置き場所・色とも合う（重複なし）", () => {
  const jobs = items.flatMap((i) => i.jobs);
  assert.equal(new Set(jobs).size, jobs.length, "同じ定時を2か所で数えている");
  assert.equal(jobCount(items) + d.snapshot.unlisted.jobs, d.snapshot.total);
  assert.equal(sum(d.snapshot.by_place), d.snapshot.total);
  assert.equal(sum(d.snapshot.by_state), d.snapshot.total);
  assert.equal(items.reduce((n, i) => n + (i.failing || 0), 0) + d.snapshot.unlisted.failing, d.snapshot.by_state.red);
});

test("項目名は重複せず、区分と状態は決まった値", () => {
  assert.equal(new Set(items.map((i) => i.name)).size, items.length);
  for (const i of items) {
    assert.ok(i.kind in KIND_LABEL && i.state in STATE_LABEL, i.name);
    assert.ok(i.does && i.when && i.tool, i.name);
  }
});

test("共有する物だけに絞ると、共有の無い分野は出ない", () => {
  const v = visibleGenres(d.genres, true);
  assert.ok(v.every((g) => g.items.length && g.items.every((i) => i.shared)));
  assert.equal(v.flatMap((g) => g.items).length, items.filter((i) => i.shared).length);
  assert.equal(visibleGenres(d.genres, false), d.genres);
});
