import assert from "node:assert/strict";
import { countGreenWeeks, countLiveTrades, recordGreenSignals, type SettingsStore } from "./paperScorecardKpi";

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
  assert.equal(await recordGreenSignals(a.store, { greenCount: 1, total: 7 }, AT, null), 1);
  assert.deepEqual(JSON.parse(a.s.row!), {
    ...initial,
    measurements: { mirror_equal: initial.measurements.mirror_equal, green_signals: { value: 1, observed_at: AT } },
  });

  // measurements がまだ無い行。0個も実測として書く
  const b = memory(JSON.stringify({ current_stage: "R0" }));
  await recordGreenSignals(b.store, { greenCount: 0, total: 7 }, AT, null);
  assert.deepEqual(JSON.parse(b.s.row!).measurements, { green_signals: { value: 0, observed_at: AT } });

  // 同時の編集は読み直して残す
  const c = memory(JSON.stringify(initial), 1);
  await recordGreenSignals(c.store, { greenCount: 2, total: 7 }, AT, null);
  assert.equal(JSON.parse(c.s.row!).current_stage, "R1");
  assert.equal(JSON.parse(c.s.row!).measurements.green_signals.value, 2);

  // 競合が続く・行が無い・7つでない時は書かない
  const d = memory(JSON.stringify(initial), 3);
  await assert.rejects(recordGreenSignals(d.store, { greenCount: 2, total: 7 }, AT, null));
  await assert.rejects(recordGreenSignals(memory(null).store, { greenCount: 2, total: 7 }, AT, null));
  const e = memory(JSON.stringify(initial));
  await assert.rejects(recordGreenSignals(e.store, { greenCount: 6, total: 6 }, AT, null));
  assert.equal(d.s.writes + e.s.writes, 0);

  // green_weeks は数えられた時だけ、0週も実測として書く
  const f = memory(JSON.stringify(initial));
  await recordGreenSignals(f.store, { greenCount: 1, total: 7 }, AT, 0);
  assert.deepEqual(JSON.parse(f.s.row!).measurements, {
    mirror_equal: initial.measurements.mirror_equal,
    green_signals: { value: 1, observed_at: AT },
    green_weeks: { value: 0, observed_at: AT },
  });

  // 実売買の記録: 読めた時だけ書き、0件も実測として書く
  const g = memory(JSON.stringify(initial));
  await recordGreenSignals(g.store, { greenCount: 1, total: 7 }, AT, null, 0);
  assert.deepEqual(JSON.parse(g.s.row!).measurements.live_trades, { value: 0, observed_at: AT });
  assert.equal(countLiveTrades([]), 0);
  assert.equal(countLiveTrades([{ payload: { fills: [{}, {}] } }, { payload: { fills: [{}] } }]), 3);
  assert.throws(() => countLiveTrades([{ payload: { fills: [{}] } }, { payload: {} }]));
  assert.throws(() => countLiveTrades([{ payload: null }]));

  // すべて🟢が続いた週
  const card = (to: string, greenCount = 7, from = "2026-12-12") => ({ from, to, greenCount, total: 7 });
  const sat = ["2027-02-06", "2027-02-13", "2027-02-20", "2027-02-27"].map((d) => card(d));
  assert.equal(countGreenWeeks(sat, sat[3]!), 4);
  assert.equal(countGreenWeeks(sat.slice(0, 3), sat[3]!), 4); // 今週の分がまだ履歴に無くても数える
  assert.equal(countGreenWeeks([], card("2026-12-26", 1)), 0);
  // 今週が7つそろわなければ0に戻る／途中の週が欠ければそこまで
  assert.equal(countGreenWeeks(sat.slice(0, 3), card("2027-02-27", 6)), 0);
  assert.equal(countGreenWeeks([sat[0]!, sat[2]!], sat[3]!), 2);
  // 土曜の分があれば平日の書き出しは週の結果を変えない。土曜に出せず月曜に出した分は、その土曜の週
  assert.equal(countGreenWeeks(sat, card("2027-03-01", 3)), 4);
  assert.equal(countGreenWeeks([sat[0]!, sat[1]!, card("2027-02-22")], sat[3]!), 4);
  // 期間の始まりが違うものと、今より後の日付は使わない
  assert.equal(countGreenWeeks([...sat.slice(0, 2), card("2027-02-20", 7, "2026-08-12")], sat[3]!), 1);
  assert.equal(countGreenWeeks(sat, sat[1]!), 2);

  console.log("paperScorecardKpi.selftest OK");
}

main().catch((err) => {
  console.error(err);
  process.exit(1);
});
