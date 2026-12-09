import { NextResponse, type NextRequest } from "next/server";
import { createClient, type SupabaseClient } from "@supabase/supabase-js";
import {
  PICK_LINK_ERROR,
  WATCH_ASK_TABLE,
  confirmPage,
  messagePage,
  parsePick,
  pickLinkOk,
  receivedPage,
  type WatchAskPick,
} from "@/lib/watchAskPick";

export const runtime = "nodejs";
export const dynamic = "force-dynamic";

/**
 * 判断 DM のボタン（ログイン不要・署名つきリンク・7日）。
 *   GET  /api/g/wa/{ask_id}?b=&i=&c=&l=&s=   開くだけでは記録しない。その場で POST を送るページを返す
 *   POST /api/g/wa/{ask_id}                   署名を確かめて記録し「受けました：<選択>」
 * 1 つの問いは最初の 1 回だけ受ける（watch_ask_picks の主キー）。届けるのは Mac（scripts/watch_ask_inbox.py）。
 */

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

type Gate = { ok: false; res: NextResponse } | { ok: true; pick: WatchAskPick; token: string; db: SupabaseClient };

function gate(id: string, get: (k: string) => string | null): Gate {
  const pick = parsePick(id, get);
  if (!pick) return { ok: false, res: html(messagePage("開けません", PICK_LINK_ERROR.bad), 400) };
  const token = String(get("s") || "").trim();
  const chk = pickLinkOk(pick, token);
  if (chk !== "ok") return { ok: false, res: html(messagePage("開けません", PICK_LINK_ERROR[chk]), 400) };
  const db = sb();
  if (!db) return { ok: false, res: html(messagePage("設定がありません", "保存先（Supabase）の設定が未設定です"), 503) };
  return { ok: true, pick, token, db };
}

async function existingLabel(db: SupabaseClient, askId: string): Promise<string | null> {
  const { data } = await db.from(WATCH_ASK_TABLE).select("choice,choice_label").eq("ask_id", askId).maybeSingle();
  if (!data) return null;
  const row = data as { choice: number; choice_label: string };
  return `${row.choice} ${row.choice_label}`;
}

export async function GET(request: NextRequest, ctx: { params: Promise<{ id: string }> }) {
  const { id } = await ctx.params;
  const sp = request.nextUrl.searchParams;
  const g = gate(id, (k) => sp.get(k));
  if (!g.ok) return g.res;
  const prev = await existingLabel(g.db, id);
  if (prev) return html(receivedPage(prev, true));
  return html(confirmPage(g.pick, `${request.nextUrl.origin}/api/g/wa/${id}`, g.token));
}

export async function POST(request: NextRequest, ctx: { params: Promise<{ id: string }> }) {
  const { id } = await ctx.params;
  let form: FormData;
  try {
    form = await request.formData();
  } catch {
    return html(messagePage("開けません", PICK_LINK_ERROR.bad), 400);
  }
  const g = gate(id, (k) => {
    const v = form.get(k);
    return typeof v === "string" ? v : null;
  });
  if (!g.ok) return g.res;
  const { pick, db } = g;
  const { error } = await db.from(WATCH_ASK_TABLE).insert({
    ask_id: pick.askId,
    bot: pick.bot,
    item: pick.item,
    choice: pick.choice,
    choice_label: pick.label,
  });
  if (error) {
    if (error.code === "23505") {
      const prev = await existingLabel(db, id);
      return html(receivedPage(prev || `${pick.choice} ${pick.label}`, true));
    }
    return html(messagePage("記録できませんでした", "番号か言葉で DM に返信してください。"), 500);
  }
  return html(receivedPage(`${pick.choice} ${pick.label}`, false));
}
