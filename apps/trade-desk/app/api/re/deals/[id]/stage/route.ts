import { createClient } from "@/lib/supabase/server";
import { NextResponse } from "next/server";
import { isDealStage, recordDealStage } from "@/lib/reDealStage";

/**
 * 物件の段階を松野さんが手で変える（内見・買付・融資・決済の自動の書き手は無いため）。
 * 記録のみ（仲介・銀行への送信はしない）。履歴は kurashift_re_deal_stage_events。
 */
export async function POST(
  req: Request,
  ctx: { params: Promise<{ id: string }> }
) {
  const { id } = await ctx.params;
  const supabase = await createClient();
  const {
    data: { user },
  } = await supabase.auth.getUser();
  if (!user) {
    return NextResponse.json({ error: "unauthorized" }, { status: 401 });
  }
  const body = await req.json().catch(() => ({}));
  if (!isDealStage(body.stage)) {
    return NextResponse.json({ error: "stage が不正です" }, { status: 400 });
  }
  const note = typeof body.note === "string" ? body.note.slice(0, 500) : null;
  const res = await recordDealStage(supabase, id, body.stage, {
    actor: `owner:${user.email ?? user.id}`,
    note,
  });
  if (!res.ok) {
    return NextResponse.json({ error: res.error }, { status: 400 });
  }
  return NextResponse.json(res);
}
