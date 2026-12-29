import { createClient } from "@/lib/supabase/server";
import { NextResponse } from "next/server";

export async function PATCH(req: Request, ctx: { params: Promise<{ id: string }> }) {
  const db = await createClient();
  const { data: { user } } = await db.auth.getUser();
  if (!user) return NextResponse.json({ error: "ログインが必要です" }, { status: 401 });
  const body = await req.json().catch(() => null);
  if (!body || Array.isArray(body) || !Object.hasOwn(body, "relationship_status") ||
      ![null, "active", "ended"].includes(body.relationship_status)) {
    return NextResponse.json({ error: "取引状態を選んでください" }, { status: 400 });
  }
  const { id } = await ctx.params;
  // 認証ユーザーのクライアントを使う。名簿確認は既存のマスタRLSに委ねる。
  const { data, error } = await db.from("kurashift_lenders")
    .update({ relationship_status: body.relationship_status })
    .eq("id", id).eq("active", true).select("id,relationship_status").maybeSingle();
  if (error) return NextResponse.json({ error: "取引状態を保存できませんでした" }, { status: 503 });
  if (!data) return NextResponse.json({ error: "更新できる金融機関がありません" }, { status: 404 });
  return NextResponse.json({ ok: true, relationship_status: data.relationship_status });
}
