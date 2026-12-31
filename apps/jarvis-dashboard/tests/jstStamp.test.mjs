import test from 'node:test';
import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';

// 値は架空。Mac（日本時間）と Vercel（UTC）の両方の時間帯で別のプロセスを動かし、同じ表示になることを見る
const cases = [
  ['2026/01/05 08:03', '2026/01/05 08:03'], // 時差の印なし＝日本時間のまま
  ['2026/01/05', '2026/01/05'], // 日付だけの時は、無い時刻を作らない
  ['2026-01-05T08:03:00', '2026/01/05 08:03'],
  ['2026-01-04T23:03:00+00:00', '2026/01/05 08:03'], // 時差の印あり＝日本時間へ直す
  ['2026-01-04T23:03:00.123Z', '2026/01/05 08:03'],
  ['2026-01-05T08:03:00+09:00', '2026/01/05 08:03'],
  ['時刻ではない', ''],
];
const mod = new URL('../lib/commHistory.ts', import.meta.url).href;
const code = `const { jstStamp } = await import(${JSON.stringify(mod)});
console.log(JSON.stringify([new Date(2026, 0, 5).getTimezoneOffset(), ${JSON.stringify(cases)}.map(([v]) => jstStamp(v))]));`;

for (const [tz, offset] of [['Asia/Tokyo', -540], ['UTC', 0]]) {
  test(`jstStamp は ${tz} で動かしても同じ日本時間`, () => {
    const out = execFileSync(process.execPath, ['--experimental-strip-types', '--input-type=module', '-e', code], {
      env: { ...process.env, TZ: tz },
      encoding: 'utf8',
      stdio: ['ignore', 'pipe', 'ignore'],
    });
    const [got, stamps] = JSON.parse(out);
    assert.equal(got, offset); // 時間帯が本当に切り替わっているか
    assert.deepEqual(stamps, cases.map(([, want]) => want));
  });
}
