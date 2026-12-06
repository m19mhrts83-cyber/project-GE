import { NextResponse } from "next/server";
import { serviceClient } from "@/lib/supabase";
import { currentActor } from "@/lib/actor";
import { BOT_FORBIDDEN_BODY } from "@/lib/access";
import { parseActBody } from "@/lib/dealsCore";
import { actOnDeal } from "@/lib/dealsLoad";

export const runtime = "nodejs";
export const dynamic = "force-dynamic";

/**
 * 物件の判断ボタン。act = inquiry_draft（問い合わせメールの下書きを頼む）／deep_research（詳しい調査に回す）／pass（見送る）。
 * 送信・削除・課金はしない。下書きは依頼を積むだけで、送るのは既存の了承の流れ。
 * ボットは依頼を積めるが、見送り（物件の状態を変える）は松野さんだけ。
 */
export async function POST(req: Request) {
  let raw: unknown;
  try {
    raw = await req.json();
  } catch {
    return NextResponse.json({ ok: false, error: "bad json" }, { status: 400 });
  }
  const p = parseActBody(raw);
  if (!p.ok) return NextResponse.json({ ok: false, error: p.error }, { status: 400 });
  const actor = await currentActor(req);
  if (p.v.act === "pass" && actor === "bot") return NextResponse.json(BOT_FORBIDDEN_BODY, { status: 403 });
  const sb = serviceClient();
  if (!sb) return NextResponse.json({ ok: false, error: "supabase_unconfigured" }, { status: 503 });
  try {
    const r = await actOnDeal(sb, p.v, actor);
    if (!r.ok) return NextResponse.json({ ok: false, error: r.error }, { status: r.status });
    return NextResponse.json({ ...r, actor });
  } catch (e) {
    return NextResponse.json({ ok: false, error: e instanceof Error ? e.message : String(e) }, { status: 500 });
  }
}
