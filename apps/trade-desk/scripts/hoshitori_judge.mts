// 星取表の判定を端末に出す（読むだけ）。画面と同じ関数を使う。
//   set -a; . ~/git-repos/.env.jarvis_private; set +a
//   cd apps/trade-desk && npx --yes tsx scripts/hoshitori_judge.mts [物件idの先頭 ...]
// .mts（ESM）にしているのは top-level await のため（.ts だと tsx が cjs に変換して失敗する）。
// 物件名・金額が出るので、出力は公開の場所（PR・docs）に貼らない。
import { createClient } from "@supabase/supabase-js";
import { MARK_CHAR, STEPS, buildBoard } from "../lib/hoshitori.ts";
import { loadHoshitori } from "../lib/hoshitoriLoad.ts";

const url = process.env.JARVIS_SUPABASE_URL;
const key = process.env.JARVIS_SUPABASE_SERVICE_ROLE_KEY;
if (!url || !key) {
  console.error("JARVIS_SUPABASE_URL / JARVIS_SUPABASE_SERVICE_ROLE_KEY がありません");
  process.exit(1);
}
const board = buildBoard(await loadHoshitori(createClient(url, key, { auth: { persistSession: false } })));
const want = process.argv.slice(2);
const cards = [...board.active, ...board.passed].filter(
  (c) => !want.length || want.some((w) => c.memberIds.some((id) => id.startsWith(w)))
);
console.log(
  `判定 ${new Date().toISOString()}｜進行中 ${board.active.length}・見送り ${board.passed.length}・配信メール由来で外した ${board.excluded.length}・3日超の？ ${board.overdue.length}`
);
for (const c of cards) {
  console.log(`\n■ ${c.id.slice(0, 8)} ${c.title}｜${c.priceMan ?? "—"}万｜${c.area.label}${c.passed ? "｜見送り" : ""}`);
  console.log(
    "  " +
      STEPS.filter((s) => !s.folded)
        .map((s) => `${s.short}:${MARK_CHAR[c.cells[s.key].mark] || "・"}`)
        .join(" ")
  );
  for (const k of ["inquiry", "reply", "desk", "consult"] as const) {
    if (c.cells[k].reason) console.log(`  - ${STEPS.find((s) => s.key === k)!.label}: ${c.cells[k].reason}`);
  }
  console.log(`  次の一手: ${c.next.text}（${c.next.owner}${c.next.due ? `・期限 ${c.next.due}` : ""}）`);
  if (c.stops.length) console.log(`  止まっている理由: ${c.stops[0]}`);
}
