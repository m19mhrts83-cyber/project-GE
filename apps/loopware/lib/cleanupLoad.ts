import type { SupabaseClient } from "@supabase/supabase-js";
import { applyPending, type CleanupSnapshot, type DecisionRow } from "@/lib/cleanupBulk";

/**
 * 片付けの材料（sync_meta.todoist_cleanup_snapshot）に、反映待ち（30分ごとに Todoist へ）の判断を重ねて返す。
 * /313・/all・ホームの札・タブの札はみんなこれを使う（別々に読むと件数がずれる）。
 * まだ一度も置かれていなければ null。材料そのものが読めなければ例外。
 */
export async function loadCleanupSnapshot(sb: SupabaseClient): Promise<CleanupSnapshot | null> {
  const { data, error } = await sb.from("sync_meta").select("value").eq("key", "todoist_cleanup_snapshot").maybeSingle();
  if (error) throw new Error(error.message);
  if (!data?.value) return null;
  const snapshot = JSON.parse(String(data.value)) as CleanupSnapshot;
  // 決めたカードが戻って出ない・やる事タブにすぐ出る
  try {
    const since = new Date(Date.now() - 14 * 86400_000).toISOString();
    const [dec, done] = await Promise.all([
      sb.from("owner_decisions").select("id,action,target_id,subject,payload,decided_at").eq("surface", "todoist_313").eq("target_type", "todoist_task")
        .in("action", ["close", "drop", "reschedule", "keep_to_action"]).gte("decided_at", since).order("decided_at", { ascending: true }).limit(500),
      sb.from("owner_decisions").select("target_id").eq("surface", "todoist_313").eq("action", "done").eq("target_type", "cleanup_apply").gte("decided_at", since).limit(2000),
    ]);
    if (!dec.error && !done.error) {
      const doneIds = new Set((done.data || []).map((r: { target_id: unknown }) => String(r.target_id)));
      return applyPending(snapshot, (dec.data || []) as DecisionRow[], doneIds);
    }
  } catch {
    /* 重ねられなくても材料はそのまま返す */
  }
  return snapshot;
}
