import { createClient } from "@/lib/supabase/server";
import { parseLoanConsultInput } from "@/lib/reLoanConsults";
import { NextResponse } from "next/server";

/**
 * 融資の打診・調整の記録の API 本体。案件（deal_id）と借入（loan_id）で共通。
 * 記録のみ（銀行・仲介への送信はしない）。
 */
const TABLE = "kurashift_re_loan_consults";
type Ctx = { params: Promise<{ id: string }> };
type OwnerColumn = "deal_id" | "loan_id";

async function session() {
  const supabase = await createClient();
  const {
    data: { user },
  } = await supabase.auth.getUser();
  return { supabase, user };
}

const fail = (error: string, status: number) => NextResponse.json({ error }, { status });

export function loanConsultHandlers(column: OwnerColumn) {
  async function GET(_req: Request, ctx: Ctx) {
    const { id } = await ctx.params;
    const { supabase, user } = await session();
    if (!user) return fail("unauthorized", 401);

    const [consults, lenders] = await Promise.all([
      supabase
        .from(TABLE)
        .select("*")
        .eq(column, id)
        .order("consulted_on", { ascending: false, nullsFirst: false })
        .order("created_at", { ascending: false }),
      supabase.from("kurashift_lenders").select("id, name, display_name").order("name"),
    ]);
    // 読めなかった時は「記録なし」にせず、エラーのまま返す
    const error = consults.error || lenders.error;
    if (error) return fail(error.message, 500);
    return NextResponse.json({ ok: true, consults: consults.data, lenders: lenders.data });
  }

  async function POST(req: Request, ctx: Ctx) {
    const { id } = await ctx.params;
    const { supabase, user } = await session();
    if (!user) return fail("unauthorized", 401);

    const parsed = parseLoanConsultInput(await req.json().catch(() => null));
    if (!parsed.ok) return fail(parsed.error, 400);

    const { data, error } = await supabase
      .from(TABLE)
      .insert({ ...parsed.values, [column]: id, created_by: user.email || user.id })
      .select("*")
      .single();
    if (error || !data) return fail(error?.message || "insert failed", 500);
    return NextResponse.json({ ok: true, consult: data });
  }

  async function PATCH(req: Request, ctx: Ctx) {
    const { id } = await ctx.params;
    const { supabase, user } = await session();
    if (!user) return fail("unauthorized", 401);

    const body = (await req.json().catch(() => null)) as { consult_id?: unknown } | null;
    const consultId = typeof body?.consult_id === "string" ? body.consult_id : "";
    if (!consultId) return fail("consult_id が必要です", 400);
    const parsed = parseLoanConsultInput(body);
    if (!parsed.ok) return fail(parsed.error, 400);

    const { data, error } = await supabase
      .from(TABLE)
      .update({
        ...parsed.values,
        ...(column === "loan_id" ? { loan_id: id } : {}),
        updated_at: new Date().toISOString(),
      })
      .eq("id", consultId)
      .eq(column, id)
      .select("*")
      .maybeSingle();
    if (error) return fail(error.message, 500);
    if (!data) return fail("not found", 404);
    return NextResponse.json({ ok: true, consult: data });
  }

  return { GET, POST, PATCH };
}
