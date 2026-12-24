import { createClient } from "@/lib/supabase/server";
import { parseFieldPatch } from "@/lib/reDealFields";
import { NextResponse } from "next/server";

/**
 * 戸建ての工程一覧（アイテム612）— 案件ごとの field_values の読み書き。
 * 一覧（field_id・表示名）は lib/reDealFields.ts。記録のみ（対外送信はしない）。
 */
const TABLE = "kurashift_re_deal_field_values";
const COLUMNS =
  "field_id, value_text, value_number, source_type, source_ref, source_excerpt, confidence, status, verified_at, check_owner, check_due, updated_at";
type Ctx = { params: Promise<{ id: string }> };

const fail = (error: string, status: number) => NextResponse.json({ error }, { status });

async function session() {
  const supabase = await createClient();
  const {
    data: { user },
  } = await supabase.auth.getUser();
  return { supabase, user };
}

export async function GET(_req: Request, ctx: Ctx) {
  const { id } = await ctx.params;
  const { supabase, user } = await session();
  if (!user) return fail("unauthorized", 401);

  const { data, error } = await supabase
    .from(TABLE)
    .select(COLUMNS)
    .eq("deal_id", id)
    .order("check_due", { ascending: true, nullsFirst: false });
  // 読めなかった時は「値なし」にせず、エラーのまま返す
  if (error) return fail(error.message, 500);
  return NextResponse.json({ ok: true, fields: data || [] });
}

export async function PATCH(req: Request, ctx: Ctx) {
  const { id } = await ctx.params;
  const { supabase, user } = await session();
  if (!user) return fail("unauthorized", 401);

  const parsed = parseFieldPatch(await req.json().catch(() => null));
  if (!parsed.ok) return fail(parsed.error, 400);
  const updatedAt = new Date().toISOString();

  if (parsed.action !== "save") {
    // 確かめ済み・却下は、ある行だけ（担当・日は触らない）
    const { data, error } = await supabase
      .from(TABLE)
      .update({ ...parsed.values, updated_at: updatedAt })
      .eq("deal_id", id)
      .eq("field_id", parsed.field_id)
      .select(COLUMNS)
      .maybeSingle();
    if (error) return fail(error.message, 500);
    if (!data) return fail("まだ行がありません（先に値か担当を入れてください）", 404);
    return NextResponse.json({ ok: true, field: data });
  }

  const { data, error } = await supabase
    .from(TABLE)
    .upsert(
      { deal_id: id, field_id: parsed.field_id, ...parsed.values, updated_at: updatedAt },
      { onConflict: "deal_id,field_id" }
    )
    .select(COLUMNS)
    .single();
  if (error || !data) return fail(error?.message || "保存できませんでした", 500);
  return NextResponse.json({ ok: true, field: data });
}
