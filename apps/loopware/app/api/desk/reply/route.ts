import { NextResponse } from "next/server";
import { botForbidden } from "@/lib/actor";
import { serviceClient } from "@/lib/supabase";
import { writeDecision } from "@/lib/ownerDecisionLog";
import { draftViaDashboard, loadPastReplies, sendViaDashboard, type DraftOp } from "@/lib/desk";
import { deskDecisionAllowed, isDeskItemId } from "@/lib/deskCore";

export const runtime = "nodejs";
export const dynamic = "force-dynamic";
// 下書き作成は Mac の定額 AI を待つ（Jarvis 側で最大 55 秒）
export const maxDuration = 90;

/**
 * 判断デスクの返信欄（2026-11-17）。
 * GET  ?item=<id>  → この相手に過去に送った返信と、やり取り md の末尾（AI は使わない）
 * POST { itemId, op: compose|proofread|revise|send|status|senders|gmail_draft|approval, draft?, instruction?, engine?, to?, account?, openedAt?, assist? }
 *   engine は受けても使わない（2026-12-13 従量課金の Gemini を外した。下書きは Mac の定額 AI だけ）
 */
export async function GET(req: Request) {
  const id = new URL(req.url).searchParams.get("item") || "";
  if (!isDeskItemId(id)) return NextResponse.json({ ok: false, error: "item が不正です" }, { status: 400 });
  const sb = serviceClient();
  const [past, ctx] = await Promise.all([
    sb ? loadPastReplies(sb, id).catch(() => []) : Promise.resolve([]),
    draftViaDashboard(id, "context", {}).catch(() => null),
  ]);
  return NextResponse.json(
    {
      ok: true,
      past,
      log: ctx?.ok ? ctx.log || null : null,
      logNotice: ctx?.message || ctx?.log?.notice || "",
      chatwork: ctx?.ok ? ctx.chatwork || null : null,
      approval: ctx?.ok ? ctx.approval || null : null,
    },
    { headers: { "cache-control": "private, no-store" } },
  );
}

type Body = {
  itemId?: string;
  op?: string;
  draft?: string;
  instruction?: string;
  to?: string;
  account?: string;
  /** Chatwork の送り先ルーム */
  room?: string;
  openedAt?: number;
  assist?: { proofread?: number; revise?: number };
  subject?: string;
  input?: "voice" | "text";
  engine?: string;
  /** 指示1回ごとの鍵（作成中の再試行でもコメントは1行だけ） */
  idemKey?: string;
};

export async function POST(req: Request) {
  let b: Body;
  try {
    b = (await req.json()) as Body;
  } catch {
    return NextResponse.json({ ok: false, message: "bad json" }, { status: 400 });
  }
  const id = String(b.itemId || "");
  if (!isDeskItemId(id)) return NextResponse.json({ ok: false, message: "itemId が不正です" }, { status: 400 });
  const op = String(b.op || "");

  if (["compose", "proofread", "revise", "send", "gmail_draft", "approval"].includes(op)) {
    const sb = serviceClient();
    if (!sb) return NextResponse.json({ ok: false, message: "原文未確認。原文を取得できません。" }, { status: 503 });
    const { data, error } = await sb.from("triage_items").select("id,original_body,payload").eq("id", id).maybeSingle();
    if (error || !data || !deskDecisionAllowed(data)) {
      return NextResponse.json({ ok: false, message: "原文未確認。全文を確認するまで返信できません。" }, { status: 409 });
    }
  }

  if (op === "send") {
    const blocked = await botForbidden(req);
    if (blocked) return blocked;
    const body = String(b.draft || "").trim();
    if (!body) return NextResponse.json({ ok: false, message: "本文が空です" }, { status: 400 });
    const r = await sendViaDashboard(id, {
      body,
      to: String(b.to || "").trim() || undefined,
      account: String(b.account || "").trim() || undefined,
      room: String(b.room || "").trim() || undefined,
      openedAt: Number(b.openedAt) || undefined,
      assist: b.assist,
    });
    // 判断ログの行（action=sent）は Jarvis 側の状態変更でトリガーが残す
    return NextResponse.json(r, { status: r.ok ? 200 : 409 });
  }

  if (op === "senders") {
    // 送信元（estate/admin/m19m）ごとに送れるか。既定は基本 estate（松野さん 12/12）
    // 実アドレスを返すので、送れないボットには出さない
    const blocked = await botForbidden(req);
    if (blocked) return blocked;
    const r = await draftViaDashboard(id, "senders", {});
    return NextResponse.json(r);
  }

  if (op === "gmail_draft") {
    // Gmail の下書きに保存するだけ（送らない）。ボットの入口からは作らせない
    const blocked = await botForbidden(req);
    if (blocked) return blocked;
    const body = String(b.draft || "").trim();
    if (!body) return NextResponse.json({ ok: false, message: "本文が空です" }, { status: 400 });
    const r = await draftViaDashboard(id, "gmail_draft", {
      draft: body,
      to: String(b.to || "").trim() || undefined,
      account: String(b.account || "").trim() || undefined,
    });
    return NextResponse.json(r, { status: r.ok ? 200 : 409 });
  }

  if (op === "approval") {
    // 送信の承認の新しい版を作るだけ（送らない・アイテム835）。押すのは承認ページで本人が行う
    const blocked = await botForbidden(req);
    if (blocked) return blocked;
    const body = String(b.draft || "");
    if (!body.trim()) return NextResponse.json({ ok: false, message: "本文が空です" }, { status: 400 });
    const r = await draftViaDashboard(id, "approval", {
      draft: body,
      to: String(b.to || "").trim() || undefined,
      account: String(b.account || "").trim() || undefined,
    });
    return NextResponse.json(r, { status: r.ok ? 200 : 409 });
  }

  if (op === "status") {
    const r = await draftViaDashboard(id, "status", {});
    return NextResponse.json(r);
  }

  if (op !== "compose" && op !== "proofread" && op !== "revise") {
    return NextResponse.json({ ok: false, message: "op が不正です" }, { status: 400 });
  }
  const instruction = String(b.instruction || "").trim().slice(0, 2000);

  // 声・文字での指示は、そのまま判断ログのコメントとして残す（理由は補わない）
  if (instruction && op !== "proofread") {
    await writeDecision(serviceClient(), {
      surface: "triage",
      action: "comment",
      source: "loopware",
      targetType: "triage_item",
      targetId: id,
      subject: String(b.subject || "").slice(0, 200),
      note: instruction,
      idemKey: String(b.idemKey || "").slice(0, 120) || `lw-reply-${op}-${id}-${Date.now().toString(36)}`,
      payload: { input: b.input === "voice" ? "voice" : "text", step: op === "compose" ? "reply_compose" : "reply_revise" },
    }).catch(() => undefined);
  }

  const r = await draftViaDashboard(id, op as DraftOp, { draft: String(b.draft || ""), instruction });
  return NextResponse.json(r, { status: r.ok || r.pending ? 200 : 409 });
}
