import { mailDecisionAllowed, canReplyWithFullText } from "@/lib/maFullTextView";
/**
 * メール要対応 — Slack から返信／見送り／Todoist 追加
 * 署名はメール窓口の鍵（MAIL_ACTION_TOKEN。lib/actionKeys.ts）
 */
import { applyInquiryReminder } from "@/lib/inquiryReminder";
import { checkLink, signLink, type LinkCheck } from "@/lib/actionKeys";
import { isChatworkRow, postChatworkMessage, roomLabel } from "@/lib/chatworkSend";
import { loadChatworkRooms, loadPartyPhones } from "@/lib/commHistoryServer";
import { createHash } from "crypto";
import { isImessageChannel } from "@/lib/maChatDraftCopy";
import { revalidatePath } from "next/cache";
import { NextResponse } from "next/server";
import { createGmailDraftViaEnv, sendGmailViaEnv } from "@/lib/gmail/sendFromEnv";
import { DEFAULT_SENDER, normalizeSender } from "@/lib/gmail/senderAccounts";
import { SENT_BUT_NOT_SAVED } from "@/lib/gmail/sendUncertain";
import type { SendEvidence } from "@/lib/sendApproval";
import { sendDirectOnce } from "@/lib/sendApprovalMail";
import { mailboxAccount, threadIdForSend } from "@/lib/mailbox";
import { downloadMaterialFiles } from "@/lib/materialFiles";
import type { MailAttachment, MaterialSource } from "@/lib/materialFileSearch";
import {
  recordMailSkipLearn,
  resetMailSkipStreak,
  skipPendingFromMutedSender,
} from "@/lib/mailActionSkipMute";
import { createServiceClient } from "@/lib/supabase/admin";
import { isSelfEmail, parseEmailAddr } from "@/lib/selfEmails";
import { extractMaterialRequests } from "@/lib/materialRequest";
import { closeTodoistTaskById, createTodoistTask } from "@/lib/todoistTasks";
import { checkStarOrTodoistDone, findStarTodoistTask } from "@/lib/starTodoistGuard";
import { editRatio } from "@/lib/maDecisionBlocks";
import { closePendingTwins, type ClosedTwin } from "@/lib/mailTwin";

/** done = LINE／Chatwork などアプリ側で返信済み（送信はしない） */
export type MailActionSlackAction = "reply" | "skip" | "todoist" | "done";

export {
  isMailSenderMuted,
  recordMailSkipLearn,
  resetMailSkipStreak,
} from "@/lib/mailActionSkipMute";

/** 業者返信 ID は別レーン。それ以外の triage id を対象。 */
export function isMailActionTriageId(id: string): boolean {
  const s = (id || "").trim();
  if (!s || s.length > 80) return false;
  if (/^re-vendor-/i.test(s)) return false;
  return /^[a-zA-Z0-9_.:-]{6,80}$/.test(s);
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

/** s= に入れる期限つきの署名（メール窓口の鍵）。鍵が無ければ空。 */
export function maActionToken(id: string, action: MailActionSlackAction | "loopware"): string {
  return signLink("mail", `ma:${id}:${action}`);
}

/** 署名と期限の確認。鍵が空なら必ず拒否。 */
export function maLinkCheck(
  id: string,
  action: MailActionSlackAction | "loopware",
  token: string | null | undefined,
): LinkCheck {
  return checkLink("mail", `ma:${id}:${action}`, token);
}

export function maSigOk(
  id: string,
  action: MailActionSlackAction | "loopware",
  token: string | null | undefined,
): boolean {
  return maLinkCheck(id, action, token) === "ok";
}

/**
 * 判断デスク（loopware）からのサーバ間依頼の署名（下書き作成など、Slack ボタンに無い操作）。
 * 形は `ma:{id}:{op}`。鍵はメール窓口と同じ（MAIL_ACTION_TOKEN）。鍵が空なら拒否。
 */
export function maOpSigOk(id: string, op: string, token: string | null | undefined): boolean {
  return checkLink("mail", `ma:${id}:${op}`, token) === "ok";
}

export function parseMaAction(
  raw: string | null | undefined,
): MailActionSlackAction | null {
  const a = (raw || "").trim().toLowerCase();
  if (a === "reply" || a === "send" || a === "r") return "reply";
  if (a === "skip" || a === "no" || a === "n" || a === "dismiss") return "skip";
  if (a === "todoist" || a === "task" || a === "t") return "todoist";
  if (a === "done" || a === "replied") return "done";
  return null;
}

type TriageRow = {
  id: string;
  /** LINE / Chatwork / Gmail など */
  channel?: string | null;
  status: string | null;
  subject: string | null;
  draft_text: string | null;
  original_body: string | null;
  from_email: string | null;
  partner: string | null;
  account: string | null;
  lane: string | null;
  kind: string | null;
  summary: string | null;
  folder?: string | null;
  gmail_thread_id: string | null;
  gmail_message_id: string | null;
  payload: Record<string, unknown> | null;
  received_at?: string | null;
};

function asPayload(raw: unknown): Record<string, unknown> {
  if (raw && typeof raw === "object" && !Array.isArray(raw)) {
    return { ...(raw as Record<string, unknown>) };
  }
  return {};
}

/** GenMail propose と同系のレーン推定 */
export function guessMailTodoistLane(
  subject: string,
  summary: string,
  fromEmail: string,
  partner: string,
): string {
  const blob = `${subject}\n${summary}\n${fromEmail}\n${partner}`;
  const rules: Array<[RegExp, string]> = [
    [/幹事|飲み会|懇親会|新年会|BBQ|遊愛会/i, "kanji"],
    [/家族|珠己|円香|千景|家族会議/i, "kazoku"],
    [/戸建|土地値|楽待|健美家|物件調査|千三つ/i, "kodate"],
    [
      /LEAF|ミニテック|ホームプランナー|修繕|退去|原状|空室|管理会社|Grandole|キャラメル|Tcell/i,
      "properties",
    ],
    [/神大家|WeStudy|グルコン|815|オプチャ/i, "kamiooya"],
    [/Todoist|ダッシュボード|KURASHIFT|アプリ|FRIDAY|GenCode|Mesh/i, "apps"],
    [/Raimo|チャプロ|Cursor|Grok|AI|Jarvis|Genspark|GenMail|課金|カード/i, "ai_raimo"],
  ];
  for (const [pat, lane] of rules) {
    if (pat.test(blob)) return lane;
  }
  return "ai_raimo";
}

/** Slack で作った下書きを保存（開き直しても作り直さない） */
export async function saveMailActionDraft(id: string, text: string, source: string): Promise<void> {
  const sb = createServiceClient();
  if (!sb || !text.trim()) return;
  const row = await fetchMailActionTriage(id);
  if (!row || String(row.draft_text || "").trim()) return;
  const payload = asPayload(row.payload);
  payload.draft_source = source;
  payload.draft_created_at = new Date().toISOString();
  await sb
    .from("triage_items")
    .update({ draft_text: text, payload, updated_at: new Date().toISOString() })
    .eq("id", id);
}

/**
 * 「過去資料で回答案」の結果を保存する。下書きは AI のものなので上書きしてよい
 * （送った本文は送信時に draft_text へ入り直す）。候補は返信モーダルで使う。
 */
export async function saveMailActionPrep(
  id: string,
  opts: { draft?: string; candidates: unknown[]; terms: string[] },
): Promise<void> {
  const sb = createServiceClient();
  if (!sb) return;
  const row = await fetchMailActionTriage(id);
  if (!row || String(row.status || "") === "sent") return;
  const payload = asPayload(row.payload);
  const now = new Date().toISOString();
  payload.material_candidates = opts.candidates.slice(0, 10);
  payload.material_prep = { at: now, terms: opts.terms, n: opts.candidates.length };
  const patch: Record<string, unknown> = { payload, updated_at: now };
  if (opts.draft?.trim()) {
    patch.draft_text = opts.draft;
    payload.draft_source = "slack_prep";
    payload.draft_created_at = now;
  }
  await sb.from("triage_items").update(patch).eq("id", id);
}

/** 返信案の「本文だけ」メッセージの場所を payload に保存（null で消す）。作り直し・見送りで古い案を消すため */
export async function saveChatDraftMsgRef(
  id: string,
  ref: { channel: string; ts: string } | null,
): Promise<void> {
  const sb = createServiceClient();
  if (!sb) return;
  const row = await fetchMailActionTriage(id);
  if (!row) return;
  const payload = asPayload(row.payload);
  if (ref) payload.chat_draft_msg = ref;
  else delete payload.chat_draft_msg;
  await sb.from("triage_items").update({ payload, updated_at: new Date().toISOString() }).eq("id", id);
}

/**
 * iMessage の送信待ちに1通積む（Slack の［📤 iMessageで送る］→ 確認ダイアログの「送信する」）。
 * 送るのは Mac の係（scripts/jarvis_imessage_send_worker.py）。ここでは送らない。
 * 宛先は名簿 comm_parties.chat_ids.phones の1件だけ（複数・無しは送らない）。同じ要対応の二重積みは DB の一意索引で止める。
 */
export async function enqueueImessageSend(
  id: string,
  opts: { requestedBy?: string; slackChannel?: string; slackTs?: string },
): Promise<{ ok: true; handle: string; body: string; who: string } | { ok: false; message: string }> {
  const sb = createServiceClient();
  if (!sb) return { ok: false, message: "Supabase が未設定です" };
  const row = await fetchMailActionTriage(id);
  if (!row) return { ok: false, message: "対象の要対応が見つかりません" };
  if (String(row.status || "") === "sent") return { ok: false, message: "もう返信済みです（送っていません）" };
  if (!isImessageChannel(String(row.channel || ""))) return { ok: false, message: "iMessage の要対応ではありません" };
  const body = String(row.draft_text || "").trim();
  if (!body) return { ok: false, message: "返信案がありません。「✍️ 返信案を作る」を先に押してください" };
  const phones = await loadPartyPhones(row.folder);
  if (phones.length !== 1) {
    return {
      ok: false,
      message: phones.length
        ? "名簿に番号が複数あり宛先を決められないので送っていません。「iMessageで開く」から送ってください"
        : "名簿（連絡先一覧の phones）に番号が無いので送れません",
    };
  }
  const handle = phones[0];
  const { error } = await sb.from("chat_send_jobs").insert({
    triage_id: id,
    channel: "imessage",
    to_handle: handle,
    body,
    body_hash: createHash("sha256").update(body, "utf8").digest("hex"),
    requested_by: opts.requestedBy || null,
    slack_channel: opts.slackChannel || null,
    slack_ts: opts.slackTs || null,
  });
  if (error) {
    if (error.code === "23505") return { ok: false, message: "この要対応はもう送信待ち（または送信済み）です。二重には送りません" };
    return { ok: false, message: `送信待ちに積めませんでした: ${error.message}` };
  }
  return { ok: true, handle, body, who: String(row.partner || row.from_email || "相手") };
}

export async function fetchMailActionTriage(
  id: string,
): Promise<TriageRow | null> {
  const sb = createServiceClient();
  if (!sb) return null;
  const { data, error } = await sb
    .from("triage_items")
    .select(
      "id,status,subject,draft_text,original_body,from_email,partner,account,lane,kind,channel,summary,folder,gmail_thread_id,gmail_message_id,payload,received_at",
    )
    .eq("id", id)
    .maybeSingle();
  if (error || !data) return null;
  const payload = asPayload(data.payload);
  if (payload.re_vendor_reply) return null;
  return { ...data, payload } as TriageRow;
}

export function editFormHtml(row: TriageRow, sig: string): string {
  const draft = row.draft_text || "";
  const inbound = (row.original_body || "").slice(0, 4000);
  const who = row.partner || row.from_email || "相手";
  const subject = row.subject || "(件名なし)";
  return `<!doctype html><html lang="ja"><meta charset="utf-8"/>
<title>メール返信を編集して送信</title>
<body style="font-family:system-ui;padding:1.5rem;max-width:42rem;color:#111">
<h1 style="font-size:1.2rem">返信する — ${esc(String(who))}</h1>
<p style="color:#4b5563;font-size:0.9rem">件名: ${esc(String(subject))}</p>
<details style="margin:1rem 0" open><summary>受け取った本文（抜粋）</summary>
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
<p style="margin-top:1.5rem;color:#6b7280;font-size:0.8rem">送信は ${esc(String(row.account || "admin"))} アカウント。本操作＝対外了承とします。</p>
</body></html>`;
}

export type MaApplyResult = {
  ok: boolean;
  message: string;
  status?: string;
  todoist_url?: string;
  muted?: boolean;
  muted_siblings_skipped?: number;
  /** 同時に閉じた双子（取込の経路が違う同じメール）の id */
  twins_closed?: string[];
  /** 見送りがしきい値に届いた（Slack で「次からも？」と聞く） */
  mute_ask?: { skips: number };
  slack_deleted?: boolean;
  digest_deleted?: boolean;
  digest_updated?: boolean;
  digest_remaining?: number;
};

function revalidateMailActionPaths() {
  try {
    revalidatePath("/");
    revalidatePath("/general");
    revalidatePath("/partner");
    revalidatePath("/queue");
    revalidatePath("/archive");
  } catch {
    /* API route 以外では無視 */
  }
}

/** 見送り後に Slack カードを消す（Bot が投稿したメッセージのみ） */
export async function deleteSlackMaMessage(opts: {
  channel?: string | null;
  ts?: string | null;
}): Promise<boolean> {
  const bot = (process.env.SLACK_BOT_TOKEN || "").trim();
  const channel = String(opts.channel || "").trim();
  const ts = String(opts.ts || "").trim();
  if (!bot || !channel || !ts) return false;
  try {
    const res = await fetch("https://slack.com/api/chat.delete", {
      method: "POST",
      headers: {
        Authorization: `Bearer ${bot}`,
        "Content-Type": "application/json; charset=utf-8",
      },
      body: JSON.stringify({ channel, ts }),
    });
    const j = (await res.json()) as { ok?: boolean; error?: string };
    return Boolean(j.ok);
  } catch {
    return false;
  }
}

async function updateSlackMaMessage(opts: {
  channel: string;
  ts: string;
  text: string;
  blocks: unknown[];
}): Promise<boolean> {
  const bot = (process.env.SLACK_BOT_TOKEN || "").trim();
  if (!bot) return false;
  try {
    const res = await fetch("https://slack.com/api/chat.update", {
      method: "POST",
      headers: {
        Authorization: `Bearer ${bot}`,
        "Content-Type": "application/json; charset=utf-8",
      },
      body: JSON.stringify({
        channel: opts.channel,
        ts: opts.ts,
        text: opts.text,
        blocks: opts.blocks,
      }),
    });
    const j = (await res.json()) as { ok?: boolean; error?: string };
    return Boolean(j.ok);
  } catch {
    return false;
  }
}

type DigestSibling = {
  id: string;
  subject: string | null;
  partner: string | null;
  summary: string | null;
  payload: Record<string, unknown>;
};

function digestScoreOf(pl: Record<string, unknown>): number {
  const d = pl.slack_ma_digest;
  if (d && typeof d === "object" && !Array.isArray(d)) {
    const s = (d as Record<string, unknown>).score;
    if (typeof s === "number") return s;
    if (typeof s === "string" && s.trim()) return Number(s) || 0;
  }
  return 0;
}

function buildDigestUpdatePayload(rows: DigestSibling[]): {
  text: string;
  blocks: unknown[];
} {
  const n = rows.length;
  const when = new Date().toLocaleString("ja-JP", {
    timeZone: "Asia/Tokyo",
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
  });
  // 本線は短索引のみ（要旨・詳細リンクはスレのカード側）
  const lines = rows.map((row, i) => {
    const partner = String(row.partner || "").trim() || "—";
    let subject = String(row.subject || "(件名なし)").trim();
    if (subject.length > 48) subject = `${subject.slice(0, 47)}…`;
    return `${i + 1}. *${partner}* — ${subject}`;
  });
  const body = lines.join("\n").slice(0, 2900) || "(対象なし)";
  return {
    text: `【メール要対応】残${n}件（${when}）— スレを開いて操作`,
    blocks: [
      {
        type: "header",
        text: {
          type: "plain_text",
          text: `メール要対応 — 残${n}件`,
          emoji: true,
        },
      },
      {
        type: "section",
        text: {
          type: "mrkdwn",
          text:
            `*${when}* · 対応後に更新\n` +
            "👉 *スレッドを開く* → 各カードで返信／見送り／Todoist\n" +
            "メール原文はカードと同じスレッド（チャットは「全文を見る」）",
        },
      },
      {
        type: "section",
        text: { type: "mrkdwn", text: body },
      },
      {
        type: "context",
        elements: [
          {
            type: "mrkdwn",
            text: "本線は索引のみ · 見送り／返信／Todoist 後に更新 · 残0で削除",
          },
        ],
      },
    ],
  };
}

/**
 * 同一バッチのダイジェストを同期する。
 * - 残 pending あり → chat.update（一覧を残件だけに）
 * - 残 0 → chat.delete（ダイジェストごと消す）
 */
export async function syncMailActionDigest(opts: {
  digestChannel?: string | null;
  digestTs?: string | null;
}): Promise<{
  deleted?: boolean;
  updated?: boolean;
  remaining?: number;
}> {
  const channel = String(opts.digestChannel || "").trim();
  const ts = String(opts.digestTs || "").trim();
  if (!channel || !ts) return {};

  const sb = createServiceClient();
  if (!sb) return {};

  const { data, error } = await sb
    .from("triage_items")
    .select("id,status,subject,partner,summary,payload")
    .eq("status", "pending")
    .filter("payload->>slack_ma_digest_ts", "eq", ts)
    .limit(20);

  if (error) {
    return {};
  }

  const remaining: DigestSibling[] = (data || [])
    .map((r) => ({
      id: String(r.id),
      subject: r.subject as string | null,
      partner: r.partner as string | null,
      summary: r.summary as string | null,
      payload: asPayload(r.payload),
    }))
    .filter((r) => String(r.payload.slack_ma_digest_ts || "") === ts)
    .sort((a, b) => digestScoreOf(b.payload) - digestScoreOf(a.payload));

  if (remaining.length === 0) {
    const deleted = await deleteSlackMaMessage({ channel, ts });
    return { deleted, remaining: 0 };
  }

  const payload = buildDigestUpdatePayload(remaining);
  const updated = await updateSlackMaMessage({
    channel,
    ts,
    text: payload.text,
    blocks: payload.blocks,
  });
  return { updated, remaining: remaining.length };
}

async function syncDigestFromPayload(
  payload: Record<string, unknown>,
): Promise<{
  digest_deleted?: boolean;
  digest_updated?: boolean;
  digest_remaining?: number;
}> {
  const sync = await syncMailActionDigest({
    digestChannel: String(payload.slack_ma_digest_channel || ""),
    digestTs: String(payload.slack_ma_digest_ts || ""),
  });
  if (sync.remaining === undefined) return {};
  return {
    digest_deleted: sync.deleted,
    digest_updated: sync.updated,
    digest_remaining: sync.remaining,
  };
}

/**
 * 返信・見送り・回答済みのあと、取込の経路が違う同じメール（双子）の pending も同じ状態にする（アイテム660）。
 * 双子に別のダイジェストがあれば、その一覧も残件に合わせる。失敗しても本線の結果は変えない。
 */
async function closeTwinsAfterAction(
  sb: NonNullable<ReturnType<typeof createServiceClient>>,
  row: TriageRow,
  status: string,
  action: MailActionSlackAction,
  source: string,
  mainPayload: Record<string, unknown>,
): Promise<{ twins_closed?: string[]; note: string }> {
  let closed: ClosedTwin[] = [];
  try {
    closed = await closePendingTwins(sb, row, { status, action, source });
  } catch (e) {
    console.error(`twin close skip ${row.id}: ${e instanceof Error ? e.message : String(e)}`);
    return { note: "" };
  }
  if (!closed.length) return { note: "" };
  const mainTs = String(mainPayload.slack_ma_digest_ts || "");
  const seen = new Set<string>([mainTs]);
  for (const t of closed) {
    if (!t.digestTs || seen.has(t.digestTs)) continue;
    seen.add(t.digestTs);
    await syncMailActionDigest({ digestChannel: t.digestChannel, digestTs: t.digestTs });
  }
  return {
    twins_closed: closed.map((t) => t.id),
    note: ` · 同じメールの別の行 ${closed.length} 件も同じ状態にしました`,
  };
}

/** 「Todoist追加」で後回しにした返信の目印（朝の再掲で拾い直す） */
export const MAIL_REPLY_WAIT_LABEL = "返信待ち";
/** 資料依頼の目印 */
export const MATERIAL_WAIT_LABEL = "資料待ち";
/** 後回しの既定期日（JST で 2 日後／資料集めは 3 日後） */
const MAIL_REPLY_WAIT_DAYS = 2;
const MATERIAL_WAIT_DAYS = 3;

function mailReplyWaitDue(days: number): string {
  const jst = new Date(Date.now() + 9 * 3600 * 1000);
  jst.setUTCDate(jst.getUTCDate() + days);
  return jst.toISOString().slice(0, 10);
}

const EMAIL_RE = /^[^\s@<>]+@[^\s@<>]+\.[^\s@<>]+$/;

/** 返信に使える送信元（Vercel の Gmail トークンと対応） */
export const MAIL_SEND_ACCOUNTS = [
  { key: "estate", label: "estate（matsuno.estate@gmail.com）" },
  { key: "admin", label: "admin（admin@livingsupport-matsu.co.jp）" },
  { key: "m19m", label: "m19m（m19m.hrts83@gmail.com）" },
] as const;

export function normalizeMailAccount(raw: string | null | undefined): string {
  const a = String(raw || "").trim().toLowerCase();
  if (a === "livingsupport") return "admin";
  return MAIL_SEND_ACCOUNTS.some((x) => x.key === a) ? a : "";
}

/**
 * 返信の宛先候補。from_email が無い行（パートナーやり取り md 由来）は
 * 本文の最初の他者アドレス（署名・引用ヘッダ）から推定する。
 */
export function guessMailReplyTo(row: {
  from_email?: string | null;
  original_body?: string | null;
}): string {
  const from = parseEmailAddr(row.from_email);
  if (from && !isSelfEmail(from)) return from;
  const found = String(row.original_body || "").match(
    /[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}/g,
  );
  for (const raw of found || []) {
    const addr = raw.toLowerCase();
    if (isSelfEmail(addr) || /no-?reply|mailer-daemon/.test(addr)) continue;
    return addr;
  }
  return "";
}

/**
 * 返信を Gmail の下書きとして保存するだけ（送らない・2026-12-12）。判断デスクの返信欄の
 * 「Gmail に下書き保存」から。選んだ名義（既定 estate）の受信箱の下書きに入る。
 * 状態は変えない（送信済みにしない）。作った下書き ID を payload.gmail_drafts に残す。
 */
export async function createReplyGmailDraft(
  id: string,
  opts: { body: string; to?: string; account?: string },
): Promise<{ ok: boolean; message: string; draftId?: string; from?: string; account?: string }> {
  const row = await fetchMailActionTriage(id);
  if (!row) return { ok: false, message: "対象のメールが見つかりません" };
  if (String(row.status || "") === "sent") return { ok: false, message: "すでに送信済みです" };
  const body = String(opts.body || "").trim();
  if (!body) return { ok: false, message: "本文が空です" };
  const to = (opts.to || guessMailReplyTo(row)).trim();
  if (!to) return { ok: false, message: "宛先がありません。宛先欄に入力してください" };
  if (!EMAIL_RE.test(to)) return { ok: false, message: `宛先の形式が正しくありません: ${to}` };
  let subject = String(row.subject || "").trim() || "（件名なし）";
  if (!/^re:/i.test(subject)) subject = `Re: ${subject}`;
  const account = normalizeSender(opts.account) || DEFAULT_SENDER;
  try {
    const d = await createGmailDraftViaEnv({
      to,
      subject,
      body,
      threadId: threadIdForSend(row, account),
      account,
    });
    const sb = createServiceClient();
    if (sb) {
      const payload = asPayload(row.payload);
      const list = Array.isArray(payload.gmail_drafts) ? (payload.gmail_drafts as unknown[]) : [];
      payload.gmail_drafts = [
        ...list.slice(-4),
        { id: d.id, account: d.account, from: d.from, to, at: new Date().toISOString(), via: "loopware_desk" },
      ];
      await sb.from("triage_items").update({ payload }).eq("id", id);
    }
    console.log(`[lw-gmail-draft] item=${id} account=${d.account} draft=${d.id} ok`);
    return {
      ok: true,
      message: `${d.from || account} の Gmail に下書きを保存しました（送信はしていません）`,
      draftId: d.id,
      from: d.from,
      account: d.account,
    };
  } catch (e) {
    const msg = e instanceof Error ? e.message : String(e);
    console.log(`[lw-gmail-draft] item=${id} account=${account} failed`);
    return { ok: false, message: msg };
  }
}

export async function applyMailActionSlack(
  id: string,
  action: MailActionSlackAction,
  opts?: {
    body?: string;
    source?: string;
    /** 返信の宛先（モーダルで編集）。未指定は from_email → 本文からの推定 */
    to?: string;
    /** 送信元アカウント estate|admin|m19m（モーダルで選択） */
    account?: string;
    /** 添付する資料（モーダルで選んだ OneDrive / Google Drive のファイル） */
    attachments?: Array<{ s: MaterialSource; id: string }>;
    /** 見送り後もカードを残す（Slack で理由タグを出すため） */
    keepCard?: boolean;
    /** 返信モーダルで測ったこと（判断ログ用） */
    timing?: { openedAt?: number; proofread?: number; revise?: number; findFiles?: number };
    /** Chatwork の返信待ちで送るルーム（判断デスクで選択。名簿に登録されたルームだけ） */
    chatworkRoomId?: string;
    /** 原文の全文を同じスレッドに分けて出してある（返信画面の表示上限を当てない） */
    fullTextShown?: boolean;
    /** 送信の承認の道で送り終わった物（アイテム835）。ここでは送らず、送信済みの片付けだけする */
    alreadySent?: SendEvidence;
  },
): Promise<MaApplyResult> {
  const row = await fetchMailActionTriage(id);
  if (!row) {
    return { ok: false, message: "対象のメール要対応が見つかりません" };
  }
  if (!opts?.alreadySent && !mailDecisionAllowed(row)) return { ok: false, message: "原文未確認。再取得するまで判断できません。" };
  if (action === "reply" && !opts?.alreadySent && !opts?.fullTextShown && !canReplyWithFullText(row)) return { ok: false, message: "原文が返信画面の全文表示上限を超えています。途中までの表示では送信できません。" };
  const st = String(row.status || "pending");
  if (st === "sent") {
    return { ok: false, message: "すでに送信済みです" };
  }
  if (action === "skip" && (st === "skipped" || st === "done")) {
    const pl = asPayload(row.payload);
    const slackDeleted = await deleteSlackMaMessage({
      channel: String(pl.slack_ma_channel || ""),
      ts: String(pl.slack_ma_ts || ""),
    });
    const digestSync = await syncDigestFromPayload(pl);
    return {
      ok: true,
      message: "すでに見送り済みです",
      status: st,
      slack_deleted: slackDeleted,
      ...digestSync,
    };
  }
  if (action === "todoist" && st === "todoist") {
    const url = String(asPayload(row.payload).todoist_url || "");
    return {
      ok: true,
      message: url ? `すでに Todoist 登録済: ${url}` : "すでに Todoist 登録済です",
      status: st,
      todoist_url: url || undefined,
    };
  }

  const sb = createServiceClient();
  if (!sb) {
    return { ok: false, message: "Service Role 未設定" };
  }
  const payload = asPayload(row.payload);
  const source = opts?.source || "slack_ma";
  const now = new Date().toISOString();

  if (payload.inquiry_reminder) {
    if (action !== "reply") return { ok: false, message: "催促は内容確認後の個別了承だけで送信できます" };
    const result = await applyInquiryReminder(sb, row, opts || {});
    if (result.ok) revalidateMailActionPaths();
    return result;
  }

  if (action === "skip") {
    const learn = await recordMailSkipLearn(
      String(row.from_email || ""),
      String(row.subject || ""),
    );
    payload.slack_ma_action = { action: "skip", at: now, source };
    payload.mail_skip_learn = learn;
    // 後回し（Todoist）の再掲を見送ったらタスクも閉じる
    if (payload.todoist_task_id && !payload.todoist_closed_at) {
      const closed = await closeTodoistTaskById(
        String(payload.todoist_task_id),
        "【Jarvis】Slack で返信不要（見送り）にしました",
      );
      if (closed.ok) payload.todoist_closed_at = now;
    }
    const { error } = await sb
      .from("triage_items")
      .update({
        status: "skipped",
        payload,
        updated_at: now,
      })
      .eq("id", id);
    if (error) return { ok: false, message: error.message };
    const twinsSkip = await closeTwinsAfterAction(sb, row, "skipped", action, source, payload);
    let siblings = 0;
    if (learn.muted) {
      siblings = await skipPendingFromMutedSender({
        fromEmail: String(row.from_email || ""),
        excludeId: id,
        source: "slack_ma_mute",
      });
    }
    const muteNote = learn.muted
      ? ` · 送信者を Slack／Dashboard 未読から除外（見送り ${learn.skips} 回）` +
        (siblings ? ` · 同送信者の未読 ${siblings} 件も閉じました` : "")
      : learn.key
        ? ` · 見送りカウント ${learn.skips}`
        : "";
    // チャット上からカードを消す（振り返り不要）。Slack ボタンからは理由タグのため残す
    const slackDeleted = opts?.keepCard
      ? false
      : await deleteSlackMaMessage({
          channel: String(payload.slack_ma_channel || ""),
          ts: String(payload.slack_ma_ts || ""),
        });
    // 同一バッチのダイジェスト: 残 pending で更新／0件なら削除
    const digestSync = await syncDigestFromPayload(payload);
    revalidateMailActionPaths();
    return {
      ok: true,
      message: `見送りにしました（${row.partner || row.from_email || id}）${muteNote}${twinsSkip.note}`,
      status: "skipped",
      twins_closed: twinsSkip.twins_closed,
      muted: learn.muted,
      muted_siblings_skipped: siblings || undefined,
      mute_ask: learn.ask ? { skips: learn.skips } : undefined,
      slack_deleted: slackDeleted,
      ...digestSync,
    };
  }

  if (action === "todoist") {
    // 同じメールで起票済みなら作り直さない（ボタン再押下・別カードからの押下）
    if (payload.todoist_task_id && payload.todoist_url) {
      return {
        ok: true,
        message: `Todoist に登録済みです: ${String(payload.todoist_url)}`,
        status: "todoist",
        todoist_url: String(payload.todoist_url),
      };
    }
    // 判断B（2026-11-15）: スター付き・Todoist済は予定タスク「スター付きメール→Todoist起票」の担当。
    // 116 からは作らない。確かめられない時は従来どおり作る。
    const star = await checkStarOrTodoistDone({
      messageId: row.gmail_message_id,
      account: mailboxAccount(row),
    });
    if (star.checked && (star.starred || star.todoistDone)) {
      const existing = await findStarTodoistTask(row.gmail_thread_id);
      payload.slack_ma_action = { action: "todoist", at: now, source };
      payload.todoist_by_star = {
        at: now,
        starred: star.starred,
        todoist_done: star.todoistDone,
        thread: row.gmail_thread_id || null,
      };
      if (existing) {
        payload.todoist_task_id = existing.id;
        payload.todoist_url = existing.url;
      }
      const { error: starErr } = await sb
        .from("triage_items")
        .update({ status: "todoist", payload, updated_at: now })
        .eq("id", id);
      if (starErr) return { ok: false, message: starErr.message };
      const digestSyncStar = await syncDigestFromPayload(payload);
      revalidateMailActionPaths();
      return {
        ok: true,
        message: existing
          ? `スター起票で登録済みです: ${existing.url}`
          : star.todoistDone
            ? "スター起票で登録済みです（Todoist済）"
            : "スター付きのメールです。平日 8:38 のスター起票で Todoist に入ります",
        status: "todoist",
        todoist_url: existing?.url,
        ...digestSyncStar,
      };
    }
    const subject = String(row.subject || "").trim() || "(件名なし)";
    const partner = String(row.partner || "").trim();
    const fromEmail = String(row.from_email || "");
    const lane = guessMailTodoistLane(
      subject,
      [row.summary || "", fromEmail, partner].join("\n"),
      fromEmail,
      partner,
    );
    // 「資料を送って」系は品目リスト付きで「資料待ち」にする（集めてから返信）
    const materials = extractMaterialRequests(row.original_body);
    const tag = materials.length ? "[資料待ち]" : "[メール要対応]";
    const titleBase = partner ? `${tag}[${partner}] ${subject}` : `${tag} ${subject}`;
    const title = titleBase.slice(0, 200);
    const outLinks = [
      `triage_id=${id}`,
      row.gmail_thread_id ? `gmail_thread=${row.gmail_thread_id}` : "",
      row.gmail_message_id ? `gmail_message=${row.gmail_message_id}` : "",
    ].filter(Boolean);
    const summaryBlock = [
      ...(materials.length
        ? ["【依頼された資料】", ...materials.map((m) => `- [ ] ${m}`), ""]
        : []),
      "【Jarvis】",
      `サマリ: ${(row.summary || subject).replace(/\s+/g, " ").slice(0, 280)}`,
      "アウトプット:",
      ...outLinks.map((l) => `- ${l}`),
      "",
      `From: ${fromEmail}`,
      `lane=${row.lane || ""} kind=${row.kind || ""}`,
      (row.original_body || "").slice(0, 600),
    ].join("\n").slice(0, 4000);
    const created = await createTodoistTask(lane, {
      title,
      mark: "requested",
      summary: summaryBlock,
      labels: materials.length
        ? ["quick", MAIL_REPLY_WAIT_LABEL, MATERIAL_WAIT_LABEL]
        : ["quick", MAIL_REPLY_WAIT_LABEL],
      // 期日なしだと 313 にも朝の再掲にも乗らず埋もれる。資料集めは少し長めに取る
      due: mailReplyWaitDue(materials.length ? MATERIAL_WAIT_DAYS : MAIL_REPLY_WAIT_DAYS),
    });
    if (!created.ok) {
      return { ok: false, message: `Todoist 起票失敗: ${created.error}` };
    }
    await resetMailSkipStreak(fromEmail);
    payload.slack_ma_action = { action: "todoist", at: now, source };
    payload.todoist_task_id = created.id;
    payload.todoist_url = created.url;
    payload.todoist_lane = lane;
    const { error } = await sb
      .from("triage_items")
      .update({
        status: "todoist",
        payload,
        updated_at: now,
      })
      .eq("id", id);
    if (error) return { ok: false, message: error.message };
    const digestSync = await syncDigestFromPayload(payload);
    revalidateMailActionPaths();
    return {
      ok: true,
      message: `Todoist に登録しました [${lane}]: ${created.url}`,
      status: "todoist",
      todoist_url: created.url,
      ...digestSync,
    };
  }

  if (action === "done") {
    // チャット（LINE／Chatwork 等）はアプリで返信し、ここでは記録だけ。
    // メールでは「回答不要・回答済み」。見送りと違い送信者は除外せず、次回も判断に出す
    await resetMailSkipStreak(String(row.from_email || ""));
    payload.slack_ma_action = { action: "done", at: now, source };
    payload.manual_reply = { at: now, channel: String(row.lane || "") };
    if (payload.todoist_task_id && !payload.todoist_closed_at) {
      const closed = await closeTodoistTaskById(
        String(payload.todoist_task_id),
        "【Jarvis】アプリで返信済み（Slack で記録）",
      );
      if (closed.ok) payload.todoist_closed_at = now;
    }
    const { error } = await sb
      .from("triage_items")
      .update({ status: "sent", payload, updated_at: now })
      .eq("id", id);
    if (error) return { ok: false, message: error.message };
    const twinsDone = await closeTwinsAfterAction(sb, row, "sent", action, source, payload);
    const digestSync = await syncDigestFromPayload(payload);
    revalidateMailActionPaths();
    return {
      ok: true,
      message: `回答不要・回答済みにしました（${row.partner || id}）· 次回も判断に出します${twinsDone.note}`,
      status: "sent",
      twins_closed: twinsDone.twins_closed,
      ...digestSync,
    };
  }

  // reply（送信）
  const body = (opts?.body ?? row.draft_text ?? "").trim();
  if (!body) {
    return { ok: false, message: "返信本文が空です。編集してから送ってください" };
  }

  // Chatwork の返信待ち → Chatwork API で送る（2026-11-20。メールの宛先・送信元は使わない）
  if (isChatworkRow(row)) {
    const rooms = await loadChatworkRooms(row.folder);
    const roomId = String(opts?.chatworkRoomId || "").trim();
    const room = rooms.find((r) => r.id === roomId);
    if (!room) {
      return {
        ok: false,
        message: rooms.length
          ? "送り先の Chatwork ルームを選んでください（名簿に登録されたルームだけ送れます）"
          : "この相手の Chatwork ルームが名簿（連絡先一覧.yaml）に登録されていません",
      };
    }
    const posted = await postChatworkMessage(room.id, body);
    if (!posted.ok) {
      payload.last_send_error = posted.error;
      payload.last_send_error_at = now;
      await sb.from("triage_items").update({ payload, updated_at: now }).eq("id", id);
      return { ok: false, message: posted.error };
    }
    payload.sent_at = now;
    payload.chatwork_sent_message_id = posted.messageId;
    payload.chatwork_sent_room_id = room.id;
    payload.chatwork_sent_room_name = room.name;
    payload.sent_to = roomLabel(room);
    const t = opts?.timing;
    payload.slack_ma_action = {
      action: "reply",
      at: now,
      source,
      channel: "chatwork",
      edit_ratio: editRatio(row.draft_text, body),
      draft_source: payload.draft_source || undefined,
      decide_ms: t?.openedAt && Date.now() > t.openedAt ? Date.now() - t.openedAt : undefined,
    };
    delete payload.last_send_error;
    const { error } = await sb
      .from("triage_items")
      .update({ status: "sent", draft_text: body, payload, updated_at: now })
      .eq("id", id);
    if (error) return { ok: false, message: `送信はできましたが記録に失敗: ${error.message}` };
    const todoistTaskId = String(payload.todoist_task_id || "");
    if (todoistTaskId && !payload.todoist_closed_at) {
      const closed = await closeTodoistTaskById(todoistTaskId, `【Jarvis】判断デスクから Chatwork 送信済み → ${room.name}`);
      if (closed.ok) {
        payload.todoist_closed_at = now;
        await sb.from("triage_items").update({ payload }).eq("id", id);
      }
    }
    const digestSync = await syncDigestFromPayload(payload);
    revalidateMailActionPaths();
    return {
      ok: true,
      message: `送信しました → 送り先: ${roomLabel(room)}（${row.partner || id}）。やり取り.md と台帳には次の取り込みで入ります`,
      status: "sent",
      ...digestSync,
    };
  }
  const to = (opts?.to || guessMailReplyTo(row)).trim();
  if (!to) {
    return { ok: false, message: "宛先がありません。宛先欄に入力してください" };
  }
  if (!opts?.alreadySent && !EMAIL_RE.test(to)) {
    return { ok: false, message: `宛先の形式が正しくありません: ${to}` };
  }
  let subject = String(row.subject || "").trim() || "（件名なし）";
  if (!/^re:/i.test(subject)) subject = `Re: ${subject}`;
  const receivedAccount = normalizeMailAccount(row.account);
  const account = normalizeMailAccount(opts?.account) || receivedAccount || "estate";

  let attachments: MailAttachment[] = [];
  if (opts?.attachments?.length) {
    try {
      attachments = await downloadMaterialFiles(opts.attachments);
    } catch (e) {
      return {
        ok: false,
        message: `添付資料を取得できませんでした: ${e instanceof Error ? e.message : String(e)}`,
      };
    }
  }

  try {
    const done = opts?.alreadySent;
    const r = done
      ? null
      : await sendDirectOnce(sb, row, {
          to,
          account,
          via: source,
          send: (mark) =>
            sendGmailViaEnv({
              to,
              subject,
              body,
              attachments,
              // threadId は受信したメールボックスのものなので、送信元を変えたら付けない
              threadId: threadIdForSend(row, account),
              account,
              mark,
            }),
        });
    if (r && !r.ok) return { ok: false, message: r.message };
    // 送信済みを読み戻した証拠。承認の台帳の evidence と同じ形
    const evidence = (done || r?.evidence)!;
    const sent = { id: evidence.gmail_message_id, threadId: evidence.gmail_thread_id, from: evidence.from || "", account: evidence.account };
    payload.send_evidence = evidence;
    payload.sent_at = now;
    payload.gmail_sent_id = sent.id;
    payload.gmail_sent_thread_id = sent.threadId || row.gmail_thread_id;
    payload.gmail_sent_from = sent.from;
    payload.gmail_sent_account = sent.account;
    payload.sent_to = to;
    if (attachments.length) payload.sent_attachments = attachments.map((a) => a.filename);
    const t = opts?.timing;
    const assist = t
      ? Object.fromEntries(
          Object.entries({ proofread: t.proofread, revise: t.revise, find_files: t.findFiles }).filter(
            ([, v]) => Number(v) > 0,
          ),
        )
      : {};
    payload.slack_ma_action = {
      action: "reply",
      at: now,
      source,
      // 判断ログ用（owner_decisions.payload にトリガーが写す）
      edit_ratio: editRatio(row.draft_text, body),
      draft_source: payload.draft_source || undefined,
      decide_ms:
        t?.openedAt && Date.now() > t.openedAt ? Date.now() - t.openedAt : undefined,
      assist: Object.keys(assist).length ? assist : undefined,
    };
    delete payload.last_send_error;
    const { error } = await sb
      .from("triage_items")
      .update({
        status: "sent",
        draft_text: body,
        payload,
        updated_at: now,
      })
      .eq("id", id);
    if (error) return { ok: false, message: `${SENT_BUT_NOT_SAVED}（${error.message}）` };
    // 後回し（Todoist）から返信したらタスクも閉じる
    const todoistTaskId = String(payload.todoist_task_id || "");
    if (todoistTaskId && !payload.todoist_closed_at) {
      const closed = await closeTodoistTaskById(
        todoistTaskId,
        `【Jarvis】Slack から返信送信済み → ${to}`,
      );
      if (closed.ok) {
        payload.todoist_closed_at = now;
        await sb.from("triage_items").update({ payload }).eq("id", id);
      }
    }
    await resetMailSkipStreak(to);
    const twinsReply = await closeTwinsAfterAction(sb, row, "sent", action, source, payload);
    const digestSync = await syncDigestFromPayload(payload);
    revalidateMailActionPaths();
    return {
      ok: true,
      message: `送信しました → ${to}（${row.partner || id}）${attachments.length ? `／添付${attachments.length}件` : ""}${twinsReply.note}`,
      status: "sent",
      twins_closed: twinsReply.twins_closed,
      ...digestSync,
    };
  } catch (e) {
    const errMsg = e instanceof Error ? e.message : String(e);
    payload.last_send_error = errMsg;
    payload.last_send_error_at = now;
    await sb
      .from("triage_items")
      .update({
        payload,
        updated_at: now,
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

export function maActionUrl(
  id: string,
  action: MailActionSlackAction,
): string {
  const sig = maActionToken(id, action);
  const base = dashboardBase();
  return `${base}/api/g/ma/${action}/${encodeURIComponent(id)}?s=${sig}`;
}
