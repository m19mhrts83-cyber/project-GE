/** 511 催促: 既存メール了承経路の専用ガード。設定はPythonと共有。 */
import policy from "@/data/inquiryReminderPolicy.json";
import { sendGmailViaEnv, preflightReminderDraft } from "@/lib/gmail/sendFromEnv";
import type { SupabaseClient } from "@supabase/supabase-js";

const KEY = "inquiry_reminder";
type Obj = Record<string, any>;

export function reminderActive(deal: Obj, now = Date.now()): boolean {
  const sj = deal.summary_json || {};
  const sent = Date.parse(deal.inquiry_sent_at || sj.inquiry_sent_at || "");
  return policy.maxReminders === 1
    && (deal.inquiry_status || sj.inquiry_status) === "awaiting_reply"
    && !policy.excludedStatuses.includes(deal.status)
    && !policy.excludedViewingSteps.includes(sj.viewing?.step)
    && Number.isFinite(sent) && now - sent >= policy.waitDays * 86400000;
}

export function reminderApprovalMatches(row: Obj, opts: Obj): boolean {
  const m = row.payload?.[KEY];
  return Boolean(m?.state === "ready" && m.draft_id && m.draft_sha256
    && row.status === "pending" && m.deal_id && m.thread_id
    && m.thread_id === row.gmail_thread_id && m.account === row.account
    && m.to === row.from_email && m.subject === row.subject
    && (opts.body ?? row.draft_text ?? "").trim() === m.body.trim()
    && (!opts.to || opts.to === m.to) && (!opts.account || opts.account === m.account)
    && !opts.attachments?.length);
}

export async function applyInquiryReminder(
  sb: SupabaseClient, row: Obj, opts: Obj,
): Promise<{ ok: boolean; message: string; status?: string }> {
  if (!reminderApprovalMatches(row, opts)) {
    return { ok: false, message: "催促下書きの状態・宛先・名義・本文が変わっています。再確認してください" };
  }
  const m = row.payload[KEY];
  const { data: deal, error } = await sb.from("kurashift_re_deals").select("*").eq("id", m.deal_id).single();
  if (error || !deal || !reminderActive(deal)) {
    return { ok: false, message: "返信済み・見送り・113対象などのため催促できません" };
  }
  const sj = deal.summary_json || {};
  const follow = sj[KEY];
  if (follow?.state !== "ready" || follow.triage_id !== row.id || follow.draft_id !== m.draft_id
    || follow.sent_at || (deal.inquiry_thread_id || sj.inquiry_thread_id) !== m.thread_id) {
    return { ok: false, message: "催促は予約済みの1通だけ送れます。処理中・送信済みのものは再送しません" };
  }
  try {
    await preflightReminderDraft(m.account, m.draft_id, m.draft_sha256, m.thread_id);
  } catch (err) {
    const reason = err instanceof Error ? err.message : String(err);
    return { ok: false, message: reason.includes("archive_bcc_missing")
      ? `控えが無いので作り直しが必要です。担当へ下書き修復を依頼してください（triage: ${row.id}）。再確認後に送れます。`
      : reason.includes("reminder_draft_changed")
        ? `修復途中または人による編集で下書きが変わっています。担当へ修復状況と内容の照合を依頼してください（triage: ${row.id}）。送信予約はしていません。`
        : "下書きを確認できません。送信予約をせず停止しました" };
  }
  const now = new Date().toISOString();
  const sending = { ...row.payload, [KEY]: { ...m, state: "sending", send_started_at: now } };
  // triageの一意IDは物件単位。二重タップ・並列実行を原子的に止める。
  const claim = await sb.from("triage_items").update({ payload: sending, updated_at: now })
    .eq("id", row.id).eq("status", "pending").filter("payload", "eq", JSON.stringify(row.payload)).select("id");
  if (claim.error || claim.data?.length !== 1) return { ok: false, message: "別の処理が進行中です。再送しません" };
  const claimedSummary = { ...sj, [KEY]: { ...follow, state: "sending", send_started_at: now } };
  let dealClaimQuery = sb.from("kurashift_re_deals").update({ summary_json: claimedSummary, updated_at: now })
    .eq("id", deal.id).eq("status", deal.status).filter("summary_json", "eq", JSON.stringify(deal.summary_json));
  if ("inquiry_status" in deal) dealClaimQuery = deal.inquiry_status == null
    ? dealClaimQuery.is("inquiry_status", null) : dealClaimQuery.eq("inquiry_status", deal.inquiry_status);
  const dealClaim = await dealClaimQuery.select("id");
  if (dealClaim.error || dealClaim.data?.length !== 1) return { ok: false, message: "物件の状態が変わりました。送信せず確認待ちにしました" };
  try {
    // メール窓口と同じアカウント照合・宛先ガードを通し、保存済みのGmail下書き1通を送る。
    const sent = await sendGmailViaEnv({ to: m.to, subject: m.subject, body: m.body,
      account: m.account, threadId: m.thread_id,
      reminderDraft: { id: m.draft_id, sha256: m.draft_sha256, messageIds: m.message_ids } });
    const sentAt = new Date().toISOString();
    const sentMeta = { ...sending, sent_at: sentAt, gmail_sent_id: sent.id,
      [KEY]: { ...sending[KEY], state: "sent", sent_at: sentAt, gmail_sent_id: sent.id } };
    // 送信の証拠を先に保存。後段失敗でもsendingからの自動再送はしない。
    const saved = await sb.from("triage_items").update({ status: "sent", payload: sentMeta, updated_at: sentAt }).eq("id", row.id);
    if (saved.error) throw new Error("triage_record_failed");
    const current = await sb.from("kurashift_re_deals").select("*").eq("id", deal.id).single();
    if (current.error || !current.data) throw new Error("deal_refresh_failed");
    const currentSj = current.data.summary_json || {};
    const updated = await sb.from("kurashift_re_deals").update({
      summary_json: { ...currentSj, [KEY]: { ...follow, state: "sent", sent_at: sentAt, gmail_sent_id: sent.id } }, updated_at: sentAt,
    }).eq("id", deal.id).filter("summary_json", "eq", JSON.stringify(current.data.summary_json)).select("id");
    if (updated.error || updated.data?.length !== 1) throw new Error("deal_record_failed");
    return { ok: true, status: "sent", message: "了承された催促1通を送信し、送信日時を記録しました" };
  } catch {
    // APIの結果不明・記録失敗を未送信に戻すと二重送信になる。必ず照合待ちで止める。
    return { ok: false, message: "送信結果または記録を確認できません。自動再送せず、Gmail送信済みと台帳の照合が必要です" };
  }
}
