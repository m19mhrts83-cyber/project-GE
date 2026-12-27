import { createServerClient } from "@supabase/ssr";
import { NextResponse, type NextRequest } from "next/server";

type CookieToSet = {
  name: string;
  value: string;
  options?: Record<string, unknown>;
};

export async function middleware(request: NextRequest) {
  let response = NextResponse.next({ request });
  const supabase = createServerClient(
    process.env.NEXT_PUBLIC_SUPABASE_URL!,
    process.env.NEXT_PUBLIC_SUPABASE_ANON_KEY!,
    {
      cookies: {
        getAll() {
          return request.cookies.getAll();
        },
        setAll(cookiesToSet: CookieToSet[]) {
          cookiesToSet.forEach(({ name, value }) =>
            request.cookies.set(name, value)
          );
          response = NextResponse.next({ request });
          cookiesToSet.forEach(({ name, value, options }) =>
            response.cookies.set(name, value, options)
          );
        },
      },
    }
  );
  const {
    data: { user },
  } = await supabase.auth.getUser();

  const path = request.nextUrl.pathname;
  // iOS Shortcuts からの Health ingest（共有シークレットで保護）
  if (path === "/api/quiet-edge/health/ingest") {
    return NextResponse.next({ request });
  }
  // Todoist App Webhook（HMAC で保護。ログイン不要）
  if (path === "/api/todoist/webhook") {
    return NextResponse.next({ request });
  }
  // LINE Messaging API Webhook（X-Line-Signature で保護。ログイン不要）
  if (path === "/api/line/webhook") {
    return NextResponse.next({ request });
  }
  // Todoist OAuth リダイレクト（承認完了ページ）
  if (path === "/api/todoist/oauth/callback") {
    return NextResponse.next({ request });
  }
  // アドバイザー週次パック（ADVISOR_WEEKLY_PACK_SECRET で保護。コーチング部長 Action）
  if (path === "/api/advisor-weekly-pack") {
    return NextResponse.next({ request });
  }
  // 物件進行ゲート Yes/No（PROPERTY_GATE_ACTION_TOKEN / Slack Signing で保護。ログイン不要）
  if (path === "/api/slack/consult-action" || path.startsWith("/api/g/")) {
    return NextResponse.next({ request });
  }
  // 物件問合せ Mac 未処理の Vercel 冗長（Bearer CRON_SECRET 等で保護）
  if (path === "/api/inquiry-send-failover") {
    return NextResponse.next({ request });
  }
  // FlowForge 読取プロキシ／MCP（FLOWFORGE_READ_PROXY_KEY。ChatGPT Plugin／カスタムMCP）
  if (
    path === "/api/flowforge/resolve" ||
    path === "/api/flowforge/mcp" ||
    path.startsWith("/api/flowforge/share/")
  ) {
    return NextResponse.next({ request });
  }
  // Obsidian review handoff (submit/poll keys are checked by each route).
  if (
    path === "/api/obsidian-review/mcp" ||
    path === "/api/obsidian-review/inbox" ||
    path === "/api/obsidian-review/submit" ||
    path === "/api/obsidian-review/monitor" ||
    path === "/api/obsidian-vault/mcp" ||
    path === "/api/obsidian-vault/inbox"
  ) {
    return NextResponse.next({ request });
  }
  // 質問台帳の MCP（ジュゲム・ミス・レモン。ASK_LEDGER_MCP_KEY_* の Bearer を route で確認）
  if (path === "/api/ask-ledger/mcp") {
    return NextResponse.next({ request });
  }
  // ジュゲムの読むだけの MCP（JUGEMU_READ_MCP_KEY_* の Bearer を route で確認）
  if (path === "/api/jugemu-read/jarvis/mcp" || path === "/api/jugemu-read/kamiooya/mcp") {
    return NextResponse.next({ request });
  }
  // 復旧窓口（ホーク・番頭さん。JOB_RECOVERY_KEYS の鍵を各 route で確認）
  if (path === "/api/job-recovery/status" || path === "/api/job-recovery/run") {
    return NextResponse.next({ request });
  }
  // 台帳の受付窓口（ボット。COMM_INTAKE_KEYS の鍵を route で確認）
  // Mac 見張り（Supabase pg_cron から 5 分ごと。MAC_WATCH_KEY で認証）
  if (path === "/api/mac-watch") {
    return NextResponse.next({ request });
  }

  if (path === "/api/comm-intake") {
    return NextResponse.next({ request });
  }
  const isAuth = path.startsWith("/login") || path.startsWith("/auth");
  if (!user && !isAuth) {
    const url = request.nextUrl.clone();
    const next = `${request.nextUrl.pathname}${request.nextUrl.search}`;
    url.pathname = "/login";
    url.search = "";
    if (next && next !== "/") {
      url.searchParams.set("next", next);
    }
    return NextResponse.redirect(url);
  }
  if (user && path === "/login") {
    const next = request.nextUrl.searchParams.get("next") || "/";
    const url = request.nextUrl.clone();
    // open redirect 防止: 同一オリジンの相対パスのみ
    if (next.startsWith("/") && !next.startsWith("//")) {
      return NextResponse.redirect(new URL(next, request.url));
    }
    url.pathname = "/";
    url.search = "";
    return NextResponse.redirect(url);
  }
  return response;
}

export const config = {
  matcher: [
    "/((?!_next/static|_next/image|favicon.ico|icon\\.(?:svg|png|ico)|apple-icon(?:\\.png)?).*)",
  ],
};
