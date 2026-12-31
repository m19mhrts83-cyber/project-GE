/**
 * 判断デスクと送信の承認をつなぐ（アイテム835）。
 *  - デスクの下書き → 承認の新しい版（「この版で承認へ」）
 *  - デスクからその場で送る前に、生きている承認の版を片付ける（二重に送らない）
 *  - 送信済みを読み戻した証拠の形をそろえる
 * 案件の鍵・返信の欄の作り方は Python 側（scripts/send_approval_mail.py の reply_parts）と同じにすること。
 */
import { randomBytes } from "crypto";
import type { SupabaseClient } from "@supabase/supabase-js";
import { archiveBcc } from "@/lib/gmail/archiveBcc";
import { assertSendableRecipients } from "@/lib/gmail/blockedRecipient";
import { gmailClientFromEnv, hasOwnGmailToken } from "@/lib/gmail/clientFromEnv";
import { DEFAULT_SENDER, normalizeSender, type SenderStatus } from "@/lib/gmail/senderAccounts";
import { mailboxAccount } from "@/lib/mailbox";
import { approvalUrl, type MailFields, type SendEvidence } from "@/lib/sendApproval";

const LIVE = ["waiting", "pressed", "sending", "unknown"];
const HOURS = 72;
const STATE_JA: Record<string, string> = {
  waiting: "承認待ち",
  pressed: "押された後（これから送る）",
  sending: "送っている途中",
  unknown: "送れたか確かめられていない",
  sent: "もう送った後",
};

type Row = {
  id: string;
  status?: string | null;
  channel?: string | null;
  account?: string | null;
  gmail_message_id?: string | null;
  payload?: Record<string, unknown> | null;
};
type Last = { id: string; version: number; state: string; item: string | null; thread_url: string | null; mail: MailFields | null };

export function addressList(raw: string): string[] {
  const out: string[] = [];
  for (const part of raw.replace(/"(?:\\.|[^"\\])*"/g, "").split(/[,;]/)) {
    const m = part.match(/<([^<>]+)>/);
    const a = (m ? m[1] : part).trim().toLowerCase();
    if (a && !out.includes(a)) out.push(a);
  }
  return out;
}

/** 元のメールの見出し → 案件の鍵と返信の欄 */
export function replyParts(h: (name: string) => string) {
  const mid = h("message-id").trim();
  if (!/^<[^<>\s]+>$/.test(mid)) return null;
  const refs = ((h("references") || h("in-reply-to")).match(/<[^<>\s]+>/g) || []).filter((r) => r !== mid);
  const s = h("subject").split(/\s+/).filter(Boolean).join(" ");
  return {
    caseKey: `mid:${mid}`,
    to: addressList(h("reply-to") || h("from")).slice(0, 1),
    subject: /^(re|ｒｅ)\s*[:：]/i.test(s) ? s : s ? `Re: ${s}` : "Re:",
    inReplyTo: mid,
    references: [...refs, mid],
  };
}

export type DeskApproval = { ok: true; id: string; version: number; url: string; message: string } | { ok: false; message: string };

/** デスクの文で、同じ案件の新しい版を作る。送らない。 */
export async function createApprovalFromDesk(
  sb: SupabaseClient,
  row: Row,
  opts: { body: string; to?: string; account?: string },
  deps: { base: string; senders: () => Promise<SenderStatus[]>; client?: typeof gmailClientFromEnv; own?: typeof hasOwnGmailToken },
): Promise<DeskApproval> {
  const no = (message: string): DeskApproval => ({ ok: false, message });
  const client = deps.client ?? gmailClientFromEnv;
  const own = deps.own ?? hasOwnGmailToken;
  const payload = row.payload || {};
  if (!opts.body.trim()) return no("本文が空です");
  if (row.status === "sent") return no("すでに送信済みです");
  if (/chatwork/i.test(`${row.channel || ""}${String(payload.channel_raw || "")}`) || payload.inquiry_reminder) {
    return no("この行は承認画面からは送れません");
  }
  if (!row.gmail_message_id) return no("元のメールを Gmail で1通に決められないため、承認画面へは送れません");

  const box = mailboxAccount(row).toLowerCase();
  const original = own(box) ? client(box) : null;
  if (!original?.ok) return no(`元のメールの受信箱（${box}）を読めません`);

  const statuses = await deps.senders();
  const emailOf = (k: string) => {
    const s = statuses.find((x) => x.key === k);
    return s?.ok ? String(s.email || "").toLowerCase() : "";
  };

  let parts: ReturnType<typeof replyParts>;
  let thread: string | null = null;
  let last: Last | null = null;
  let account = normalizeSender(opts.account) || DEFAULT_SENDER;
  try {
    const m = await original.gmail.users.messages.get({
      userId: "me",
      id: row.gmail_message_id,
      format: "metadata",
      metadataHeaders: ["Message-ID", "References", "In-Reply-To", "Subject", "From", "Reply-To"],
    });
    parts = replyParts((n) => (m.data.payload?.headers || []).find((x) => x.name?.toLowerCase() === n)?.value || "");
    if (!parts) return no("元のメールに Message-ID がありません");
    const { data, error } = await sb
      .from("send_approvals")
      .select("id,version,state,item,thread_url,mail")
      .eq("case_key", parts.caseKey)
      .order("version", { ascending: false })
      .limit(1)
      .maybeSingle();
    if (error) return no("前の版を確かめられませんでした。もう一度押してください");
    last = data as Last | null;
    if (payload.send_approval_trial === true || last?.mail?.trial) account = "estate";
    // スレッド ID は差出人の受信箱の物だけ使える
    if (account === box) thread = m.data.threadId || null;
    else if (own(account)) {
      const c = client(account);
      if (c.ok) {
        const q = `rfc822msgid:${parts.inReplyTo.replace(/[<>]/g, "")}`;
        const found = (await c.gmail.users.messages.list({ userId: "me", q, maxResults: 2 })).data.messages || [];
        if (found.length === 1) thread = found[0].threadId || null;
      }
    }
  } catch {
    return no("元のメールを読めませんでした。少し待ってもう一度押してください");
  }

  const from = emailOf(account);
  if (!from) return no(`${account} から送れるか確かめられませんでした`);
  const old = last?.mail || null;
  const trial = payload.send_approval_trial === true || Boolean(old?.trial);
  const to = trial ? [emailOf("m19m")].filter(Boolean) : addressList(opts.to || "").length ? addressList(opts.to || "") : parts.to;
  if (!to.length || (!trial && to.length === 1 && to[0] === from)) return no("宛先が決まりません。宛先欄に入力してください");
  const cc = trial ? [] : old?.cc || [];
  const bcc = trial ? [] : addressList(archiveBcc(account, to.join(", "), cc.join(", "), (old?.bcc || []).join(", ")));
  try {
    assertSendableRecipients([...to, ...cc, ...bcc].join(", "));
  } catch (e) {
    return no(e instanceof Error ? e.message : "この宛先には送れません");
  }

  const mail: MailFields = {
    from_account: account,
    from,
    to,
    cc,
    bcc,
    subject: old?.subject || parts.subject,
    in_reply_to: parts.inReplyTo,
    references: parts.references,
    thread_id: thread,
    triage_id: row.id,
    trial,
    attachments: old?.attachments || [],
  };
  const id = `sa-${randomBytes(8).toString("hex")}`;
  const expires = new Date(Math.floor(Date.now() / 1000) * 1000 + HOURS * 3600_000).toISOString();
  const url = approvalUrl(deps.base, id, expires);
  if (!url) return no("承認画面の署名の鍵がありません。版は作っていません");
  const { data: made, error } = await sb
    .from("send_approvals")
    .insert({
      id,
      item: last?.item || null,
      requested_by: "判断デスク（本人）",
      channel: "mail",
      title: mail.subject.slice(0, 200),
      destination: to.join(", ").slice(0, 500),
      body: opts.body,
      expires_at: expires,
      thread_url: last?.thread_url || null,
      case_key: parts.caseKey,
      mail,
    })
    .select("version")
    .single();
  if (error || !made) {
    const st = String(error?.message || "").match(/case is (\w+)/)?.[1];
    return no(st ? `この案件は「${STATE_JA[st] || st}」なので、新しい版を作れません` : "版を作れませんでした。もう一度押してください");
  }
  const synced = await sb.from("triage_items").update({ draft_text: opts.body, updated_at: new Date().toISOString() }).eq("id", row.id).neq("status", "sent");
  const kept = [cc.length ? `Cc ${cc.length}件` : "", mail.attachments.length ? `添付 ${mail.attachments.length}件` : ""].filter(Boolean).join("・");
  return {
    ok: true,
    id,
    version: Number(made.version),
    url,
    message:
      `v${made.version} を作りました（まだ送っていません）` +
      (last?.state === "waiting" ? `。前の版 v${last.version} は押せなくなりました` : "") +
      (kept ? `。前の版の${kept}を引き継ぎました` : "") +
      (synced.error ? "。デスクの下書きの保存は確かめられていません" : ""),
  };
}

/** このデスクの行の、生きている版（返信欄に出す）。無ければ null */
export async function liveApproval(sb: SupabaseClient, triageId: string, base: string) {
  const { data } = await sb
    .from("send_approvals")
    .select("id,version,state,expires_at")
    .eq("mail->>triage_id", triageId)
    .in("state", LIVE)
    .limit(1)
    .maybeSingle();
  if (!data) return null;
  return {
    version: Number(data.version),
    state: String(data.state),
    label: STATE_JA[String(data.state)] || "",
    url: approvalUrl(base, String(data.id), String(data.expires_at)),
  };
}

/**
 * デスクからその場で送る前に呼ぶ。待ちの版は取り消す。押された後・送っている間・不明なら送らせない。
 * 読めない時も送らせない。返すのは止める理由（送ってよければ空）。
 */
export async function releaseForDirectSend(sb: SupabaseClient, triageId: string): Promise<string> {
  const { data, error } = await sb.from("send_approvals").select("id,version,state").eq("mail->>triage_id", triageId).in("state", LIVE);
  if (error) return "承認待ちの版があるか確かめられないため、送っていません。もう一度押してください";
  for (const a of (data || []) as { id: string; version: number; state: string }[]) {
    const blocked = `送信の承認の v${a.version} が「${STATE_JA[a.state] || a.state}」のため、ここからは送っていません`;
    if (a.state !== "waiting") return blocked;
    const { data: done, error: e } = await sb
      .from("send_approvals")
      .update({ state: "cancelled", result_note: "デスクからその場で送るため取り消しました", finished_at: new Date().toISOString(), images: [] })
      .eq("id", a.id)
      .eq("state", "waiting")
      .select("id");
    if (e || !done?.length) return "承認の版の状態が変わったため、送っていません。画面を開き直してください";
  }
  return "";
}

/** 送信済みを読み戻す。読めなくても投げない（送った事実は変わらないので、verified=false で id を残す） */
export async function readSentEvidence(
  sent: { id: string; threadId?: string; from: string; account: string },
  to: string,
  via: string,
  client: typeof gmailClientFromEnv = gmailClientFromEnv,
): Promise<SendEvidence> {
  const base: SendEvidence = {
    gmail_message_id: sent.id,
    gmail_thread_id: sent.threadId,
    account: sent.account,
    from: sent.from,
    to: addressList(to),
    verified: false,
    via,
  };
  try {
    const c = client(sent.account);
    if (!c.ok || !sent.id) return base;
    const m = await c.gmail.users.messages.get({ userId: "me", id: sent.id, format: "metadata", metadataHeaders: ["To", "Message-ID"] });
    const h = (n: string) => (m.data.payload?.headers || []).find((x) => x.name?.toLowerCase() === n)?.value || "";
    const got = addressList(h("to"));
    return {
      ...base,
      gmail_thread_id: m.data.threadId || base.gmail_thread_id,
      message_id: h("message-id"),
      sent_at: Number(m.data.internalDate || 0),
      verified: Boolean(m.data.labelIds?.includes("SENT")) && (base.to || []).every((a) => got.includes(a)),
    };
  } catch {
    return base;
  }
}

/** 承認の道で送り終わった版（台帳が sent・証拠あり・この行の物）だけを返す。呼び出し側の言い分は信じない */
export async function sentApproval(sb: SupabaseClient, approvalId: string, triageId: string) {
  const { data } = await sb.from("send_approvals").select("id,state,body,mail,evidence").eq("id", approvalId).maybeSingle();
  const mail = data?.mail as MailFields | null | undefined;
  const evidence = data?.evidence as SendEvidence | null | undefined;
  if (!data || data.state !== "sent" || !mail || mail.triage_id !== triageId || !evidence?.gmail_message_id) return null;
  return { id: String(data.id), body: String(data.body), mail, evidence };
}
