import { NextResponse } from "next/server";
import { serviceClient } from "@/lib/supabase";
import { dashboardBase, loadDeskCards, loadLeftCards } from "@/lib/desk";
import { outcomeOf, tally, weekStartIso } from "@/lib/decisionContract";

export const runtime = "nodejs";
export const dynamic = "force-dynamic";

/** 判断デスクのカード。?surface=triage&item=<triage_item_id>、残り案件は &view=left */
export async function GET(req: Request) {
  const u = new URL(req.url);
  const surface = u.searchParams.get("surface") || "triage";
  if (surface !== "triage") {
    return NextResponse.json({ ok: false, error: "この画面はまだメール（triage）だけです" }, { status: 400 });
  }
  const sb = serviceClient();
  if (!sb) return NextResponse.json({ ok: true, persisted: false, cards: [], tally: tally([]), dashboard: dashboardBase() });
  try {
    const view = u.searchParams.get("view");
    const cards =
      view === "left" ? await loadLeftCards(sb) : await loadDeskCards(sb, { item: u.searchParams.get("item") });
    const { data } = await sb
      .from("owner_decisions")
      .select("action,payload,surface,target_id,subject,note,decided_at")
      .like("surface", "triage%")
      .gte("decided_at", weekStartIso())
      .order("decided_at", { ascending: false })
      .limit(2000);
    // 直近に決めた5件（右の列の履歴。すでに読んでいる行から取るだけで、新しい読み取りは足さない）
    const recent = (data || [])
      .filter((r) => r.surface === "triage" && r.target_id && !(r.payload && r.payload.source_detail === "auto_policy"))
      .slice(0, 5)
      .map((r) => ({
        itemId: String(r.target_id),
        subject: r.subject ? String(r.subject) : "",
        outcome: r.payload && typeof r.payload.outcome === "string" ? r.payload.outcome : outcomeOf(String(r.action)),
        note: r.note ? String(r.note).slice(0, 80) : "",
        at: String(r.decided_at),
      }));
    return NextResponse.json(
      { ok: true, persisted: true, cards, tally: tally(data || []), recent, dashboard: dashboardBase() },
      { headers: { "cache-control": "private, no-store" } },
    );
  } catch (e) {
    return NextResponse.json({ ok: false, error: e instanceof Error ? e.message : String(e) }, { status: 500 });
  }
}
