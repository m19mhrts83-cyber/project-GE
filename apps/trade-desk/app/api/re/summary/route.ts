/**
 * 大家業の要約（読むだけ）。Jarvis のサーバーが読む入口と、KURASHIFT にログインした人が読む入口の2つ。
 *
 * 認証:
 * - Jarvis → ここ: Authorization: Bearer <KURASHIFT_SUMMARY_TOKEN>。両アプリのサーバー側の環境変数だけに置き、
 *   画面（ブラウザ）には出さない。合えば、サーバー側だけの鍵（KURASHIFT_SUPABASE_SERVICE_ROLE_KEY）で読む。
 * - ログインした人: いつものログイン（Supabase のセッション）で読む。
 * どちらも無ければ 401。鍵が未設定なら 503（「0件」と見せない）。
 *
 * ?view=board で星取表まるごと（旧 Jarvis /hoshitori が読む）と、moving＝案件ごとの担当・次の一手・期限（113 が Slack の親に書く）。既定は要約（ホームのカード）。
 */
import { timingSafeEqual } from "node:crypto";
import { createClient as createSupabase, type SupabaseClient } from "@supabase/supabase-js";
import { NextResponse, type NextRequest } from "next/server";
import { MARK_CHAR, STEPS, buildBoard } from "@/lib/hoshitori";
import { loadHoshitori } from "@/lib/hoshitoriLoad";
import { summarize } from "@/lib/hoshitoriSummary";
import { movingCards, movingNext } from "@/lib/reDealMoving";
import { createClient as createSessionClient } from "@/lib/supabase/server";

export const runtime = "nodejs";
export const dynamic = "force-dynamic";

const noStore = { "Cache-Control": "no-store" };
const fail = (status: number, error: string) => NextResponse.json({ error }, { status, headers: noStore });

function bearerOk(header: string | null): boolean | null {
  const expected = process.env.KURASHIFT_SUMMARY_TOKEN || "";
  if (!header) return null;
  const got = header.replace(/^Bearer\s+/i, "");
  if (expected.length < 24) return false;
  const a = Buffer.from(got);
  const b = Buffer.from(expected);
  return a.length === b.length && timingSafeEqual(a, b);
}

async function clientFor(req: NextRequest): Promise<SupabaseClient | NextResponse> {
  const ok = bearerOk(req.headers.get("authorization"));
  if (ok === false) return fail(401, "鍵が合いません");
  if (ok) {
    const url = process.env.NEXT_PUBLIC_SUPABASE_URL;
    const key = process.env.KURASHIFT_SUPABASE_SERVICE_ROLE_KEY;
    if (!url || !key) return fail(503, "サーバー側の読み取りの鍵が未設定です");
    return createSupabase(url, key, { auth: { persistSession: false } });
  }
  const sb = await createSessionClient();
  const {
    data: { user },
  } = await sb.auth.getUser();
  if (!user) return fail(401, "ログインが必要です");
  return sb as unknown as SupabaseClient;
}

export async function GET(req: NextRequest) {
  const sb = await clientFor(req);
  if (sb instanceof NextResponse) return sb;
  try {
    const input = await loadHoshitori(sb);
    const board = buildBoard(input);
    if (req.nextUrl.searchParams.get("view") === "board") {
      return NextResponse.json({ steps: STEPS, markChar: MARK_CHAR, board, moving: movingNext(movingCards(input)) }, { headers: noStore });
    }
    return NextResponse.json(summarize(board), { headers: noStore });
  } catch (e) {
    return fail(500, e instanceof Error ? e.message : String(e));
  }
}
