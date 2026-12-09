import { NextResponse, type NextRequest } from "next/server";
import {
  applyGate,
  fetchDealEvents,
  fetchDealForJudgment,
  gateLinkCheck,
  gateLinkToken,
  htmlPage,
  judgmentDetailHtml,
  type DealEvent,
  type DealRow,
} from "@/lib/propertyGateAction";
import { handleGateShortLink, type GateShortLinkOutcome } from "@/lib/gateShortLink";
import { LINK_ERROR_TEXT } from "@/lib/actionKeys";

export const runtime = "nodejs";
export const dynamic = "force-dynamic";

/**
 * 短縮ゲート URL（アイテム391: GET では確定しない）
 *   Yes: GET  /api/g/y/{deal_id}?s={署名} → 判断材料と「Yes で確定」「No で確定」（確定はしない）
 *        POST /api/g/y/{deal_id}（form: s={署名}）→ ここで初めて確定
 *   No:  GET/POST /api/g/n/{deal_id} … 同上
 *   詳細: GET /api/g/d/{deal_id}?s={署名} → 判断材料表（確定ボタンは POST）
 * s は `<hmac10>.<期限>`（lib/actionKeys.ts）。署名の無いリンクは開かない。POST でも署名・期限を確かめる。
 * HEAD は常に本文なしで返し、何もしない。
 */

const HEADERS = {
  "Content-Type": "text/html; charset=utf-8",
  "Cache-Control": "private, no-store",
  "X-Robots-Tag": "noindex, nofollow",
  "Referrer-Policy": "no-referrer",
};

function linkError(check: "expired" | "bad") {
  return htmlPage(
    check === "expired" ? "期限切れ" : "認証エラー",
    `${LINK_ERROR_TEXT[check]}\nログイン後の Jarvis ダッシュボードからは、いつでも見られます。`,
    false,
  );
}

const deps = {
  check: gateLinkCheck,
  sign: (dealId: string, kind: "yes" | "no" | "detail") => gateLinkToken(dealId, kind),
  fetchDeal: fetchDealForJudgment,
  fetchEvents: (dealId: string) => fetchDealEvents(dealId),
  applyGate,
};

function render(out: GateShortLinkOutcome<DealRow, DealEvent>): NextResponse {
  switch (out.type) {
    case "error": {
      const res = htmlPage(out.title, out.body, false);
      return new NextResponse(res.body, { status: out.status, headers: HEADERS });
    }
    case "link_error":
      return linkError(out.check);
    case "detail":
      return new NextResponse(
        judgmentDetailHtml(out.deal, out.events, { tokens: out.tokens, pending: out.pending }),
        { status: 200, headers: HEADERS },
      );
    case "applied": {
      const { action, result } = out;
      return htmlPage(
        result.ok ? (action === "yes" ? "Yes 受付" : "No 受付") : "失敗",
        result.message + (result.job_id ? `\njob_id=${result.job_id}` : ""),
        result.ok,
      );
    }
  }
}

export async function GET(
  request: NextRequest,
  ctx: { params: Promise<{ kind: string; id: string }> },
) {
  const { kind, id } = await ctx.params;
  const out = await handleGateShortLink(
    {
      method: "GET",
      kind,
      id,
      sig: request.nextUrl.searchParams.get("s"),
      userAgent: request.headers.get("user-agent"),
    },
    deps,
  );
  return render(out);
}

export async function POST(
  request: NextRequest,
  ctx: { params: Promise<{ kind: string; id: string }> },
) {
  const { kind, id } = await ctx.params;
  let sig: string | null = null;
  try {
    const form = await request.formData();
    sig = String(form.get("s") || "").trim() || null;
  } catch {
    sig = null;
  }
  if (!sig) sig = request.nextUrl.searchParams.get("s");
  const out = await handleGateShortLink(
    { method: "POST", kind, id, sig, userAgent: request.headers.get("user-agent") },
    deps,
  );
  return render(out);
}

export async function HEAD() {
  return new NextResponse(null, { status: 200 });
}
