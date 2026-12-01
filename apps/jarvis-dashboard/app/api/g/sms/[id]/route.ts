import { NextResponse, type NextRequest } from "next/server";
import { checkLink, LINK_ERROR_TEXT } from "@/lib/actionKeys";
import { loadPartyPhones } from "@/lib/commHistoryServer";
import {
  fetchMailActionTriage,
  htmlPage,
  isMailActionTriageId,
} from "@/lib/mailActionSlackAction";
import { smsPageHtml } from "@/lib/maChatDraftCopy";

export const runtime = "nodejs";

/**
 * iMessage の返信案を、iPhone のメッセージ app に本文入りで開く（ログイン不要・HMAC `ma:{id}:sms`）。
 *   GET /api/g/sms/{triage_id}?s=
 * Slack のボタンは http(s) しか開けないので、このページから `sms:番号&body=案` へ進む。
 * 送信はしない（メッセージ app で本人が送信を押す）。番号は名簿 comm_parties.chat_ids.phones。
 */
export async function GET(req: NextRequest, ctx: { params: Promise<{ id: string }> }) {
  const { id } = await ctx.params;
  const s = req.nextUrl.searchParams.get("s");
  if (!isMailActionTriageId(id)) return htmlPage("iMessageで返信", "id が不正です", false);
  const check = checkLink("mail", `ma:${id}:sms`, s);
  if (check !== "ok") {
    return htmlPage("iMessageで返信", LINK_ERROR_TEXT[check], false);
  }
  const row = await fetchMailActionTriage(id);
  if (!row) return htmlPage("iMessageで返信", "対象の要対応が見つかりません", false);
  const draft = String(row.draft_text || "").trim();
  const phones = await loadPartyPhones(row.folder).catch(() => []);
  const note = !draft
    ? "返信案がまだありません。Slack で「✍️ 返信案を作る」を押してください。"
    : !phones.length
      ? "名簿（連絡先一覧の phones）に番号が無いので、メッセージ app を直接開けません。本文をコピーして送ってください。"
      : undefined;
  return new NextResponse(
    smsPageHtml({ who: String(row.partner || row.from_email || "相手"), draft, phones: draft ? phones : [], note }),
    {
      status: 200,
      headers: {
        "Content-Type": "text/html; charset=utf-8",
        "Cache-Control": "private, no-store",
        "X-Robots-Tag": "noindex",
      },
    },
  );
}
