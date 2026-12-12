import { NextResponse } from "next/server";
import { botForbidden } from "@/lib/actor";
import { serviceClient } from "@/lib/supabase";
import { writeDecision } from "@/lib/ownerDecisionLog";
import type { DecisionInput } from "@/lib/decisionContract";
import { mergeActions, pendingLast, type CleanupSnapshot, type DecisionRow } from "@/lib/cleanupBulk";

export const runtime = "nodejs";
export const dynamic = "force-dynamic";

const MAX_ROWS = 150;

/** 片付け候補（sync_meta.todoist_cleanup_snapshot）と、反映待ちの件数 */
export async function GET() {
  const sb = serviceClient();
  if (!sb) return NextResponse.json({ ok: false, error: "supabase_unconfigured" }, { status: 503 });
  const { data, error } = await sb.from("sync_meta").select("value,updated_at").eq("key", "todoist_cleanup_snapshot").maybeSingle();
  if (error) return NextResponse.json({ ok: false, error: error.message }, { status: 500 });
  let snapshot: CleanupSnapshot | null = null;
  try {
    snapshot = data?.value ? (JSON.parse(String(data.value)) as CleanupSnapshot) : null;
  } catch {
    snapshot = null;
  }
  // 反映待ち（30分ごとに Todoist へ）の判断を重ねる。決めたカードが戻って出ない・やる事タブにすぐ出る
  if (snapshot) {
    try {
      const since = new Date(Date.now() - 14 * 86400_000).toISOString();
      const [dec, done] = await Promise.all([
        sb.from("owner_decisions").select("id,action,target_id,subject,payload,decided_at").eq("surface", "todoist_313").eq("target_type", "todoist_task")
          .in("action", ["close", "drop", "reschedule", "keep_to_action"]).gte("decided_at", since).order("decided_at", { ascending: true }).limit(500),
        sb.from("owner_decisions").select("target_id").eq("surface", "todoist_313").eq("action", "done").eq("target_type", "cleanup_apply").gte("decided_at", since).limit(2000),
      ]);
      if (!dec.error && !done.error) {
        const rows = (dec.data || []) as DecisionRow[];
        const doneIds = new Set((done.data || []).map((r: { target_id: unknown }) => String(r.target_id)));
        const pend = pendingLast(rows, doneIds);
        snapshot = {
          ...snapshot,
          cards: (snapshot.cards || []).filter((c) => !pend.has(String(c.id))),
          actions: mergeActions(snapshot.actions || [], rows, doneIds),
        };
      }
    } catch {
      /* 重ねられなくても材料はそのまま返す */
    }
  }
  return NextResponse.json({ ok: true, snapshot });
}

/** 確定。選んだカードだけ判断の行を書く（反映は 30 分ごとのスクリプトが Todoist に行う。やる事の ラベル・期日・次の一手 もそこで付く） */
export async function POST(req: Request) {
  const blocked = await botForbidden(req);
  if (blocked) return blocked;
  let body: { decisions?: DecisionInput[] };
  try {
    body = await req.json();
  } catch {
    return NextResponse.json({ ok: false, error: "bad json" }, { status: 400 });
  }
  const list = (body.decisions || []).filter(
    (d) => d && d.surface === "todoist_313" && d.targetType === "todoist_task" && (d.payload as { bulk?: boolean } | undefined)?.bulk,
  );
  if (!list.length) return NextResponse.json({ ok: false, error: "no decisions" }, { status: 400 });
  if (list.length > MAX_ROWS) return NextResponse.json({ ok: false, error: `too many (max ${MAX_ROWS})` }, { status: 413 });
  const sb = serviceClient();
  if (!sb) return NextResponse.json({ ok: false, error: "supabase_unconfigured" }, { status: 503 });
  let saved = 0;
  const failed: string[] = [];
  const savedIds: string[] = [];
  for (const d of list) {
    const r = await writeDecision(sb, { ...d, source: "loopware" });
    if (r.ok && r.persisted) {
      saved += 1;
      savedIds.push(d.targetId);
    } else failed.push(`${d.action}:${d.targetId}`);
  }
  return NextResponse.json({ ok: failed.length === 0, saved, savedIds, failed }, { status: failed.length ? 207 : 200 });
}
