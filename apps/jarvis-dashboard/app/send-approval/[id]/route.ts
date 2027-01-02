import { NextResponse, type NextRequest } from "next/server";
import { LINK_ERROR_TEXT } from "@/lib/actionKeys";
import { createServiceClient } from "@/lib/supabase/admin";
import { createClient } from "@/lib/supabase/server";
import {
  approvalLinkCheck,
  approvalUrl,
  flashText,
  isApprovalId,
  messagePage,
  notifyPressed,
  renderApprovalPage,
  ROW_COLS,
  type ApprovalRow,
  type PressResult,
  type Viewer,
} from "@/lib/sendApproval";

export const runtime = "nodejs";
export const dynamic = "force-dynamic";

/**
 * 送信の承認ページ（アイテム709）。ログインは middleware が求める（/api/g/ と違い、素通しにしない）。
 *   GET  見せるだけ。何も変えない。
 *   POST 「この内容で送信する」。本人のログインのまま DB の関数を呼ぶ（service_role では押せない）。
 */

function html(body: string, status = 200) {
  return new NextResponse(body, {
    status,
    headers: {
      "Content-Type": "text/html; charset=utf-8",
      "Cache-Control": "private, no-store",
      "X-Robots-Tag": "noindex, nofollow",
      "Referrer-Policy": "no-referrer",
      "X-Frame-Options": "DENY",
      "Content-Security-Policy": "frame-ancestors 'none'",
    },
  });
}

function badLink(id: string, token: string): NextResponse | null {
  if (!isApprovalId(id)) return html(messagePage("開けません", "リンクが正しくありません"), 400);
  const chk = approvalLinkCheck(id, token);
  return chk === "ok" ? null : html(messagePage("開けません", LINK_ERROR_TEXT[chk]), 400);
}

export async function GET(request: NextRequest, ctx: { params: Promise<{ id: string }> }) {
  const { id } = await ctx.params;
  const token = (request.nextUrl.searchParams.get("s") || "").trim();
  const { data: who, error: whoErr } = await (await createClient()).rpc("send_approval_viewer");
  if (whoErr) return html(messagePage("いまは開けません", "ログインの確認ができませんでした。少し待って開き直してください"), 503);
  const viewer = who as Viewer;
  // 承認の画面は松野さん本人だけ（ボット用ログインには中身を出さない。アイテム855）
  if (viewer !== "owner") {
    return html(messagePage("開けません", "このアカウントでは見られません"), 403);
  }
  const bad = badLink(id, token);
  if (bad) return bad;
  const db = createServiceClient();
  if (!db) return html(messagePage("設定がありません", "保存先（Supabase）の設定が未設定です"), 503);
  const { data, error } = await db.from("send_approvals").select(ROW_COLS).eq("id", id).maybeSingle();
  if (error) return html(messagePage("いまは開けません", "依頼を読めませんでした。少し待って開き直してください"), 503);
  if (!data) return html(messagePage("見つかりません", "この依頼は見つかりません"), 404);
  const row = data as unknown as ApprovalRow;
  let latestUrl = "";
  if (row.state === "superseded" && row.case_key) {
    const { data: last } = await db
      .from("send_approvals")
      .select("id,expires_at")
      .eq("case_key", row.case_key)
      .order("version", { ascending: false })
      .limit(1)
      .maybeSingle();
    if (last && last.id !== row.id) latestUrl = approvalUrl("", String(last.id), String(last.expires_at));
  }
  return html(
    renderApprovalPage(row, {
      latestUrl,
      url: request.nextUrl.pathname,
      token,
      viewer,
      flash: flashText(request.nextUrl.searchParams.get("m")),
      nowMs: Date.now(),
    }),
  );
}

export async function POST(request: NextRequest, ctx: { params: Promise<{ id: string }> }) {
  const { id } = await ctx.params;
  const form = await request.formData();
  const token = String(form.get("s") || "").trim();
  const hash = String(form.get("h") || "").trim();
  const bad = badLink(id, token);
  if (bad) return bad;

  const { data, error } = await (await createClient()).rpc(
    "send_approval_press",
    hash ? { p_id: id, p_hash: hash } : { p_id: id }, // 印は、押した画面に出ていた物。版より前の依頼には無い
  );
  const r = (data ?? { ok: false }) as PressResult;
  let flash = "";
  if (error) {
    console.warn(`send_approval press failed: ${error.code || "unknown"}`);
    flash = "error";
  } else if (!r.ok) {
    flash = r.reason || "error";
  } else if (await notifyPressed(r)) {
    await createServiceClient()?.from("send_approvals").update({ notified_at: new Date().toISOString() }).eq("id", id);
  }
  const u = new URL(request.nextUrl.pathname, request.nextUrl.origin);
  u.searchParams.set("s", token);
  if (flash) u.searchParams.set("m", flash);
  return NextResponse.redirect(u, 303);
}
