"use server";

import { BlockedRecipientError } from "@/lib/gmail/blockedRecipient";
import { deskWorthy } from "@/lib/deskWorthy";
import { revalidatePath } from "next/cache";
import { createClient } from "@/lib/supabase/server";
import { currentActorId, withActorId } from "@/lib/decisionActor";
import {
  gmailSendConfigured,
  sendGmailViaEnv,
} from "@/lib/gmail/sendFromEnv";
import { mailboxAccount, threadIdForSend } from "@/lib/mailbox";
import { SENT_BUT_NOT_SAVED } from "@/lib/gmail/sendUncertain";
import { sendDirectOnce } from "@/lib/sendApprovalMail";
import { markGmailReadViaEnv } from "@/lib/gmail/markReadFromEnv";
import type { CursorAskState } from "@/lib/localHandoff";
import type { TriageStatus } from "@/lib/triageStatus";
import {
  VENDOR_JUDGMENT,
  type VendorJudgmentCode,
} from "@/lib/vendorJudgment";
import {
  recordMailSkipLearn,
  resetMailSkipStreak,
  skipPendingFromMutedSender,
} from "@/lib/mailActionSkipMute";
import { createServiceClient } from "@/lib/supabase/admin";
import type { AskEngine } from "@/lib/askEngineTypes";
import { meteredAllowed, meteredBlockedReason } from "@/lib/meteredAi";

export type TriageActionResult =
  | { ok: true; message?: string }
  | { ok: false; error: string };

/** 閉じたときの既読は取りこぼし補完。本線は取込時（night/GHA triage・KURASHIFT import）。 */
const MARK_READ_STATUSES: TriageStatus[] = ["skipped", "sent", "done"];

function asPayload(raw: unknown): Record<string, unknown> {
  if (raw && typeof raw === "object" && !Array.isArray(raw)) {
    return { ...(raw as Record<string, unknown>) };
  }
  return {};
}

async function tryMarkTriageGmailRead(row: {
  gmail_message_id?: string | null;
  account?: string | null;
  payload?: Record<string, unknown>;
}): Promise<Record<string, unknown>> {
  const payload = asPayload(row.payload);
  const gid = String(row.gmail_message_id || "").trim();
  if (!gid) return payload;
  if (typeof payload.gmail_read_at === "string" && payload.gmail_read_at) {
    return payload;
  }
  try {
    const r = await markGmailReadViaEnv({
      messageId: gid,
      account: mailboxAccount(row),
    });
    if (r.ok) {
      payload.gmail_read_at = new Date().toISOString();
      delete payload.gmail_read_error;
      delete payload.gmail_read_pending;
    } else {
      payload.gmail_read_pending = true;
      if (r.error || r.skipped) {
        payload.gmail_read_error = String(r.error || r.skipped).slice(0, 200);
      }
    }
  } catch (e) {
    payload.gmail_read_pending = true;
    payload.gmail_read_error = (e instanceof Error ? e.message : String(e)).slice(
      0,
      200,
    );
  }
  return payload;
}

export type SetTriageStatusOpts = {
  /** snoozed 時に payload.snooze_until へ書く ISO */
  snoozeUntil?: string | null;
};

export async function setTriageStatus(
  id: string,
  next: TriageStatus,
  path: string,
  opts?: SetTriageStatusOpts,
): Promise<TriageActionResult & { prevStatus?: TriageStatus }> {
  const supabase = await createClient();
  const { data: row, error: fetchErr } = await supabase
    .from("triage_items")
    .select("status,payload,gmail_message_id,account,from_email,subject,kind")
    .eq("id", id)
    .maybeSingle();
  if (fetchErr) return { ok: false, error: fetchErr.message };
  if (!row) return { ok: false, error: "not found" };

  const prevStatus = (row.status || "pending") as TriageStatus;
  let payload = asPayload(row.payload);
  if (next === "snoozed" && opts?.snoozeUntil) {
    payload.snooze_until = opts.snoozeUntil;
  } else if (next === "pending" || next === "skipped" || next === "sent") {
    delete payload.snooze_until;
  }

  if (MARK_READ_STATUSES.includes(next)) {
    payload = await tryMarkTriageGmailRead({
      gmail_message_id: row.gmail_message_id,
      account: mailboxAccount(row),
      payload,
    });
  }

  // Slack と同系の見送り学習（activity は対象外）
  const kind = String(row.kind || "mail");
  if (next === "skipped" && prevStatus === "pending" && kind !== "activity") {
    const learn = await recordMailSkipLearn(
      String(row.from_email || ""),
      String(row.subject || ""),
    );
    payload.mail_skip_learn = learn;
    if (learn.muted) {
      await skipPendingFromMutedSender({
        fromEmail: String(row.from_email || ""),
        excludeId: id,
        source: "dashboard_mute",
      });
    }
  } else if (next === "sent" && kind !== "activity") {
    await resetMailSkipStreak(String(row.from_email || ""));
  }

  // 押した人のアカウント（ユーザーIDのみ）。取れなければ何も足さない
  payload = withActorId(payload, await currentActorId(supabase));

  const { error } = await supabase
    .from("triage_items")
    .update({
      status: next,
      payload,
      updated_at: new Date().toISOString(),
    })
    .eq("id", id);
  if (error) return { ok: false, error: error.message };
  revalidatePath(path);
  revalidatePath("/");
  revalidatePath("/partner");
  revalidatePath("/general");
  revalidatePath("/queue");
  revalidatePath("/archive");
  return { ok: true, prevStatus };
}

function judgmentNoteText(code: VendorJudgmentCode, vendorId: string): string {
  const meta = VENDOR_JUDGMENT[code];
  const day = new Date().toISOString().slice(0, 10);
  return `${day} ${meta.notePrefix}（Dashboard · ${vendorId}）`;
}

async function enqueueReVendorJudgment(payload: {
  vendor_id: string;
  judgment: VendorJudgmentCode;
  triage_id: string;
  note: string;
}): Promise<string | null> {
  const admin = createServiceClient();
  if (!admin) return "Mac ジョブキュー未設定（JARVIS_SUPABASE_SERVICE_ROLE_KEY）";
  const label = VENDOR_JUDGMENT[payload.judgment].label;
  const { error } = await admin.from("kurashift_jobs").insert({
    job_type: "re_vendor_judgment",
    title: `業者返信判断: ${payload.vendor_id} → ${label}`,
    payload,
    status: "queued",
    created_by: "jarvis-dashboard",
  });
  if (error) return error.message;
  return null;
}

/** 地場業者返信メールの判断（スキップではなく理由付きで閉じる） */
export async function applyVendorReplyJudgment(
  id: string,
  code: VendorJudgmentCode,
  path: string,
): Promise<TriageActionResult & { prevStatus?: TriageStatus; toast?: string }> {
  const meta = VENDOR_JUDGMENT[code];
  const supabase = await createClient();
  const { data: row, error: fetchErr } = await supabase
    .from("triage_items")
    .select("status,payload,gmail_message_id,account")
    .eq("id", id)
    .maybeSingle();
  if (fetchErr) return { ok: false, error: fetchErr.message };
  if (!row) return { ok: false, error: "not found" };

  const payload = asPayload(row.payload);
  if (!payload.re_vendor_reply) {
    return { ok: false, error: "not a vendor reply mail" };
  }
  const vendorId = String(payload.vendor_id || "").trim();
  if (!vendorId) {
    return { ok: false, error: "vendor_id missing in payload" };
  }

  const prevStatus = (row.status || "pending") as TriageStatus;
  payload.vendor_judgment = {
    code,
    label: meta.label,
    at: new Date().toISOString(),
    vendor_id: vendorId,
  };
  if (meta.status !== "snoozed") {
    delete payload.snooze_until;
  }

  if (MARK_READ_STATUSES.includes(meta.status)) {
    Object.assign(
      payload,
      await tryMarkTriageGmailRead({
        gmail_message_id: row.gmail_message_id,
        account: mailboxAccount(row),
        payload,
      }),
    );
  }

  const { error } = await supabase
    .from("triage_items")
    .update({
      status: meta.status,
      payload,
      updated_at: new Date().toISOString(),
    })
    .eq("id", id);
  if (error) return { ok: false, error: error.message };

  const jobErr = await enqueueReVendorJudgment({
    vendor_id: vendorId,
    judgment: code,
    triage_id: id,
    note: judgmentNoteText(code, vendorId),
  });

  revalidatePath(path);
  revalidatePath("/");
  revalidatePath("/partner");
  revalidatePath("/general");
  revalidatePath("/queue");
  revalidatePath("/archive");

  return {
    ok: true,
    prevStatus,
    toast: meta.toast,
    message: jobErr
      ? `${meta.toast}（YAML 反映キュー: ${jobErr}）`
      : meta.toast,
  };
}

/** 業者返信の判断を取り消し、未読に戻す */
export async function resetVendorReplyJudgment(
  id: string,
  path: string,
): Promise<TriageActionResult & { prevStatus?: TriageStatus }> {
  const supabase = await createClient();
  const { data: row, error: fetchErr } = await supabase
    .from("triage_items")
    .select("status,payload")
    .eq("id", id)
    .maybeSingle();
  if (fetchErr) return { ok: false, error: fetchErr.message };
  if (!row) return { ok: false, error: "not found" };

  const prevStatus = (row.status || "pending") as TriageStatus;
  const payload = asPayload(row.payload);
  delete payload.vendor_judgment;

  const { error } = await supabase
    .from("triage_items")
    .update({
      status: "pending",
      payload,
      updated_at: new Date().toISOString(),
    })
    .eq("id", id);
  if (error) return { ok: false, error: error.message };

  revalidatePath(path);
  revalidatePath("/");
  revalidatePath("/general");
  revalidatePath("/queue");
  return { ok: true, prevStatus };
}

/** snooze_until が過ぎた件を pending に戻す（キュー／ホーム用） */
export async function wakeDueSnoozes(): Promise<number> {
  const supabase = await createClient();
  const now = new Date().toISOString();
  const { data, error } = await supabase
    .from("triage_items")
    .select("id,payload")
    .eq("status", "snoozed")
    .limit(80);
  if (error || !data?.length) return 0;
  let n = 0;
  for (const row of data) {
    const pl = asPayload(row.payload);
    const until = typeof pl.snooze_until === "string" ? pl.snooze_until : "";
    if (!until || until > now) continue;
    delete pl.snooze_until;
    const { error: uErr } = await supabase
      .from("triage_items")
      .update({
        status: "pending",
        payload: pl,
        updated_at: new Date().toISOString(),
      })
      .eq("id", row.id);
    if (!uErr) n += 1;
  }
  if (n) {
    revalidatePath("/");
    revalidatePath("/partner");
    revalidatePath("/queue");
  }
  return n;
}

/** パートナー以外（general / openchat 等）の pending を一括スキップ。activity は除外。 */
export async function skipAllNonPartnerPending(
  path: string,
): Promise<TriageActionResult & { count?: number }> {
  const supabase = await createClient();
  const { data: targets, error: fetchErr } = await supabase
    .from("triage_items")
    .select("id,gmail_message_id,account,payload")
    .eq("status", "pending")
    .neq("lane", "partner")
    .neq("kind", "activity");
  if (fetchErr) return { ok: false, error: fetchErr.message };

  const now = new Date().toISOString();
  let count = 0;
  for (const row of targets || []) {
    const payload = await tryMarkTriageGmailRead({
      gmail_message_id: row.gmail_message_id,
      account: mailboxAccount(row),
      payload: asPayload(row.payload),
    });
    const { error } = await supabase
      .from("triage_items")
      .update({ status: "skipped", payload, updated_at: now })
      .eq("id", row.id);
    if (!error) count += 1;
  }

  revalidatePath(path);
  revalidatePath("/");
  revalidatePath("/general");
  revalidatePath("/partner");
  revalidatePath("/openchat");
  return {
    ok: true,
    count,
    message: count ? `${count} 件をスキップしました` : "スキップ対象の未読はありません",
  };
}

/**
 * ジャンル要約の「確認したよ」: kind=skim と、判断デスクに出さない自動のお知らせを skipped＋Gmail既読。
 * 人が判断するもの（lib/deskWorthy: 人が書いたメール・パートナー・支払いの失敗など）は残す。
 */
export async function ackOtherMailDigestSkim(
  path: string,
  itemIds: string[],
  genreId?: string,
): Promise<TriageActionResult & { count?: number }> {
  const ids = [...new Set(itemIds.map((x) => String(x || "").trim()).filter(Boolean))];
  if (!ids.length) {
    return { ok: false, error: "対象がありません" };
  }
  const supabase = await createClient();
  const { data: rows, error: fetchErr } = await supabase
    .from("triage_items")
    .select("id,kind,status,lane,subject,from_email,original_body,gmail_message_id,account,payload")
    .in("id", ids)
    .eq("status", "pending");
  if (fetchErr) return { ok: false, error: fetchErr.message };

  const now = new Date().toISOString();
  let count = 0;
  for (const row of rows || []) {
    // skim に加え、判断デスクに出さない自動のお知らせ（kind=mail）もまとめて片付けられる（2026-11-10）
    if ((row.kind || "mail") !== "skim" && deskWorthy(row)) continue;
    const payload = await tryMarkTriageGmailRead({
      gmail_message_id: row.gmail_message_id,
      account: mailboxAccount(row),
      payload: asPayload(row.payload),
    });
    payload.digest_acked_at = now;
    if (genreId) payload.digest_ack_genre = genreId;
    const { error } = await supabase
      .from("triage_items")
      .update({ status: "skipped", payload, updated_at: now })
      .eq("id", row.id);
    if (!error) count += 1;
  }

  revalidatePath(path);
  revalidatePath("/");
  revalidatePath("/general");
  return {
    ok: true,
    count,
    message:
      count > 0
        ? `${count} 件を確認済み（既読）にしました`
        : "まとめて片付けられる未読はありません（人が判断するものは個別に処置してください）",
  };
}

/** ジャンル要約について聞く（カードなし・一時回答） */
export async function askOtherMailDigestGenre(opts: {
  genreLabel: string;
  bullets: string[];
  question: string;
  engine?: AskEngine;
}): Promise<TriageActionResult & { answer?: string; via?: string }> {
  const q = (opts.question || "").trim();
  if (!q) return { ok: false, error: "質問が空です" };
  const { resolveAskReply } = await import("@/lib/askEngine");
  const prompt = [
    "あなたは Jarvis（秘書 AI）です。パートナー以外メールのジャンル要約について答えてください。",
    "捏造しない。短く要点から。次の一手があれば1〜3個。",
    "",
    `【ジャンル】${opts.genreLabel}`,
    "【要約メモ】",
    ...(opts.bullets || []).slice(0, 8).map((b) => `- ${b}`),
    "",
    `【質問】${q}`,
  ].join("\n");
  const supabase = await createClient();
  const { data: auth } = await supabase.auth.getUser();
  const r = await resolveAskReply({
    engine: opts.engine || "auto",
    prompt,
    cacheScope: auth.user
      ? `${auth.user.id}:other-mail:${opts.genreLabel}`
      : undefined,
  });
  if (!r.ok) {
    return {
      ok: false,
      error: r.error || "聞くに失敗しました",
    };
  }
  return {
    ok: true,
    answer: r.text,
    via: r.via,
    message: r.fallbackNotices?.length
      ? r.fallbackNotices.join(" / ")
      : undefined,
  };
}

export async function saveTriageDraft(
  id: string,
  draftText: string,
  path: string,
): Promise<TriageActionResult> {
  const supabase = await createClient();
  const { data: row, error: fetchErr } = await supabase
    .from("triage_items")
    .select("payload")
    .eq("id", id)
    .maybeSingle();
  if (fetchErr) return { ok: false, error: fetchErr.message };
  const payload = asPayload(row?.payload);
  payload.web_draft_saved_at = new Date().toISOString();
  const { error } = await supabase
    .from("triage_items")
    .update({
      draft_text: draftText,
      payload,
      updated_at: new Date().toISOString(),
    })
    .eq("id", id);
  if (error) return { ok: false, error: error.message };
  revalidatePath(path);
  revalidatePath("/");
  return { ok: true };
}

function revisePrompt(instruction: string, currentDraft: string): string {
  return [
    "あなたはビジネス日本語のメール下書き校正アシスタントです。",
    "意味は変えず、指示に従って返信下書きを書き直してください。",
    "出力は本文のみ（挨拶から結びまで）。前置きやコードフェンスは付けない。",
    "",
    "【見直し指示】",
    instruction.trim() || "（丁寧に整えて）",
    "",
    "【現在の下書き】",
    currentDraft,
  ].join("\n");
}

export type ReviseEngine = "gemini" | "cursor";

export type CursorReviseState = {
  status: "queued" | "running" | "done" | "error";
  instruction?: string;
  draft?: string;
  requested_at?: string;
  started_at?: string;
  finished_at?: string;
  error?: string;
  /** cloud = Cloud Agent 成功 / mac_fallback = Mac Worker */
  via?: "cloud" | "mac_fallback";
  fallback_reason?: string;
  cloud_agent_id?: string;
  cloud_run_id?: string;
};

export async function reviseTriageDraftWithGemini(
  id: string,
  instruction: string,
  currentDraft: string,
  path: string,
): Promise<TriageActionResult & { draft?: string }> {
  // 2026-11-13: 従量課金の Gemini API はやめ、Mac の定額 AI（Codex → Cursor → Claude）で作る。
  const prompt = revisePrompt(instruction, currentDraft);
  const { flatAiGenerate, PROVIDER_LABEL } = await import("@/lib/flatAi");
  const r = await flatAiGenerate(prompt, { purpose: "triage_revise" });
  if (!r.ok) return { ok: false, error: r.error };
  const draft = r.text.trim();
  const save = await saveTriageDraft(id, draft, path);
  if (!save.ok) return save;
  return { ok: true, draft, message: `下書きを更新しました（${PROVIDER_LABEL[r.provider] || "定額AI"}）` };
}

async function enqueueMacCursorRevise(args: {
  id: string;
  path: string;
  body: string;
  instr: string;
  payload: Record<string, unknown>;
  fallbackReason: string;
}): Promise<TriageActionResult & { queued?: boolean }> {
  const supabase = await createClient();
  const next = { ...args.payload };
  next.cursor_revise = {
    status: "queued",
    instruction: args.instr,
    draft: args.body,
    requested_at: new Date().toISOString(),
    via: "mac_fallback",
    fallback_reason: args.fallbackReason.slice(0, 300),
  } satisfies CursorReviseState;
  next.web_draft_saved_at = new Date().toISOString();

  const { error } = await supabase
    .from("triage_items")
    .update({
      draft_text: args.body,
      payload: next,
      updated_at: new Date().toISOString(),
    })
    .eq("id", args.id);
  if (error) return { ok: false, error: error.message };

  revalidatePath(args.path);
  revalidatePath("/");
  revalidatePath("/partner");
  return {
    ok: true,
    queued: true,
    message: `Jarvis Cloud が使えなかったため、Mac のローカル Cursor へ移ります（${args.fallbackReason.slice(0, 80)}）`,
  };
}

/**
 * Cursor Agent 見直し: Cloud 本線 → 失敗時 Mac Worker キュー。
 */
export async function reviseTriageDraftWithCursor(
  id: string,
  instruction: string,
  currentDraft: string,
  path: string,
): Promise<TriageActionResult & { draft?: string; queued?: boolean }> {
  const body = currentDraft.trim();
  if (!body) return { ok: false, error: "下書きが空です" };

  const instr = instruction.trim() || "（丁寧に整えて）";
  const supabase = await createClient();
  const { data: row, error: fetchErr } = await supabase
    .from("triage_items")
    .select("payload")
    .eq("id", id)
    .maybeSingle();
  if (fetchErr) return { ok: false, error: fetchErr.message };

  const payload = asPayload(row?.payload);
  const prev = payload.cursor_revise as CursorReviseState | undefined;
  if (prev?.status === "queued" || prev?.status === "running") {
    return {
      ok: true,
      queued: true,
      message: "Cursor Agent 見直しは処理中です。完了までお待ちください。",
    };
  }

  const cloudOk = meteredAllowed("cursor_cloud");
  const apiKey = cloudOk ? (process.env.CURSOR_API_KEY || "").trim() : "";
  if (apiKey) {
    const { reviseDraftWithCloudAgent } = await import("@/lib/cursor/cloudRevise");
    const cloud = await reviseDraftWithCloudAgent({
      apiKey,
      instruction: instr,
      draft: body,
      repoUrl: (process.env.CURSOR_CLOUD_REPO_URL || "").trim() || undefined,
      timeoutMs: 75_000,
    });
    if (cloud.ok) {
      const nextPayload = asPayload(payload);
      nextPayload.draft_cursor = cloud.draft;
      nextPayload.web_draft_saved_at = new Date().toISOString();
      nextPayload.cursor_revise = {
        status: "done",
        instruction: instr,
        requested_at: new Date().toISOString(),
        finished_at: new Date().toISOString(),
        via: "cloud",
        cloud_agent_id: cloud.agentId,
        cloud_run_id: cloud.runId,
      } satisfies CursorReviseState;
      const { error } = await supabase
        .from("triage_items")
        .update({
          draft_text: cloud.draft,
          payload: nextPayload,
          updated_at: new Date().toISOString(),
        })
        .eq("id", id);
      if (error) return { ok: false, error: error.message };
      revalidatePath(path);
      revalidatePath("/");
      revalidatePath("/partner");
      return {
        ok: true,
        draft: cloud.draft,
        message: "下書きを更新しました（Jarvis Cloud）",
      };
    }
    return enqueueMacCursorRevise({
      id,
      path,
      body,
      instr,
      payload,
      fallbackReason: cloud.error,
    });
  }

  return enqueueMacCursorRevise({
    id,
    path,
    body,
    instr,
    payload,
    fallbackReason: cloudOk ? "CURSOR_API_KEY 未設定" : meteredBlockedReason("cursor_cloud"),
  });
}

export async function reviseTriageDraft(
  id: string,
  instruction: string,
  currentDraft: string,
  path: string,
  engine: ReviseEngine,
): Promise<TriageActionResult & { draft?: string; queued?: boolean }> {
  if (engine === "cursor") {
    return reviseTriageDraftWithCursor(id, instruction, currentDraft, path);
  }
  return reviseTriageDraftWithGemini(id, instruction, currentDraft, path);
}

export async function getCursorReviseStatus(
  id: string,
): Promise<
  TriageActionResult & {
    revise?: CursorReviseState | null;
    draft?: string;
  }
> {
  const supabase = await createClient();
  const { data: row, error } = await supabase
    .from("triage_items")
    .select("payload, draft_text")
    .eq("id", id)
    .maybeSingle();
  if (error) return { ok: false, error: error.message };
  const payload = asPayload(row?.payload);
  const revise =
    payload.cursor_revise && typeof payload.cursor_revise === "object"
      ? (payload.cursor_revise as CursorReviseState)
      : null;
  return {
    ok: true,
    revise,
    draft: String(row?.draft_text || ""),
  };
}

/**
 * 画面でプレビュー確認したあとの実送信。
 * @param confirmed 必ず true（UI 確認済み）でないと送らない
 */
export async function sendTriageAfterConfirm(
  id: string,
  draftText: string,
  path: string,
  confirmed: boolean,
  toOverride?: string,
): Promise<TriageActionResult & { from?: string }> {
  if (confirmed !== true) {
    return { ok: false, error: "送信確認が必要です" };
  }
  const body = draftText.trim();
  if (!body) return { ok: false, error: "下書きが空です" };

  const supabase = await createClient();
  const { data: it, error: fetchErr } = await supabase
    .from("triage_items")
    .select("*")
    .eq("id", id)
    .maybeSingle();
  if (fetchErr) return { ok: false, error: fetchErr.message };
  if (!it) return { ok: false, error: "対象が見つかりません" };
  if (it.status === "sent") return { ok: false, error: "すでに送信済みです" };

  const account = String(it.account || "admin").trim() || "admin";
  if (!gmailSendConfigured(account)) {
    return {
      ok: false,
      error:
        `サーバーに Gmail 送信用シークレットがありません（account=${account}）。` +
        "ローカル Cursor / yoritoori_send で送るか、Vercel に GMAIL_*_TOKEN_B64 を設定してください。",
    };
  }

  const { resolvePartnerToEmail } = await import("@/lib/partnerContacts");
  const override = String(toOverride || "").trim();
  const resolved = resolvePartnerToEmail({
    fromEmail: override || it.from_email,
    partner: it.partner,
    folder: it.folder,
    payload: asPayload(it.payload),
  });
  const to = override || resolved.to;
  if (!to) {
    return {
      ok: false,
      error:
        "宛先が未設定です。連絡先一覧にメールが無いか、チャットで宛先を指定してください（従来どおり yoritoori でも可）。",
    };
  }
  let subject = String(it.subject || "").trim() || "（件名なし）";
  if (!/^re:/i.test(subject)) subject = `Re: ${subject}`;

  const ledger = createServiceClient();
  if (!ledger) return { ok: false, error: "ほかで送っていないか確かめられないため、送っていません" };

  try {
    const r = await sendDirectOnce(ledger, it, {
      to,
      account,
      via: "dashboard_mail",
      send: (mark) => sendGmailViaEnv({ to, subject, body, threadId: threadIdForSend(it, account), account, mark }),
    });
    if (!r.ok) return { ok: false, error: r.message };
    const sent = r.sent;
    let payload = asPayload(it.payload);
    payload.sent_at = new Date().toISOString();
    payload.send_evidence = r.evidence;
    payload.gmail_sent_id = sent.id;
    payload.gmail_sent_thread_id = sent.threadId || it.gmail_thread_id;
    payload.gmail_sent_from = sent.from;
    payload.gmail_sent_account = sent.account;
    delete payload.last_send_error;
    payload.yoritoori_appended = false;
    payload.web_draft_saved_at = new Date().toISOString();
    payload.sent_to = to;
    payload.to_source = resolved.source;
    if (payload.re_vendor_reply) {
      payload.vendor_reply_sent_at = new Date().toISOString();
    }
    payload = await tryMarkTriageGmailRead({
      gmail_message_id: it.gmail_message_id,
      account: mailboxAccount(it),
      payload,
    });

    payload = withActorId(payload, await currentActorId(supabase));

    const { error } = await supabase
      .from("triage_items")
      .update({
        status: "sent",
        draft_text: body,
        from_email: it.from_email || to,
        payload,
        updated_at: new Date().toISOString(),
      })
      .eq("id", id);
    if (error) return { ok: false, error: `${SENT_BUT_NOT_SAVED}（${error.message}）` };

    revalidatePath(path);
    revalidatePath("/");
    revalidatePath("/partner");
    revalidatePath("/general");
    return {
      ok: true,
      from: sent.from,
      message: payload.re_vendor_reply
        ? "送信しました。業者リスト反映は Mac の vendor_catchup が行います。"
        : "送信しました。OneDrive のやり取り追記は Mac 同期後に反映されます。",
    };
  } catch (e) {
    const errMsg = e instanceof Error ? e.message : String(e);
    try {
      const payload = asPayload(it.payload);
      payload.last_send_error = errMsg;
      payload.last_send_error_at = new Date().toISOString();
      if (e instanceof BlockedRecipientError) payload.needs_review = true;
      await supabase
        .from("triage_items")
        .update({
          payload,
          updated_at: new Date().toISOString(),
        })
        .eq("id", id);
    } catch {
      /* ignore */
    }
    return {
      ok: false,
      error: errMsg,
    };
  }
}

export async function gmailSendReady(): Promise<boolean> {
  return gmailSendConfigured();
}

export type MailJaResult = {
  bodyJa?: string;
  subjectJa?: string;
  draftJa?: string;
};

/** 英語本文／下書きがあれば和訳を payload に保存して返す */
export async function ensureMailJa(
  id: string,
  path?: string,
): Promise<TriageActionResult & MailJaResult> {
  const supabase = await createClient();
  const { data: it, error } = await supabase
    .from("triage_items")
    .select("subject,original_body,draft_text,payload")
    .eq("id", id)
    .maybeSingle();
  if (error) return { ok: false, error: error.message };
  if (!it) return { ok: false, error: "not found" };

  const { looksEnglish } = await import("@/lib/mailLanguage");
  const payload = asPayload(it.payload);
  const body = String(it.original_body || "");
  const subject = String(it.subject || "");
  const draft = String(it.draft_text || "");
  let bodyJa = String(payload.body_ja || "");
  let subjectJa = String(payload.subject_ja || "");
  let draftJa = String(payload.draft_ja || "");
  const needBody = looksEnglish(body) && !bodyJa;
  const needSubject = looksEnglish(subject) && !subjectJa;
  const needDraft = looksEnglish(draft) && !draftJa;
  if (!needBody && !needSubject && !needDraft) {
    return { ok: true, bodyJa, subjectJa, draftJa };
  }

  const { geminiReply } = await import("@/lib/geminiReply");
  // 画面表示を止めないよう待つのは短く。Mac が訳し終われば次に開いたとき出る。
  const r = await geminiReply(
    [
      "次の英語メールを日本語に翻訳してください。意味は変えず、JSONだけ返す。",
      '形式: {"subject_ja":"","body_ja":"","draft_ja":""}',
      "不要なキーは空文字。前置き・コードフェンス禁止。",
      needSubject ? `【件名】\n${subject.slice(0, 300)}` : "",
      needBody ? `【本文】\n${body.slice(0, 6000)}` : "",
      needDraft ? `【下書き】\n${draft.slice(0, 2500)}` : "",
    ]
      .filter(Boolean)
      .join("\n\n"),
    { waitMs: 8_000, purpose: "mail_ja" },
  );
  if (!r.ok) {
    return { ok: false, error: r.error, bodyJa, subjectJa, draftJa };
  }
  let parsed: Record<string, string> = {};
  try {
    const raw = r.text.trim().replace(/^```(?:json)?\s*|\s*```$/g, "");
    parsed = JSON.parse(raw) as Record<string, string>;
  } catch {
    if (needBody) parsed.body_ja = r.text.trim();
  }
  if (needSubject) {
    subjectJa = String(parsed.subject_ja || "").trim() || subjectJa;
    if (subjectJa) payload.subject_ja = subjectJa;
  }
  if (needBody) {
    bodyJa = String(parsed.body_ja || "").trim() || r.text.trim();
    if (bodyJa) payload.body_ja = bodyJa;
  }
  if (needDraft) {
    draftJa = String(parsed.draft_ja || "").trim();
    if (draftJa) payload.draft_ja = draftJa;
  }
  payload.body_ja_at = new Date().toISOString();
  const { error: uErr } = await supabase
    .from("triage_items")
    .update({ payload, updated_at: new Date().toISOString() })
    .eq("id", id);
  if (uErr) return { ok: false, error: uErr.message };
  if (path) revalidatePath(path);
  return { ok: true, bodyJa, subjectJa, draftJa };
}

function mailTaskPrompt(opts: {
  id: string;
  subject: string;
  from: string;
  body: string;
  draft: string;
  instruction: string;
}): string {
  return [
    "【ローカル／Cloud Cursor 用】Jarvis ダッシュボードのメールから作業依頼",
    `triage_id: ${opts.id}`,
    `件名: ${opts.subject || "（なし）"}`,
    `From: ${opts.from || "—"}`,
    "",
    "【本文（和訳優先）】",
    opts.body.slice(0, 5000) || "（本文なし）",
    "",
    opts.draft ? `【いまの返信下書き】\n${opts.draft.slice(0, 1500)}` : "",
    "",
    "【ユーザー指示】",
    opts.instruction.trim() || "このメールの指示どおり作業してください。",
    "",
    "返信メールは送らない。リポや手元ファイルで作業してよい。結果は短く日本語で返す。",
  ]
    .filter((x) => x !== "")
    .join("\n");
}

export type MailTaskState = {
  status: "launched" | "error";
  prompt?: string;
  url?: string;
  agent_id?: string;
  run_id?: string;
  requested_at?: string;
  error?: string;
};

export async function launchMailCloudTask(
  id: string,
  instruction: string,
  path: string,
): Promise<
  TriageActionResult & { url?: string; localPrompt?: string }
> {
  const supabase = await createClient();
  const { data: it, error } = await supabase
    .from("triage_items")
    .select("subject,from_email,original_body,draft_text,payload")
    .eq("id", id)
    .maybeSingle();
  if (error) return { ok: false, error: error.message };
  if (!it) return { ok: false, error: "not found" };
  const payload = asPayload(it.payload);
  const body = String(payload.body_ja || it.original_body || "");
  const prompt = mailTaskPrompt({
    id,
    subject: String(payload.subject_ja || it.subject || ""),
    from: String(it.from_email || ""),
    body,
    draft: String(it.draft_text || ""),
    instruction,
  });
  if (!meteredAllowed("cursor_cloud")) {
    return {
      ok: false,
      error: `${meteredBlockedReason("cursor_cloud")}。Mac ワーカーかローカルコピーを使ってください。`,
      localPrompt: prompt,
    };
  }
  const apiKey = (process.env.CURSOR_API_KEY || "").trim();
  if (!apiKey) {
    return {
      ok: false,
      error: "CURSOR_API_KEY 未設定。Mac ワーカーかローカルコピーを使ってください。",
      localPrompt: prompt,
    };
  }
  const { launchCloudAgentPrompt } = await import("@/lib/cursor/cloudAgent");
  const launched = await launchCloudAgentPrompt({
    apiKey,
    prompt,
    name: "jarvis-mail-task",
    repoUrl: (process.env.CURSOR_CLOUD_REPO_URL || "").trim() || undefined,
    mode: "agent",
  });
  if (!launched.ok) {
    return { ok: false, error: launched.error, localPrompt: prompt };
  }
  payload.mail_task = {
    status: "launched",
    prompt,
    url: launched.url,
    agent_id: launched.agentId,
    run_id: launched.runId,
    requested_at: new Date().toISOString(),
  } satisfies MailTaskState;
  const { error: uErr } = await supabase
    .from("triage_items")
    .update({ payload, updated_at: new Date().toISOString() })
    .eq("id", id);
  if (uErr) return { ok: false, error: uErr.message };
  revalidatePath(path);
  revalidatePath("/");
  return {
    ok: true,
    url: launched.url,
    localPrompt: prompt,
    message: "Cloud Agent を起動しました",
  };
}

export async function enqueueMailCursorAsk(
  id: string,
  instruction: string,
  path: string,
  extraNote?: string,
): Promise<TriageActionResult & { queued?: boolean; localPrompt?: string }> {
  const supabase = await createClient();
  const { data: it, error } = await supabase
    .from("triage_items")
    .select("subject,from_email,original_body,draft_text,payload")
    .eq("id", id)
    .maybeSingle();
  if (error) return { ok: false, error: error.message };
  if (!it) return { ok: false, error: "not found" };
  const payload = asPayload(it.payload);
  const prev = payload.cursor_ask as CursorAskState | undefined;
  if (prev?.status === "queued" || prev?.status === "running") {
    return {
      ok: true,
      queued: true,
      message: "Mac への依頼は処理中です",
    };
  }
  const instr = [instruction.trim(), extraNote?.trim()]
    .filter(Boolean)
    .join("\n");
  const prompt = mailTaskPrompt({
    id,
    subject: String(payload.subject_ja || it.subject || ""),
    from: String(it.from_email || ""),
    body: String(payload.body_ja || it.original_body || ""),
    draft: String(it.draft_text || ""),
    instruction: instr,
  });
  const cursorAsk: CursorAskState = {
    status: "queued",
    prompt,
    question: instr,
    requested_at: new Date().toISOString(),
    via: "local_worker",
  };
  payload.cursor_ask = cursorAsk;
  const { error: uErr } = await supabase
    .from("triage_items")
    .update({ payload, updated_at: new Date().toISOString() })
    .eq("id", id);
  if (uErr) return { ok: false, error: uErr.message };
  revalidatePath(path);
  return {
    ok: true,
    queued: true,
    localPrompt: prompt,
    message: "Mac のローカル Cursor に依頼しました（起動後に返答が付きます）",
  };
}

export async function getMailCursorAskStatus(
  id: string,
): Promise<
  TriageActionResult & {
    ask?: CursorAskState | null;
    mailTask?: MailTaskState | null;
  }
> {
  const supabase = await createClient();
  const { data, error } = await supabase
    .from("triage_items")
    .select("payload")
    .eq("id", id)
    .maybeSingle();
  if (error) return { ok: false, error: error.message };
  const payload = asPayload(data?.payload);
  const ask =
    payload.cursor_ask && typeof payload.cursor_ask === "object"
      ? (payload.cursor_ask as CursorAskState)
      : null;
  const mailTask =
    payload.mail_task && typeof payload.mail_task === "object"
      ? (payload.mail_task as MailTaskState)
      : null;
  return { ok: true, ask, mailTask };
}
