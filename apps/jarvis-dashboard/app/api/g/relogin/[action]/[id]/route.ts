import { NextResponse, type NextRequest } from "next/server";
import { createClient, type SupabaseClient } from "@supabase/supabase-js";
import { LINK_ERROR_TEXT } from "@/lib/actionKeys";
import {
  cleanAnswer,
  errorPage,
  flashText,
  isInputKind,
  isRequestId,
  linkOk,
  macUnresponsive,
  parseAction,
  renderConfirmPage,
  renderOpenPage,
  transition,
  type ReloginAction,
  type ReloginRow,
} from "@/lib/reloginRequests";

export const runtime = "nodejs";
export const dynamic = "force-dynamic";

/**
 * 再ログインの入力ページ（ログイン不要・署名つきリンク＋短い期限）。アイテム321 P2b。
 *   開く:   GET  /api/g/relogin/open/{id}?s=     状態に合わせたページ（開くだけでは何も実行しない）
 *   あとで: GET  /api/g/relogin/later/{id}?s=    確認ページ → POST で実行
 *   手動:   GET  /api/g/relogin/manual/{id}?s=   確認ページ → POST で実行
 * POST /open は intent=start（今やる）／intent=answer（コード・画像文字を送る）。
 * 入力値はログに出さない。answer は Mac が読んだらすぐ消す。
 */

const COLS = "id,site,label,kind,state,expires_at,prompt_image,prompt_hint,result,updated_at";

function sb(): SupabaseClient | null {
  const url = (process.env.JARVIS_SUPABASE_URL || process.env.NEXT_PUBLIC_SUPABASE_URL || "").trim();
  const key = (process.env.JARVIS_SUPABASE_SERVICE_ROLE_KEY || process.env.JARVIS_SUPABASE_SECRET_KEY || "").trim();
  if (!url || !key) return null;
  return createClient(url, key, { auth: { persistSession: false } });
}

function html(body: string, status = 200) {
  return new NextResponse(body, {
    status,
    headers: {
      "Content-Type": "text/html; charset=utf-8",
      "Cache-Control": "private, no-store",
      "X-Robots-Tag": "noindex, nofollow",
      "Referrer-Policy": "no-referrer",
    },
  });
}

async function load(db: SupabaseClient, id: string): Promise<ReloginRow | null> {
  const { data } = await db.from("relogin_requests").select(COLS).eq("id", id).maybeSingle();
  return (data as ReloginRow | null) ?? null;
}

/** from の状態にある時だけ更新する。更新できたら true。 */
async function guarded(db: SupabaseClient, id: string, from: readonly string[], patch: Record<string, string | null>) {
  const { data, error } = await db.from("relogin_requests").update(patch).eq("id", id).in("state", [...from]).select("id");
  return !error && Array.isArray(data) && data.length > 0;
}

function selfUrl(request: NextRequest, action: ReloginAction, id: string) {
  return `${request.nextUrl.origin}/api/g/relogin/${action}/${id}`;
}

function back(request: NextRequest, action: ReloginAction, id: string, token: string, flash?: string) {
  const u = new URL(selfUrl(request, action, id));
  u.searchParams.set("s", token);
  if (flash) u.searchParams.set("m", flash);
  return NextResponse.redirect(u, 303);
}

async function gate(
  action: string,
  id: string,
  token: string,
): Promise<{ ok: false; res: NextResponse } | { ok: true; action: ReloginAction; db: SupabaseClient; row: ReloginRow }> {
  const a = parseAction(action);
  if (!a || !isRequestId(id)) return { ok: false, res: html(errorPage("エラー", "リンクが正しくありません"), 400) };
  const chk = linkOk(id, a, token);
  if (chk !== "ok") return { ok: false, res: html(errorPage("開けません", LINK_ERROR_TEXT[chk]), 400) };
  const db = sb();
  if (!db) return { ok: false, res: html(errorPage("設定がありません", "保存先（Supabase）の設定が未設定です"), 503) };
  const row = await load(db, id);
  if (!row) return { ok: false, res: html(errorPage("見つかりません", "この依頼は見つかりません"), 404) };
  return { ok: true, action: a, db, row };
}

export async function GET(request: NextRequest, ctx: { params: Promise<{ action: string; id: string }> }) {
  const { action, id } = await ctx.params;
  const token = (request.nextUrl.searchParams.get("s") || "").trim();
  const g = await gate(action, id, token);
  if (!g.ok) return g.res;
  let { row } = g;
  let flash = flashText(request.nextUrl.searchParams.get("m"));
  const now = Date.now();
  if (g.action === "open" && macUnresponsive(row, now)) {
    // Mac が拾わないまま時間が経った: 後から勝手に始まらないよう待ちに戻す
    const t = transition("reset_unresponsive", new Date(now).toISOString());
    if (await guarded(g.db, id, t.from, t.patch)) {
      row = { ...row, state: "waiting" };
      flash = flashText("mac_unresponsive");
    }
  }
  const url = selfUrl(request, g.action, id);
  if (g.action === "open") return html(renderOpenPage(row, { url, token, flash, nowMs: now }));
  return html(renderConfirmPage(row, g.action, { url, token }));
}

export async function POST(request: NextRequest, ctx: { params: Promise<{ action: string; id: string }> }) {
  const { action, id } = await ctx.params;
  const form = await request.formData();
  const token = String(form.get("s") || "").trim();
  const intent = String(form.get("intent") || "").trim();
  const g = await gate(action, id, token);
  if (!g.ok) return g.res;
  const nowIso = new Date().toISOString();
  const { row, db } = g;

  if (g.action === "open") {
    if (intent === "start") {
      if (!isInputKind(row.kind)) return back(request, "open", id, token, "too_late");
      const t = transition("start", nowIso);
      const ok = await guarded(db, id, t.from, t.patch);
      return back(request, "open", id, token, ok ? undefined : "too_late");
    }
    if (intent === "answer") {
      const clean = cleanAnswer(row.kind, String(form.get("answer") || ""));
      if (!clean) return back(request, "open", id, token, "bad_format");
      const t = transition("answer", nowIso, { answer: clean });
      const ok = await guarded(db, id, t.from, t.patch);
      return back(request, "open", id, token, ok ? undefined : "too_late");
    }
    return back(request, "open", id, token);
  }

  if (intent !== "confirm") return back(request, g.action, id, token);
  const t = transition(g.action, nowIso);
  await guarded(db, id, t.from, t.patch);
  return back(request, g.action, id, token);
}
