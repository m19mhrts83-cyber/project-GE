import { NextResponse } from "next/server";
import { serviceClient } from "@/lib/supabase";
import { loadDealCards } from "@/lib/dealsLoad";

export const runtime = "nodejs";
export const dynamic = "force-dynamic";

/** 物件の一覧（未判断の新着＋依頼のある物件）。/deals が読む */
export async function GET() {
  const sb = serviceClient();
  if (!sb) return NextResponse.json({ ok: true, persisted: false, cards: [], requestsReady: false });
  try {
    const r = await loadDealCards(sb);
    return NextResponse.json({ ok: true, persisted: true, ...r }, { headers: { "cache-control": "private, no-store" } });
  } catch (e) {
    return NextResponse.json({ ok: false, error: e instanceof Error ? e.message : String(e) }, { status: 500 });
  }
}
