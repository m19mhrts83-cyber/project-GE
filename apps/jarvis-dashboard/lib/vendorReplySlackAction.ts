/**
 * 地場業者返信 — Slack から送信／編集／返信なし
 * 署名は業者返信の窓口の鍵（VENDOR_REPLY_ACTION_TOKEN。lib/actionKeys.ts）
 */
import { isBlockedRecipient } from "@/lib/gmail/blockedRecipient";
import { checkLink, signLink, type LinkCheck } from "@/lib/actionKeys";
import { NextResponse } from "next/server";
import { sendGmailViaEnv } from "@/lib/gmail/sendFromEnv";
import { SENT_BUT_NOT_SAVED } from "@/lib/gmail/sendUncertain";
import { sendDirectOnce } from "@/lib/sendApprovalMail";
import { createServiceClient } from "@/lib/supabase/admin";
import { VENDOR_JUDGMENT } from "@/lib/vendorJudgment";

export type VendorReplySlackAction = "send" | "skip" | "edit";

const ID_RE = /^re-vendor-[0-9a-f]{8,32}$/i;

export function isVendorReplyTriageId(id: string): boolean {
  return ID_RE.test((id || "").trim());
}

export function htmlPage(title: string, body: string, ok: boolean) {
  const color = ok ? "#065f46" : "#991b1b";
  return new NextResponse(
    `<!doctype html><html lang="ja"><meta charset="utf-8"/>
<title>${esc(title)}</title>
<body style="font-family:system-ui;padding:2rem;max-width:40rem;color:${color}">
<h1 style="font-size:1.25rem">${esc(title)}</h1>
<pre style="white-space:pre-wrap;background:#f3f4f6;padding:1rem;border-radius:8px;color:#111">${esc(body)}</pre>
<p style="color:#6b7280;font-size:0.875rem">このタブは閉じて大丈夫です。</p>
</body></html>`,
    {
      status: ok ? 200 : 400,
      headers: {
        "Content-Type": "text/html; charset=utf-8",
        "Cache-Control": "private, no-store",
      },
    },
  );
}

function esc(s: string): string {
  return String(s || "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

/** s= に入れる期限つきの署名（業者返信の窓口の鍵）。鍵が無ければ空。 */
export function vrActionToken(id: string, action: VendorReplySlackAction): string {
  return signLink("vendor", `vr:${id}:${action}`);
}

export function vrLinkCheck(
  id: string,
  action: VendorReplySlackAction,
  token: string | null | undefined,
): LinkCheck {
  return checkLink("vendor", `vr:${id}:${action}`, token);
}

/** 署名と期限が通るか。鍵が空なら必ず拒否。 */
export function vrSigOk(
  id: string,
  action: VendorReplySlackAction,
  token: string | null | undefined,
): boolean {
  return vrLinkCheck(id, action, token) === "ok";
}

export function parseVrAction(
  raw: string | null | undefined,
): VendorReplySlackAction | null {
  const a = (raw || "").trim().toLowerCase();
  if (a === "send" || a === "s") return "send";
  if (a === "skip" || a === "no_reply" || a === "n" || a === "noreply") {
    return "skip";
  }
  if (a === "edit" || a === "e") return "edit";
  return null;
}

type TriageRow = {
  id: string;
  status: string | null;
  subject: string | null;
  draft_text: string | null;
  original_body: string | null;
  from_email: string | null;
  partner: string | null;
  account: string | null;
  gmail_thread_id: string | null;
  gmail_message_id: string | null;
  payload: Record<string, unknown> | null;
};

function asPayload(raw: unknown): Record<string, unknown> {
  if (raw && typeof raw === "object" && !Array.isArray(raw)) {
    return { ...(raw as Record<string, unknown>) };
  }
  return {};
}

export function isBlockedVendorReplyRecipient(address: string): boolean {
  return isBlockedRecipient(address);
}

export async function fetchVendorReplyTriage(
  id: string,
): Promise<TriageRow | null> {
  const sb = createServiceClient();
  if (!sb) return null;
  const { data, error } = await sb
    .from("triage_items")
    .select(
      "id,status,subject,draft_text,original_body,from_email,partner,account,gmail_thread_id,gmail_message_id,payload",
    )
    .eq("id", id)
    .maybeSingle();
  if (error || !data) return null;
  const payload = asPayload(data.payload);
  if (!payload.re_vendor_reply) return null;
  return {
    ...data,
    payload,
  } as TriageRow;
}

export function editFormHtml(row: TriageRow, sig: string): string {
  const draft = row.draft_text || "";
  const inbound = (row.original_body || "").slice(0, 4000);
  const partner = row.partner || "業者";
  const subject = row.subject || "(件名なし)";
  return `<!doctype html><html lang="ja"><meta charset="utf-8"/>
<title>業者返信を編集して送信</title>
<body style="font-family:system-ui;padding:1.5rem;max-width:42rem;color:#111">
<h1 style="font-size:1.2rem">編集して送信 — ${esc(String(partner))}</h1>
<p style="color:#4b5563;font-size:0.9rem">件名: ${esc(String(subject))}</p>
<details style="margin:1rem 0"><summary>受け取った本文（抜粋）</summary>
<pre style="white-space:pre-wrap;background:#f9fafb;padding:0.75rem;border-radius:8px;font-size:0.85rem">${esc(inbound)}</pre>
</details>
<form method="POST" action="">
<input type="hidden" name="s" value="${esc(sig)}"/>
<label style="display:block;font-weight:600;margin-bottom:0.35rem">返信草案</label>
<textarea name="body" rows="16" style="width:100%;font:inherit;padding:0.75rem;border:1px solid #d1d5db;border-radius:8px">${esc(draft)}</textarea>
<div style="margin-top:1rem;display:flex;gap:0.75rem;flex-wrap:wrap">
<button type="submit" name="intent" value="send" style="background:#065f46;color:#fff;border:0;padding:0.65rem 1.1rem;border-radius:8px;font-weight:600">この内容で送信</button>
<a href="?s=${encodeURIComponent(sig)}&amp;cancel=1" style="align-self:center;color:#6b7280">キャンセル</a>
</div>
</form>
<p style="margin-top:1.5rem;color:#6b7280;font-size:0.8rem">送信は estate（登録宛先）へ。対外送信の了承は本リンク操作＝了承とします。</p>
</body></html>`;
}

export function confirmActionHtml(
  row: TriageRow,
  action: Exclude<VendorReplySlackAction, "edit">,
  sig: string,
): string {
  const partner = String(row.partner || "業者");
  const subject = String(row.subject || "(件名なし)");
  const to = String(row.from_email || "(宛先なし)");
  const isSend = action === "send";
  const title = isSend ? "業者返信を送信" : "返信なしにする";
  const button = isSend ? "宛先と文面を確認して送信" : "返信なしを確定";
  const color = isSend ? "#065f46" : "#374151";
  const draft = isSend
    ? `<pre style="white-space:pre-wrap;background:#f9fafb;padding:0.75rem;border-radius:8px;font-size:0.85rem">${esc(row.draft_text || "")}</pre>`
    : "";
  return `<!doctype html><html lang="ja"><meta charset="utf-8"/>
<title>${esc(title)}</title>
<body style="font-family:system-ui;padding:1.5rem;max-width:42rem;color:#111">
<h1 style="font-size:1.2rem">${esc(title)} — ${esc(partner)}</h1>
<p><strong>宛先:</strong> ${esc(to)}<br/><strong>件名:</strong> ${esc(subject)}</p>
${draft}
<p style="color:#991b1b;font-weight:600">この画面を開いただけでは実行されません。下のボタン操作を最終了承として記録します。</p>
<form method="POST" action="">
<input type="hidden" name="s" value="${esc(sig)}"/>
<input type="hidden" name="intent" value="confirm"/>
<button type="submit" style="background:${color};color:#fff;border:0;padding:0.65rem 1.1rem;border-radius:8px;font-weight:600">${esc(button)}</button>
</form>
</body></html>`;
}

export type VrApplyResult = {
  ok: boolean;
  message: string;
  status?: string;
};

export async function applyVendorReplySlack(
  id: string,
  action: VendorReplySlackAction,
  opts?: { body?: string; source?: string; actorId?: string },
): Promise<VrApplyResult> {
  const row = await fetchVendorReplyTriage(id);
  if (!row) {
    return { ok: false, message: "対象の業者返信が見つかりません" };
  }
  const st = String(row.status || "pending");
  if (st === "sent") {
    return { ok: false, message: "すでに送信済みです" };
  }
  if (action === "skip" && (st === "skipped" || st === "done")) {
    return { ok: true, message: "すでに返信なし／スキップ済みです", status: st };
  }

  const sb = createServiceClient();
  if (!sb) {
    return { ok: false, message: "Service Role 未設定" };
  }
  const payload = asPayload(row.payload);
  const source = opts?.source || "slack_vr";

  // 2026-10-29 incident: Slack/link scanners fetched signed GET URLs and
  // triggered sends. A short-link fetch is never proof of human approval.
  if (source === "slack_short_link") {
    return { ok: false, message: "リンクの取得だけでは実行できません。確認画面またはSlackボタンから操作してください" };
  }

  if (action === "skip") {
    const meta = VENDOR_JUDGMENT.no_reply;
    payload.vendor_judgment = {
      code: meta.code,
      label: meta.label,
      at: new Date().toISOString(),
      vendor_id: String(payload.vendor_id || ""),
      source,
    };
    payload.slack_vr_action = { action: "skip", at: new Date().toISOString(), source };
    const { error } = await sb
      .from("triage_items")
      .update({
        status: "skipped",
        payload,
        updated_at: new Date().toISOString(),
      })
      .eq("id", id);
    if (error) return { ok: false, message: error.message };
    return {
      ok: true,
      message: `${meta.toast}（${row.partner || id}）`,
      status: "skipped",
    };
  }

  // send
  const body = (opts?.body ?? row.draft_text ?? "").trim();
  if (!body) {
    return { ok: false, message: "返信本文が空です。編集してから送ってください" };
  }
  const to = String(row.from_email || "").trim();
  if (!to) {
    return { ok: false, message: "宛先（from_email）がありません" };
  }
  if (isBlockedVendorReplyRecipient(to)) {
    return { ok: false, message: `送信禁止宛先です（noreply／自動通知）: ${to}` };
  }
  let subject = String(row.subject || "").trim() || "（件名なし）";
  if (!/^re:/i.test(subject)) subject = `Re: ${subject}`;

  try {
    const account = row.account || "estate";
    const r = await sendDirectOnce(sb, row, {
      to,
      account,
      via: source,
      send: (mark) => sendGmailViaEnv({ to, subject, body, threadId: row.gmail_thread_id || null, account, mark }),
    });
    if (!r.ok) return { ok: false, message: r.message };
    const sent = r.sent;
    payload.send_evidence = r.evidence;
    payload.sent_at = new Date().toISOString();
    payload.gmail_sent_id = sent.id;
    payload.gmail_sent_thread_id = sent.threadId || row.gmail_thread_id;
    payload.gmail_sent_from = sent.from;
    payload.gmail_sent_account = sent.account;
    payload.vendor_reply_sent_at = new Date().toISOString();
    payload.sent_to = to;
    payload.slack_vr_action = {
      action: "send",
      at: new Date().toISOString(),
      source,
      actor_id: opts?.actorId || null,
    };
    delete payload.last_send_error;
    const { error } = await sb
      .from("triage_items")
      .update({
        status: "sent",
        draft_text: body,
        payload,
        updated_at: new Date().toISOString(),
      })
      .eq("id", id);
    if (error) return { ok: false, message: `${SENT_BUT_NOT_SAVED}（${error.message}）` };
    return {
      ok: true,
      message: `送信しました → ${to}（${row.partner || id}）。YAML 反映は Mac vendor_catchup`,
      status: "sent",
    };
  } catch (e) {
    const errMsg = e instanceof Error ? e.message : String(e);
    payload.last_send_error = errMsg;
    payload.last_send_error_at = new Date().toISOString();
    await sb
      .from("triage_items")
      .update({
        payload,
        updated_at: new Date().toISOString(),
      })
      .eq("id", id);
    return { ok: false, message: errMsg };
  }
}

export function dashboardBase(): string {
  return (
    (process.env.NEXT_PUBLIC_SITE_URL || "").trim().replace(/\/$/, "") ||
    (process.env.JARVIS_DASHBOARD_URL || "").trim().replace(/\/$/, "") ||
    "https://jarvis-dashboard-amber.vercel.app"
  );
}

export function vrActionUrl(
  id: string,
  action: VendorReplySlackAction,
): string {
  const sig = vrActionToken(id, action);
  const base = dashboardBase();
  return `${base}/api/g/vr/${action}/${encodeURIComponent(id)}?s=${sig}`;
}
