import { NextResponse, type NextRequest } from "next/server";
import {
  applyGate,
  fetchDealEvents,
  fetchDealForJudgment,
  htmlPage,
  gateLinkCheck,
  judgmentDetailHtml,
  parseAction,
  type GateAction,
} from "@/lib/propertyGateAction";
import { LINK_ERROR_TEXT } from "@/lib/actionKeys";

export const runtime = "nodejs";

/**
 * 短縮ゲート URL
 *   Yes: /api/g/y/{deal_id}?s={署名}
 *   No:  /api/g/n/{deal_id}?s={署名}
 *   詳細: /api/g/d/{deal_id}?s={署名} → 判断材料表（Yes/No 付き）
 * s は `<hmac10>.<期限>`（lib/actionKeys.ts）。署名の無いリンクは開かない。
 */

function linkError(check: "expired" | "bad") {
  return htmlPage(
    check === "expired" ? "期限切れ" : "認証エラー",
    `${LINK_ERROR_TEXT[check]}\nログイン後の Jarvis ダッシュボードからは、いつでも見られます。`,
    false,
  );
}

function kindToAction(kind: string): GateAction | null {
  const k = kind.trim().toLowerCase();
  if (k === "y" || k === "yes") return "yes";
  if (k === "n" || k === "no") return "no";
  return null;
}

export async function GET(
  request: NextRequest,
  ctx: { params: Promise<{ kind: string; id: string }> },
) {
  const { kind, id } = await ctx.params;
  const dealId = (id || "").trim();
  const k = (kind || "").trim().toLowerCase();

  if (!dealId || !/^[0-9a-f-]{36}$/i.test(dealId)) {
    return htmlPage("エラー", "deal_id が不正です", false);
  }

  const sig = request.nextUrl.searchParams.get("s");

  if (k === "d") {
    const check = gateLinkCheck(dealId, "detail", sig);
    if (check !== "ok") return linkError(check);
    const deal = await fetchDealForJudgment(dealId);
    if (!deal) {
      return htmlPage("エラー", "案件が見つかりません", false);
    }
    const events = await fetchDealEvents(dealId);
    return new NextResponse(judgmentDetailHtml(deal, events), {
      status: 200,
      headers: {
        "Content-Type": "text/html; charset=utf-8",
        "Cache-Control": "private, no-store",
      },
    });
  }

  const action = kindToAction(k) || parseAction(k);
  if (!action) {
    return htmlPage("エラー", "kind は y / n / d です", false);
  }

  const check = gateLinkCheck(dealId, action, sig);
  if (check !== "ok") return linkError(check);

  const result = await applyGate(dealId, action, "slack_short_link");
  return htmlPage(
    result.ok ? (action === "yes" ? "Yes 受付" : "No 受付") : "失敗",
    result.message + (result.job_id ? `\njob_id=${result.job_id}` : ""),
    result.ok,
  );
}

export async function HEAD() {
  return new NextResponse(null, { status: 200 });
}
