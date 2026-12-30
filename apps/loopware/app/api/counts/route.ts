import { NextResponse } from "next/server";
import { serviceClient } from "@/lib/supabase";
import { loadCleanupSnapshot } from "@/lib/cleanupLoad";
import { loadOpenTopics312 } from "@/lib/topics312";
import { loadCloseLeak } from "@/lib/closeLeakLoad";
import { loadProposalCandidates } from "@/lib/proposalCandidates";

export const runtime = "nodejs";
export const dynamic = "force-dynamic";

/**
 * タブのバッジ用の「残り件数」。
 * topics=312の決めていないお題／missIds=提案を仕分ける候補／cleanup=まとめて片付ける候補。
 * closeLeak=313 閉じ漏れ（Mac の検知が sync_meta.todoist_313_close_leak に置いた件のうち未判断）。
 * 読めなかったもの・まだ一度も置かれていないものは null（0件と区別する）。
 */
export async function GET() {
  const sb = serviceClient();
  if (!sb) return NextResponse.json({ ok: false, error: "supabase_unconfigured" }, { status: 503 });
  const out: { topics: number | null; missIds: string[] | null; cleanup: number | null; closeLeak: number | null; actions: number | null } = {
    topics: null,
    missIds: null,
    cleanup: null,
    closeLeak: null,
    actions: null,
  };
  await Promise.all([
    (async () => {
      try {
        out.topics = (await loadOpenTopics312(sb)).length;
      } catch {
        /* null のまま */
      }
    })(),
    (async () => {
      try {
        const got = await loadProposalCandidates(sb);
        out.missIds = got ? got.candidates.map((c) => c.id) : [];
      } catch {
        /* null のまま */
      }
    })(),
    (async () => {
      try {
        const snap = await loadCleanupSnapshot(sb);
        out.cleanup = snap?.cards?.length ?? 0;
        out.actions = snap?.actions?.length ?? 0;
      } catch {
        /* null のまま */
      }
    })(),
    (async () => {
      try {
        const { snapshot, cards } = await loadCloseLeak(sb);
        out.closeLeak = snapshot ? cards.length : null;
      } catch {
        /* null のまま */
      }
    })(),
  ]);
  return NextResponse.json({ ok: true, ...out }, { headers: { "cache-control": "private, no-store" } });
}
