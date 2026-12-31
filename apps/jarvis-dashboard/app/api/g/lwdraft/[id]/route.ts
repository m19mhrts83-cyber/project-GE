import { NextResponse, type NextRequest } from "next/server";
import {
  applyMailActionSlack,
  createReplyGmailDraft,
  dashboardBase,
  fetchMailActionTriage,
  isMailActionTriageId,
  maOpSigOk,
  saveMailActionDraft,
} from "@/lib/mailActionSlackAction";
import { composeDraft, proofreadDraft, reviseDraft } from "@/lib/mailDraftCheck";
import { createServiceClient } from "@/lib/supabase/admin";
import { retrieveYoritooriForAsk } from "@/lib/onedrive/retrieveYoritoori";
import { commHistoryForReply, loadChatworkRooms } from "@/lib/commHistoryServer";
import { guessRoom, isChatworkRow } from "@/lib/chatworkSend";
import { senderStatuses } from "@/lib/gmail/senderStatus";
import { pickDefaultSender } from "@/lib/gmail/senderAccounts";
import { isApprovalId } from "@/lib/sendApproval";
import { createApprovalFromDesk, liveApproval, sentApproval } from "@/lib/sendApprovalMail";
import { mailDecisionAllowed } from "@/lib/maFullTextView";

export const runtime = "nodejs";
// Mac の定額 AI を最大 55 秒待つ
export const maxDuration = 90;

/**
 * 判断デスク（loopware）の返信欄から呼ぶ（サーバ間・JSON・ログイン不要・HMAC `ma:{id}:lwdraft`）。
 *   op=compose   届いたメール＋最近のやり取り（台帳。無ければ md 末尾）＋松野さんの指示（声）から下書きを作る
 *   op=proofread 誤字脱字だけ直す（指示不要）
 *   op=revise    指示どおり書き直す
 *   op=context   最近のやり取り（台帳。無ければ md 末尾）を読むだけ（AI は使わない）
 *   op=status    Mac の定額 AI の係が動いているか（最後の生存報告から何秒か）。AI は使わない
 *   op=senders   送信元（estate/admin/m19m）ごとに送れるか・既定（基本 estate）。Gmail の getProfile だけ
 *   op=gmail_draft 選んだ送信元の Gmail に下書きを保存するだけ（送らない）。draft=本文・to・account
 *   op=approval  この文で送信の承認の新しい版を作り、承認ページの URL を返す（送らない・アイテム835）
 *   op=approval_sent 承認の道で送り終わった後の片付け（Mac の send_approval.py から）。台帳が sent の時だけ効く
 * engine は受けても使わない（2026-12-13 従量課金の Gemini を外した。いつも Mac の定額 AI）。
 * 作った下書きは triage_items.draft_text に保存（Slack の返信モーダルと同じ置き場所）。
 * AI は従量課金を使わず、Mac の定額 AI（lib/flatAi.ts）に頼む。
 */

type Body = {
  s?: string;
  op?: string;
  draft?: string;
  instruction?: string;
  engine?: string;
  to?: string;
  account?: string;
  /** 呼び出し元（loopware の currentActor）。gmail_draft で bot を止める */
  actor?: string;
  /** approval_sent: 送信の承認の id */
  approval?: string;
};

/** Mac の係（scripts/jarvis_flat_ai_worker.py）は 60 秒ごとに sync_meta へ生存報告する */
const HEARTBEAT_KEY = "flat_ai_worker_at";

const PENDING_RE = /作成中/;

function out(json: Record<string, unknown>, status = 200) {
  return NextResponse.json(json, { status, headers: { "cache-control": "private, no-store" } });
}

export async function POST(request: NextRequest, ctx: { params: Promise<{ id: string }> }) {
  const { id: raw } = await ctx.params;
  const id = decodeURIComponent(raw || "").trim();
  if (!id || !isMailActionTriageId(id)) return out({ ok: false, message: "triage_id が不正です" }, 400);
  let b: Body;
  try {
    b = (await request.json()) as Body;
  } catch {
    return out({ ok: false, message: "bad json" }, 400);
  }
  if (!maOpSigOk(id, "lwdraft", b.s)) return out({ ok: false, message: "署名が無効です" }, 401);

  const row = await fetchMailActionTriage(id);
  if (!row) return out({ ok: false, message: "対象のメールが見つかりません" }, 404);
  const op = String(b.op || "");
  const draft = String(b.draft || "").slice(0, 12000);
  const instruction = String(b.instruction || "").trim().slice(0, 2000);

  // 背景は台帳（comm_items：チャネル横断の直近やり取り＋自分の過去の文面）を先に使い、
  // 台帳で相手が見つからない・空のときだけ OneDrive のやり取り md 末尾に切り替える。
  const history = async () => {
    const db = await commHistoryForReply({
      folder: row.folder,
      partner: row.partner,
      email: row.from_email,
    }).catch(() => null);
    if (db?.ok && db.promptBlock) return db;
    return mdHistory();
  };
  const mdHistory = async () =>
    retrieveYoritooriForAsk({
      lane: row.lane,
      title: row.subject,
      summary: row.summary,
      payload: { ...(row.payload || {}), partner: row.partner, folder: row.folder },
    }).catch(() => null);

  if (op === "status") {
    let ageSec: number | null = null;
    try {
      const sb = createServiceClient();
      const { data } = sb
        ? await sb.from("sync_meta").select("value,updated_at").eq("key", HEARTBEAT_KEY).maybeSingle()
        : { data: null };
      const t = Date.parse(String(data?.updated_at || String(data?.value || "").split(" ")[0] || ""));
      if (Number.isFinite(t)) ageSec = Math.max(0, Math.round((Date.now() - t) / 1000));
    } catch {
      ageSec = null;
    }
    return out({ ok: true, macAgeSec: ageSec, macAlive: ageSec !== null && ageSec < 180, gemini: false });
  }

  if (op === "senders") {
    // メールの返信だけ。Chatwork 等は送信元を選ばない
    const senders = await senderStatuses().catch(() => []);
    return out({ ok: true, senders, defaultSender: pickDefaultSender(senders), mailbox: row.account || "" });
  }

  if (op === "gmail_draft") {
    // ボットの入口からは作らせない（loopware 側の botForbidden と二重の守り。/api/g/ma と同じ考え）
    // actor が無い呼び出しも作らない（守りを外さない）
    const actor = String(b.actor || "");
    if (!actor || actor === "bot") {
      return out({ ok: false, message: "ボット用の入り口では、この操作はできません。", code: "bot_forbidden" }, 403);
    }
    const r = await createReplyGmailDraft(id, {
      body: draft,
      to: String(b.to || "").trim() || undefined,
      account: String(b.account || "").trim() || undefined,
    });
    return out(r, r.ok ? 200 : 409);
  }

  if (op === "approval") {
    const actor = String(b.actor || "");
    if (!actor || actor === "bot") {
      return out({ ok: false, message: "ボット用の入り口では、この操作はできません。", code: "bot_forbidden" }, 403);
    }
    if (!mailDecisionAllowed(row)) return out({ ok: false, message: "原文未確認。再取得するまで判断できません。" }, 409);
    // draft は 12000 字で切ってある。切れた文を版にしない
    if (String(b.draft || "") !== draft) return out({ ok: false, message: "本文が長すぎます（12000字まで）。版は作っていません" }, 409);
    const sb = createServiceClient();
    if (!sb) return out({ ok: false, message: "保存先（Supabase）の設定が未設定です" }, 503);
    const r = await createApprovalFromDesk(
      sb,
      row,
      { body: draft, to: String(b.to || "").trim() || undefined, account: String(b.account || "").trim() || undefined },
      { base: dashboardBase(), senders: () => senderStatuses() },
    );
    return out(r, r.ok ? 200 : 409);
  }

  if (op === "approval_sent") {
    const sb = createServiceClient();
    const aid = String(b.approval || "");
    const done = sb && isApprovalId(aid) ? await sentApproval(sb, aid, id) : null;
    if (!done) return out({ ok: false, message: "送り終わった承認が見つかりません" }, 409);
    if (String(row.status || "") === "sent") return out({ ok: true, message: "すでに送信済みです" });
    const r = await applyMailActionSlack(id, "reply", {
      body: done.body,
      to: done.mail.to.join(", "),
      account: done.mail.from_account,
      source: "send_approval",
      alreadySent: done.evidence,
    });
    return out({ ok: r.ok, message: r.message }, r.ok ? 200 : 409);
  }

  if (op === "context") {
    const db = createServiceClient();
    const approval = db ? await liveApproval(db, id, dashboardBase()).catch(() => null) : null;
    // Chatwork の返信待ちなら、送り先に選べる登録ルームと推定ルームも返す（判断デスクの送信先の選択肢）
    const chatwork = isChatworkRow(row)
      ? await loadChatworkRooms(row.folder).then((rooms) => ({
          rooms,
          guess: guessRoom(rooms, String((row.payload || {}).channel_raw || ""))?.id || "",
        }))
      : null;
    const h = await history();
    if (!h || !h.ok || !h.promptBlock) return out({ ok: true, log: null, chatwork, approval, message: h?.notice || "" });
    // 台帳の背景は最大 6000 字に整えてあるのでそのまま見せる。md は末尾 3500 字だけ
    const max = String(h.path || "").startsWith("台帳") ? 6000 : 3500;
    const tail = h.promptBlock.length > max ? `…\n${h.promptBlock.slice(-max)}` : h.promptBlock;
    return out({ ok: true, log: { folder: h.path || "", notice: h.notice, tail }, chatwork, approval });
  }

  if (String(row.status || "") === "sent") return out({ ok: false, message: "すでに送信済みです" }, 409);

  let r;
  let notice = "";
  if (op === "compose") {
    const h = await history();
    r = await composeDraft({
      who: String(row.partner || row.from_email || "相手"),
      subject: String(row.subject || ""),
      inbound: String(row.original_body || ""),
      history: h?.ok ? h.promptBlock : "",
      instruction,
    });
    notice = h?.ok && h.chars ? "これまでのやり取りを踏まえた下書きです" : "届いたメールから作った下書きです（やり取り履歴なし）";
  } else if (op === "proofread") {
    r = await proofreadDraft(draft);
  } else if (op === "revise") {
    r = await reviseDraft(draft, instruction);
  } else {
    return out({ ok: false, message: "op が不正です" }, 400);
  }

  if (!r.ok) {
    const pending = PENDING_RE.test(r.error);
    return out({ ok: false, pending, message: r.error }, pending ? 200 : 502);
  }
  await saveMailActionDraft(id, r.text, `loopware_${op}`).catch(() => undefined);
  return out({ ok: true, text: r.text, changes: r.changes, message: notice, engine: "flat" });
}

export async function HEAD() {
  return new NextResponse(null, { status: 200 });
}
