import assert from "node:assert/strict";
import { recordGreenSignals, type SettingsStore } from "./paperScorecardKpi";

const AT = "2026-12-26T01:30:00.000Z";
const initial = {
  current_stage: "R0",
  thresholds: { green_signals: 7 },
  measurements: { mirror_equal: { value: 1, observed_at: "x" }, green_signals: { value: 5, observed_at: "old" } },
};

function memory(start: string | null, conflicts = 0) {
  const s = { row: start, writes: 0 };
  const store: SettingsStore = {
    read: async () => s.row,
    replace: async (before, after) => {
      if (conflicts-- > 0) {
        // 読んだ後に別の書き手が段を変えた
        s.row = JSON.stringify({ ...JSON.parse(s.row!), current_stage: "R1" });
        return false;
      }
      if (s.row !== before) return false;
      s.row = after;
      s.writes += 1;
      return true;
    },
  };
  return { s, store };
}

async function main() {
  // green_signals だけが替わり、ほかは残る
  const a = memory(JSON.stringify(initial));
  assert.equal(await recordGreenSignals(a.store, { greenCount: 1, total: 7 }, AT), 1);
  assert.deepEqual(JSON.parse(a.s.row!), {
    ...initial,
    measurements: { mirror_equal: initial.measurements.mirror_equal, green_signals: { value: 1, observed_at: AT } },
  });

  // measurements がまだ無い行。0個も実測として書く
  const b = memory(JSON.stringify({ current_stage: "R0" }));
  await recordGreenSignals(b.store, { greenCount: 0, total: 7 }, AT);
  assert.deepEqual(JSON.parse(b.s.row!).measurements, { green_signals: { value: 0, observed_at: AT } });

  // 同時の編集は読み直して残す
  const c = memory(JSON.stringify(initial), 1);
  await recordGreenSignals(c.store, { greenCount: 2, total: 7 }, AT);
  assert.equal(JSON.parse(c.s.row!).current_stage, "R1");
  assert.equal(JSON.parse(c.s.row!).measurements.green_signals.value, 2);

  // 競合が続く・行が無い・7つでない時は書かない
  const d = memory(JSON.stringify(initial), 3);
  await assert.rejects(recordGreenSignals(d.store, { greenCount: 2, total: 7 }, AT));
  await assert.rejects(recordGreenSignals(memory(null).store, { greenCount: 2, total: 7 }, AT));
  const e = memory(JSON.stringify(initial));
  await assert.rejects(recordGreenSignals(e.store, { greenCount: 6, total: 6 }, AT));
  assert.equal(d.s.writes + e.s.writes, 0);

  console.log("paperScorecardKpi.selftest OK");
}

main().catch((err) => {
  console.error(err);
  process.exit(1);
});
