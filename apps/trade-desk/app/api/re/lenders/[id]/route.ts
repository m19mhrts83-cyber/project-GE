import { createClient } from "@/lib/supabase/server";
import { parseLoanConsultInput } from "@/lib/reLoanConsults";
import { NextResponse } from "next/server";

type Ctx = { params: Promise<{ id: string }> };
const fail = (error: string, status: number) => NextResponse.json({ error }, { status });
async function session(ctx: Ctx) {
  const { id } = await ctx.params;
  const db = await createClient();
  const { data: { user } } = await db.auth.getUser();
  const lender = user ? await db.from("kurashift_lenders").select("id").eq("id", id).eq("active", true).maybeSingle() : null;
  return { db, user, id, lender };
}
export async function GET(req: Request, ctx: Ctx) {
  const { db, user, id, lender } = await session(ctx);
  if (!user) return fail("ログインが必要です", 401);
  if (lender?.error) return fail("金融機関を取得できません", 503);
  if (!lender?.data) return fail("金融機関が見つかりません", 404);
  const offset = Number(new URL(req.url).searchParams.get("offset") || 0);
  if (!Number.isSafeInteger(offset) || offset < 0) return fail("ページ指定が不正です", 400);
  const [consults, loans, intel] = await Promise.all([
    db.from("kurashift_re_loan_consults").select("*").eq("lender_id", id)
      .order("consulted_on", { ascending: false, nullsFirst: false }).order("created_at", { ascending: false }).order("id").range(offset, offset + 100),
    db.rpc("kurashift_lender_loan_items", { p_lender_id: id, p_offset: offset }),
    db.from("kurashift_lender_intel").select("id,observed_on,summary,source_kind,source_ref,income_requirement,specialty")
      .eq("lender_id", id).order("observed_on", { ascending: false, nullsFirst: false }).order("id").range(offset, offset + 100),
  ]);
  return NextResponse.json({
    consults: consults.error ? null : (consults.data || []).slice(0, 100),
    loans: loans.error ? null : (loans.data || []).slice(0, 100),
    intel: intel.error ? null : (intel.data || []).slice(0, 100),
    consultError: consults.error ? "アプローチ記録を取得できません。再読込してください。" : null,
    loanError: loans.error ? "融資情報を取得できません。読取関数の適用状況と権限を確認してください。" : null,
    intelError: intel.error ? "既存の検討材料を取得できません。再読込してください。" : null,
    more: (consults.data?.length || 0) > 100 || (loans.data?.length || 0) > 100 || (intel.data?.length || 0) > 100,
  }, { headers: { "Cache-Control": "no-store" } });
}
export async function POST(req: Request, ctx: Ctx) {
  const { db, user, id, lender } = await session(ctx);
  if (!user) return fail("ログインが必要です", 401);
  if (lender?.error) return fail("金融機関を取得できません", 503);
  if (!lender?.data) return fail("金融機関が見つかりません", 404);
  const raw = await req.json().catch(() => null);
  if (!raw || typeof raw !== "object" || Array.isArray(raw)) return fail("入力が不正です", 400);
  // この入口は銀行単位の記録だけ。物件・借入・他行へ付け替える入力は受け付けない。
  const allowed = ["consulted_on", "response_on", "lender_branch", "via_person", "channel", "ask_notes", "reason", "status", "next_action"];
  const body = Object.fromEntries(allowed.filter(k => k in raw).map(k => [k, raw[k]]));
  if (Object.values(body).some(v => typeof v !== "string" || v.length > 5000)) return fail("文字数または入力形式を確認してください", 400);
  const parsed = parseLoanConsultInput(body);
  if (!parsed.ok) return fail(parsed.error, 400);
  if (!parsed.values.consulted_on || (!parsed.values.reason && !parsed.values.ask_notes)) return fail("打診日と内容を入力してください", 400);
  const { error } = await db.from("kurashift_re_loan_consults").insert({
    ...parsed.values, lender_id: id, created_by: user.id,
  });
  if (error) return fail("保存できませんでした。権限と入力を確認してください", 503);
  return NextResponse.json({ ok: true }, { status: 201 });
}
