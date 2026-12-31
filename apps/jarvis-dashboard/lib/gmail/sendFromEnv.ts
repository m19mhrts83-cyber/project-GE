/**
 * Vercel / Server Action 用 Gmail 送信（サーバー専用 env のみ）。
 * triage_items.account（admin / estate / m19m）に合わせてトークンを選ぶ。
 * anon / publishable キーでは送らない。
 */
import { createHash } from "crypto";
import {
  gmailClientConfigured,
  gmailClientFromEnv,
  hasOwnGmailToken,
  tokenEnvForAccount,
} from "@/lib/gmail/clientFromEnv";
import { assertSendableRecipients } from "@/lib/gmail/blockedRecipient";
import { buildMimeMessage, type MailAttachment } from "@/lib/materialFileSearch";
import { SENDER_KEYS, duplicateOf } from "@/lib/gmail/senderAccounts";

import { archiveBcc, assertDraftArchiveBcc } from "@/lib/gmail/archiveBcc";
import { SendUncertainError, refusedByGmail } from "@/lib/gmail/sendUncertain";

class SenderMismatchError extends Error {}

/**
 * 送信・下書きの直前の照合: 選んだ名義のトークンが、別の名義と同じアカウントなら止める
 * （例: m19m の env に estate のトークン）。他の名義を確かめられない時は照合できないので止めない。
 */
async function assertOwnAccount(account: string, from: string, verb: string): Promise<void> {
  const others = await Promise.all(
    SENDER_KEYS.filter((k) => k !== account && hasOwnGmailToken(k)).map(async (k) => {
      const c = gmailClientFromEnv(k);
      if (!c.ok) return { key: k };
      try {
        const p = await c.gmail.users.getProfile({ userId: "me" });
        return { key: k, email: p.data.emailAddress || "" };
      } catch {
        return { key: k };
      }
    }),
  );
  const dup = duplicateOf(account, from, others);
  if (dup) throw new SenderMismatchError(`${account} のトークンが ${dup} と同じアカウントです。${account} からは${verb}`);
}

/** いずれかの送信用トークンがあれば true（UI の送信ボタン表示用） */
export function gmailSendConfigured(account?: string | null): boolean {
  if (account) return gmailClientConfigured(account);
  return (
    gmailClientConfigured("estate") ||
    gmailClientConfigured("m19m") ||
    gmailClientConfigured("admin")
  );
}

/** 非 ASCII 件名を RFC 2047 encoded-word にする（Gmail raw 用） */
export function encodeMimeHeader(value: string): string {
  const v = String(value || "");
  if (!/[^\x00-\x7F]/.test(v)) return v;
  const b64 = Buffer.from(v, "utf8").toString("base64");
  return `=?UTF-8?B?${b64}?=`;
}

function friendlySendError(err: unknown, account: string, kind: "send" | "draft" = "send"): string {
  if (err instanceof SenderMismatchError) return err.message;
  const msg = err instanceof Error ? err.message : String(err);
  const lower = msg.toLowerCase();
  if (lower.includes("invalid_grant") || lower.includes("invalid_rapt")) {
    const envName = tokenEnvForAccount(account);
    return (
      `Gmail トークンが失効しています（${envName} / account=${account}）。` +
      "Mac で token を再同意し、Vercel の同名シークレットを更新してください。"
    );
  }
  if (lower.includes("insufficient") || lower.includes("insufficientpermissions")) {
    return kind === "draft"
      ? `Gmail の下書き作成スコープ不足です（account=${account}）。gmail.compose か gmail.modify 付きで再同意してください。`
      : `Gmail 送信スコープ不足です（account=${account}）。gmail.send 付きで再同意してください。`;
  }
  if (lower.includes("invalid thread") || lower.includes("threadid")) {
    return (
      `スレッド ID が送信アカウントと一致しません（account=${account}）。` +
      "同一アカウントのトークンで再送するか、Jarvis に連絡してください。"
    );
  }
  return msg;
}

export async function sendGmailViaEnv(opts: {
  to: string;
  cc?: string;
  bcc?: string;
  subject: string;
  body: string;
  threadId?: string | null;
  /** 511: 了承した保存済み下書き。内容変更・スレッド変化で送信を止める。 */
  reminderDraft?: { id: string; sha256: string; messageIds: string[] };
  /** 添付ファイル（資料依頼への返信など） */
  attachments?: MailAttachment[];
  /** 送る権利の id（X-Send-Approval の見出しに入れる） */
  mark?: string;
  /** triage_items.account。未指定時は estate → m19m → admin の順 */
  account?: string | null;
}): Promise<{ id: string; threadId?: string; from: string; account: string }> {
  // 最終関門: noreply 等には Gmail API を呼ぶ前に必ず弾く（全送信経路共通）
  assertSendableRecipients([opts.to, opts.cc, opts.bcc].filter(Boolean).join(", "));
  const preferred = (opts.account || "").trim().toLowerCase();
  const candidates = preferred
    ? [preferred]
    : ["estate", "m19m", "admin"];

  let lastErr: unknown = null;
  for (const account of candidates) {
    // 名義を指定した送信では、別名義のトークンでの代用（m19m→estate 等）を許さない
    if (preferred && !hasOwnGmailToken(account)) {
      lastErr = new Error(`${tokenEnvForAccount(account)} が未設定のため ${account} からは送れません（別名義では送りません）`);
      break;
    }
    const client = gmailClientFromEnv(account);
    if (!client.ok) {
      lastErr = new Error(client.error);
      continue;
    }
    const gmail = client.gmail;
    try {
      const profile = await gmail.users.getProfile({ userId: "me" });
      const from = profile.data.emailAddress || "";
      // 名義指定の送信では、別名義と同じアカウントのトークンなら送らない（画面の確認と同じ照合をここでも）
      if (preferred) await assertOwnAccount(account, from, "送りません");

      if (opts.reminderDraft) {
        if (!preferred || !opts.threadId) throw new Error("reminder_identity_missing");
        const expected = opts.reminderDraft;
        const thread = await gmail.users.threads.get({ userId: "me", id: opts.threadId, format: "minimal" });
        const ids = (thread.data.messages || []).filter((m) => !m.labelIds?.includes("DRAFT")).map((m) => m.id || "").sort();
        if (JSON.stringify(ids) !== JSON.stringify([...expected.messageIds].sort())) throw new Error("reminder_thread_changed");
        const draft = await gmail.users.drafts.get({ userId: "me", id: expected.id, format: "raw" });
        const bytes = Buffer.from(draft.data.message?.raw || "", "base64url");
        if (draft.data.message?.threadId !== opts.threadId
          || createHash("sha256").update(bytes).digest("hex") !== expected.sha256) throw new Error("reminder_draft_changed");
        assertDraftArchiveBcc(account, bytes.toString("utf8"));
        const sent = await gmail.users.drafts.send({ userId: "me", requestBody: { id: expected.id } });
        if (!sent.data.id) throw new Error("reminder_send_unconfirmed");
        return { id: sent.data.id, threadId: sent.data.threadId || undefined, from, account };
      }

      const mime = buildMimeMessage({
        to: opts.to,
        cc: opts.cc,
        bcc: archiveBcc(account, opts.to, opts.cc, opts.bcc),
        subject: opts.subject,
        body: opts.body,
        attachments: opts.attachments,
        mark: opts.mark,
      });
      const raw = Buffer.from(mime, "utf8")
        .toString("base64")
        .replace(/\+/g, "-")
        .replace(/\//g, "_")
        .replace(/=+$/, "");

      const body: { raw: string; threadId?: string } = { raw };
      // threadId は同一アカウントのメールボックスのものだけ有効
      if (opts.threadId) body.threadId = opts.threadId;

      const sent = await gmail.users.messages.send({ userId: "me", requestBody: body }).catch((e: unknown) => {
        throw refusedByGmail(e) ? e : new SendUncertainError();
      });
      if (!sent.data.id) throw new SendUncertainError();

      return {
        id: sent.data.id,
        threadId: sent.data.threadId || undefined,
        from,
        account,
      };
    } catch (e) {
      lastErr = e;
      // preferred 指定時はフォールバックしない（誤アカウント送信防止）。送れたか分からない時も、別の名義で送り直さない
      if (preferred || e instanceof SendUncertainError) break;
    }
  }

  if (lastErr instanceof SendUncertainError) throw lastErr;
  const used = preferred || candidates[0] || "estate";
  throw new Error(friendlySendError(lastErr, used));
}

/**
 * Gmail の下書きだけ作る（送らない）。返信欄の「Gmail に下書き保存」用（2026-12-12）。
 * 選んだ名義の受信箱の下書きに入る。gmail.modify か gmail.compose が要る。
 */
export async function createGmailDraftViaEnv(opts: {
  to: string;
  cc?: string;
  bcc?: string;
  subject: string;
  body: string;
  threadId?: string | null;
  account: string;
}): Promise<{ id: string; messageId?: string; from: string; account: string }> {
  assertSendableRecipients([opts.to, opts.cc, opts.bcc].filter(Boolean).join(", "));
  const account = (opts.account || "").trim().toLowerCase();
  if (!hasOwnGmailToken(account)) {
    throw new Error(`${tokenEnvForAccount(account)} が未設定のため ${account} では下書きを作れません`);
  }
  const client = gmailClientFromEnv(account);
  if (!client.ok) throw new Error(client.error);
  const gmail = client.gmail;
  try {
    const profile = await gmail.users.getProfile({ userId: "me" });
    const from = profile.data.emailAddress || "";
    await assertOwnAccount(account, from, "下書きを作りません");
    const raw = Buffer.from(buildMimeMessage({ to: opts.to, cc: opts.cc, bcc: archiveBcc(account, opts.to, opts.cc, opts.bcc), subject: opts.subject, body: opts.body }), "utf8")
      .toString("base64")
      .replace(/\+/g, "-")
      .replace(/\//g, "_")
      .replace(/=+$/, "");
    const message: { raw: string; threadId?: string } = { raw };
    if (opts.threadId) message.threadId = opts.threadId;
    const d = await gmail.users.drafts.create({ userId: "me", requestBody: { message } });
    return {
      id: String(d.data.id || ""),
      messageId: d.data.message?.id || undefined,
      from,
      account,
    };
  } catch (e) {
    throw new Error(friendlySendError(e, account, "draft"));
  }
}

/**
 * Gmail の下書きを1件消す（116「ディオに依頼」: 案を Slack から送った後、同じ文の下書きを残さないため）。
 * 失敗しても送信の結果は変えない（呼ぶ側は握りつぶしてよい）。消すのは渡された下書き ID だけ。
 */
export async function deleteGmailDraftViaEnv(opts: { draftId: string; account: string }): Promise<boolean> {
  const account = (opts.account || "").trim().toLowerCase();
  const draftId = (opts.draftId || "").trim();
  if (!draftId || !hasOwnGmailToken(account)) return false;
  const client = gmailClientFromEnv(account);
  if (!client.ok) return false;
  try {
    await client.gmail.users.drafts.delete({ userId: "me", id: draftId });
    return true;
  } catch {
    return false;
  }
}

/** 送信予約を書く前の読取専用検査。送信直前にも既存の検査を繰り返す。 */
export async function preflightReminderDraft(account: string, draftId: string, sha256: string, threadId: string): Promise<void> {
  const client = gmailClientFromEnv(account);
  if (!client.ok) throw new Error(client.error);
  const draft = await client.gmail.users.drafts.get({ userId: "me", id: draftId, format: "raw" });
  const bytes = Buffer.from(draft.data.message?.raw || "", "base64url");
  if (draft.data.message?.threadId !== threadId || createHash("sha256").update(bytes).digest("hex") !== sha256) {
    throw new Error("reminder_draft_changed");
  }
  assertDraftArchiveBcc(account, bytes.toString("utf8"));
}
