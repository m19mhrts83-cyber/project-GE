import { createHmac, timingSafeEqual } from "crypto";
import { after, NextResponse, type NextRequest } from "next/server";
import {
  applyGate,
  fetchDealEvents,
  fetchDealForJudgment,
  gateLinkToken,
  htmlPage,
  judgmentDetailHtml,
  parseAction,
  tokenOk,
} from "@/lib/propertyGateAction";
import { handleConsultActionGet } from "@/lib/consultActionLink";
import { gateReplaceBlocks } from "@/lib/gateCardReplace";
import {
  extractVrModalBody,
  handleVrBlockAction,
  handleVrModalSubmit,
  parseVrButtonValue,
  parseVrModalMeta,
  postResponseUrl,
  VR_MODAL_CALLBACK,
} from "@/lib/vendorReplySlackInteract";
import {
  extractMaModalState,
  handleMaBlockAction,
  handleMaFollowupAction,
  handleMaFullSubmit,
  maTimingFromMeta,
  handleMaModalAction,
  handleMaModalSubmit,
  isMaModalAction,
  MA_MODAL_CALLBACK,
  maBodyBlockId,
  maSelectedFiles,
  parseMaButtonValue,
  prepareMaModalSubmitWithFiles,
  parseMaModalMeta,
} from "@/lib/mailActionSlackInteract";
import { MA_FULL_CALLBACK } from "@/lib/maFullTextView";
import { MA_DIO_REVISE_BLOCK, MA_DIO_REVISE_CALLBACK, dioReviseNoteOf, parseDioReviseMeta } from "@/lib/maDioRequest";
import { handleMaDioReviseSubmit } from "@/lib/maDioSlack";
import { parseT313ButtonValue } from "@/lib/todoist313SlackAction";
import { handleT313BlockAction } from "@/lib/todoist313SlackInteract";
import { parseT312ButtonValue } from "@/lib/todoist312SlackAction";
import { handleT312BlockAction } from "@/lib/todoist312SlackInteract";
import { parseS9ButtonValue } from "@/lib/s9SlackAction";
import { handleS9BlockAction } from "@/lib/s9SlackInteract";
import { handleD113BlockAction } from "@/lib/dealActive113SlackInteract";
import { parsePurchaseButton } from "@/lib/purchaseRoute";
import { handlePurchaseAction } from "@/lib/purchaseSlack";

export const runtime = "nodejs";
// 返信モーダルの誤字脱字チェック／見直し・返信案（Mac の定額AI）を応答後に走らせる。定額AIは 1 分ほどかかる
export const maxDuration = 120;

/**
 * Slack 物件進行ゲート Yes/No ＋ 業者返信 ＋ メール要対応 ＋ 313完了/延期
 * （block_actions / view_submission）
 *
 * GET  ?deal_id=&action=yes|no&token=PROPERTY_GATE_ACTION_TOKEN
 *      → 確定しない（アイテム400）。判断材料と確定ボタン（POST → /api/g/y|n、署名・期限つき）だけ返す。
 *        Slack のリンク展開・先読みで開かれても状態は変わらない。HEAD も何もしない。
 * POST Slack Interactivity（Signing Secret）または JSON {deal_id,action,token}
 *
 * 短縮 URL 本線: /api/g/y|n/{deal_id}?s=…
 * 業者返信 URL 予備: /api/g/vr/{action}/{id}?s=…
 * メール要対応 URL: /api/g/ma/{reply|skip|todoist}/{id}?s=…
 * 313 URL: /api/g/t313/close|reschedule/{task_id}?s=…
 * 312 URL: /api/g/t312/create|dismiss/{n}?p=&s=…
 * S9 URL:  /api/g/s9/adopt|skip/{n}?p=&s=…
 * 113 #deal-active: value d113:{continue|hold|pass|done}:{deal_id}:{sig}（Bot ボタンのみ）
 */

function verifySlackSignature(
  raw: string,
  timestamp: string,
  signature: string,
  secret: string,
): boolean {
  if (!timestamp || !signature || !secret) return false;
  const ts = Number(timestamp);
  if (!Number.isFinite(ts)) return false;
  if (Math.abs(Date.now() / 1000 - ts) > 60 * 5) return false;
  const base = `v0:${timestamp}:${raw}`;
  const digest =
    "v0=" + createHmac("sha256", secret).update(base, "utf8").digest("hex");
  try {
    const a = Buffer.from(digest);
    const b = Buffer.from(signature);
    return a.length === b.length && timingSafeEqual(a, b);
  } catch {
    return false;
  }
}

const GET_HEADERS = {
  "Content-Type": "text/html; charset=utf-8",
  "Cache-Control": "private, no-store",
  "X-Robots-Tag": "noindex, nofollow",
  "Referrer-Policy": "no-referrer",
};

/** GET は確定しない。確定は確認画面のボタン（POST /api/g/y|n）だけ。 */
export async function GET(request: NextRequest) {
  const sp = request.nextUrl.searchParams;
  const out = await handleConsultActionGet(
    {
      dealId: sp.get("deal_id"),
      action: parseAction(sp.get("action")),
      token: sp.get("token"),
    },
    {
      tokenOk,
      sign: (dealId, kind) => gateLinkToken(dealId, kind),
      fetchDeal: fetchDealForJudgment,
      fetchEvents: (dealId) => fetchDealEvents(dealId),
    },
  );
  if (out.type === "error") {
    const res = htmlPage(out.title, out.body, false);
    return new NextResponse(res.body, { status: out.status, headers: GET_HEADERS });
  }
  return new NextResponse(
    judgmentDetailHtml(out.deal, out.events, { tokens: out.tokens, pending: out.pending }),
    { status: 200, headers: GET_HEADERS },
  );
}

export async function POST(request: NextRequest) {
  const contentType = request.headers.get("content-type") || "";
  const raw = await request.text();

  const signingSecret = (process.env.SLACK_SIGNING_SECRET || "").trim();
  const slackSig = request.headers.get("x-slack-signature") || "";
  const slackTs = request.headers.get("x-slack-request-timestamp") || "";

  if (slackSig && signingSecret) {
    if (!verifySlackSignature(raw, slackTs, slackSig, signingSecret)) {
      return NextResponse.json({ ok: false, error: "bad slack signature" }, { status: 401 });
    }
  }

  if (contentType.includes("application/json")) {
    try {
      const j = JSON.parse(raw) as Record<string, unknown>;
      if (j.type === "url_verification" && typeof j.challenge === "string") {
        return NextResponse.json({ challenge: j.challenge });
      }
      if (!slackSig) {
        if (!tokenOk(String(j.token || ""))) {
          return NextResponse.json({ ok: false, error: "bad token" }, { status: 401 });
        }
      }
      if (j.type === "event_callback") {
        const ev = (j.event || {}) as Record<string, unknown>;
        if (ev.type === "message" && !ev.bot_id && typeof ev.text === "string") {
          const text = ev.text.trim();
          const action = parseAction(text);
          const thread = String(ev.thread_ts || "");
          const m = text.match(
            /([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})/i,
          );
          if (action && m) {
            const result = await applyGate(m[1], action, "slack_thread");
            return NextResponse.json({ ...result, thread });
          }
        }
        return NextResponse.json({ ok: true, ignored: true });
      }

      const dealId = String(j.deal_id || "").trim();
      const action = parseAction(String(j.action || ""));
      if (!dealId || !action) {
        return NextResponse.json(
          { ok: false, error: "deal_id and action required" },
          { status: 400 },
        );
      }
      const result = await applyGate(dealId, action, "json_api");
      return NextResponse.json(result, { status: result.ok ? 200 : 400 });
    } catch {
      return NextResponse.json({ ok: false, error: "invalid json" }, { status: 400 });
    }
  }

  if (contentType.includes("application/x-www-form-urlencoded")) {
    const params = new URLSearchParams(raw);
    const payloadRaw = params.get("payload") || "";
    if (!payloadRaw) {
      return NextResponse.json({ ok: false, error: "missing payload" }, { status: 400 });
    }
    if (!slackSig || !signingSecret) {
      return NextResponse.json(
        { ok: false, error: "SLACK_SIGNING_SECRET required for interactivity" },
        { status: 503 },
      );
    }
    let payload: Record<string, unknown>;
    try {
      payload = JSON.parse(payloadRaw) as Record<string, unknown>;
    } catch {
      return NextResponse.json({ ok: false, error: "bad payload" }, { status: 400 });
    }

    const payloadType = String(payload.type || "");

    // --- 業者返信 / メール要対応: モーダル送信 ---
    if (payloadType === "view_submission") {
      const view = (payload.view || {}) as Record<string, unknown>;
      const callbackId = String(view.callback_id || "");

      // 全文モーダルの「返信する」→ 同じ窓を返信モーダルに差し替える
      if (callbackId === MA_FULL_CALLBACK) {
        const next = await handleMaFullSubmit(payload);
        if (!next.view) {
          return NextResponse.json({
            response_action: "update",
            view: {
              type: "modal",
              title: { type: "plain_text", text: "本文（全文）" },
              close: { type: "plain_text", text: "閉じる" },
              blocks: [
                { type: "section", text: { type: "mrkdwn", text: `❌ ${next.error || "返信画面を開けませんでした"}` } },
              ],
            },
          });
        }
        if (next.run) after(next.run);
        return NextResponse.json({ response_action: "update", view: next.view });
      }

      // 116「ディオに依頼」: 案の［直す］の窓 → 直しの一言を置く（送らない）
      if (callbackId === MA_DIO_REVISE_CALLBACK) {
        const meta = parseDioReviseMeta(String(view.private_metadata || ""));
        const result = meta
          ? await handleMaDioReviseSubmit({
              triageId: meta.id,
              channel: meta.channel,
              messageTs: meta.message_ts,
              note: dioReviseNoteOf(view),
            })
          : { ok: false, text: "対象 ID が不正です" };
        if (!result.ok) {
          return NextResponse.json({
            response_action: "errors",
            errors: { [MA_DIO_REVISE_BLOCK]: result.text.slice(0, 100) },
          });
        }
        return NextResponse.json({ response_action: "clear" });
      }

      if (callbackId === MA_MODAL_CALLBACK) {
        const meta = parseMaModalMeta(String(view.private_metadata || ""));
        const bodyBlockId = maBodyBlockId(payload);
        if (!meta) {
          return NextResponse.json({
            response_action: "errors",
            errors: { [bodyBlockId]: "対象 ID が不正です" },
          });
        }
        const st = extractMaModalState(payload);
        if (maSelectedFiles(st).length) {
          // 添付の取得は 3 秒に収まらないので「送信中」に切り替えて応答後に送る
          const prepared = await prepareMaModalSubmitWithFiles(payload);
          if ("error" in prepared) {
            return NextResponse.json({
              response_action: "errors",
              errors: { [bodyBlockId]: prepared.error.slice(0, 100) },
            });
          }
          after(prepared.run);
          return NextResponse.json({ response_action: "update", view: prepared.view });
        }
        const result = await handleMaModalSubmit({
          triageId: meta.id,
          body: st.body,
          to: st.to,
          account: st.account,
          bodyBlockId,
          channelId: meta.channel,
          messageTs: meta.message_ts,
          timing: maTimingFromMeta(meta),
        });
        if (!result.ok) {
          return NextResponse.json({
            response_action: "errors",
            errors: result.errors || {
              [bodyBlockId]: result.text.slice(0, 100),
            },
          });
        }
        return NextResponse.json({ response_action: "clear" });
      }

      if (callbackId !== VR_MODAL_CALLBACK) {
        return NextResponse.json({ ok: false, error: "unknown modal" }, { status: 400 });
      }
      const meta = parseVrModalMeta(String(view.private_metadata || ""));
      if (!meta) {
        return NextResponse.json({
          response_action: "errors",
          errors: { vendor_reply_body: "対象 ID が不正です" },
        });
      }
      const body = extractVrModalBody(view);
      const result = await handleVrModalSubmit({
        triageId: meta.id,
        body,
        channelId: meta.channel,
        messageTs: meta.message_ts,
        actorId: String(((payload.user || {}) as Record<string, unknown>).id || ""),
      });
      if (!result.ok && result.response_action === "errors") {
        return NextResponse.json({
          response_action: "errors",
          errors: result.errors || { vendor_reply_body: result.text },
        });
      }
      if (!result.ok) {
        return NextResponse.json({
          response_action: "errors",
          errors: { vendor_reply_body: result.text.slice(0, 100) },
        });
      }
      return NextResponse.json({ response_action: "clear" });
    }

    // --- block_actions（業者返信 / メール要対応 / 312 / 313 / 物件ゲート）---
    const actions = Array.isArray(payload.actions) ? payload.actions : [];
    const act = (actions[0] || {}) as Record<string, unknown>;
    const value = String(act.value || "");
    const responseUrl = String(payload.response_url || "");
    const triggerId = String(payload.trigger_id || "");
    const channelObj = (payload.channel || {}) as Record<string, unknown>;
    const messageObj = (payload.message || {}) as Record<string, unknown>;
    const container = (payload.container || {}) as Record<string, unknown>;
    const channelId =
      String(channelObj.id || container.channel_id || "").trim() || undefined;
    const messageTs =
      String(messageObj.ts || container.message_ts || "").trim() || undefined;

    // メール返信モーダル内の「誤字脱字チェック」「指示で見直し」
    const actionId = String(act.action_id || "");
    if (payload.view && isMaModalAction(actionId)) {
      const handled = await handleMaModalAction({ actionId, payload });
      if ("run" in handled) after(handled.run);
      return new NextResponse("", { status: 200 });
    }

    // 「Chatworkで返信」等の URL ボタン: 開くのはアプリ側。ここでは受け取りだけ返す（警告マークを出さない）
    if (actionId === "mail_action_open_app" || actionId === "mail_action_open_sms" || actionId === "mail_action_open_detail") {
      return new NextResponse("", { status: 200 });
    }

    if (parseT313ButtonValue(value) && responseUrl) {
      // 先に受け取りを返し（Slack の3秒待ち・ぐるぐるを短く）、
      // Todoist 反映後に response_url で押した行を「報告済み」に差し替える
      after(async () => {
        await handleT313BlockAction({
          value,
          responseUrl,
          messageBlocks: Array.isArray(messageObj.blocks)
            ? (messageObj.blocks as Array<Record<string, unknown>>)
            : [],
          blockId: String(act.block_id || ""),
          messageText: String(messageObj.text || ""),
        });
      });
      return new NextResponse("", { status: 200 });
    }

    if (parseT313ButtonValue(value)) {
      const result = await handleT313BlockAction({
        value,
        responseUrl,
        messageBlocks: Array.isArray(messageObj.blocks)
          ? (messageObj.blocks as Array<Record<string, unknown>>)
          : [],
        blockId: String(act.block_id || ""),
        messageText: String(messageObj.text || ""),
      });
      return NextResponse.json({
        response_type: "ephemeral",
        text: result.text,
      });
    }

    if (parseS9ButtonValue(value)) {
      const userObj = (payload.user || {}) as Record<string, unknown>;
      const result = await handleS9BlockAction({
        value,
        blocks: Array.isArray(messageObj.blocks)
          ? (messageObj.blocks as Array<Record<string, unknown>>)
          : [],
        channelId,
        messageTs,
        userId: String(userObj.id || userObj.username || ""),
      });
      if (!result) {
        return NextResponse.json(
          { ok: false, error: "bad s9 action" },
          { status: 400 },
        );
      }
      if (result.kind === "error") {
        return NextResponse.json({
          response_type: "ephemeral",
          text: result.text,
        });
      }
      const body = {
        replace_original: true,
        text: result.text,
        blocks: result.blocks,
      };
      if (responseUrl) {
        await postResponseUrl(responseUrl, body);
      }
      return NextResponse.json(body);
    }

    if (String(value || "").startsWith("d113:")) {
      const userObj = (payload.user || {}) as Record<string, unknown>;
      const result = await handleD113BlockAction({
        value,
        blocks: Array.isArray(messageObj.blocks)
          ? (messageObj.blocks as Array<Record<string, unknown>>)
          : [],
        userId: String(userObj.id || ""),
      });
      if (!result || result.kind === "error") {
        return NextResponse.json({
          response_type: "ephemeral",
          text: result ? result.text : "ボタンの署名が確認できませんでした",
        });
      }
      const body = {
        replace_original: true,
        text: result.text,
        blocks: result.blocks,
      };
      if (responseUrl) {
        await postResponseUrl(responseUrl, body);
      }
      return NextResponse.json(body);
    }

    if (parseT312ButtonValue(value)) {
      const result = await handleT312BlockAction({
        value,
        responseUrl,
      });
      return NextResponse.json({
        response_type: "ephemeral",
        text: result.text,
      });
    }

    // #物件購入 の行き先を直すボタン（アイテム740）
    const purchase = parsePurchaseButton(value);
    if (purchase) {
      const result = await handlePurchaseAction(purchase, messageObj.blocks);
      if (result.kind === "ephemeral") {
        return NextResponse.json({ response_type: "ephemeral", text: result.text });
      }
      const body = { replace_original: true, text: result.text, blocks: result.blocks };
      if (responseUrl) {
        await postResponseUrl(responseUrl, body);
      }
      return NextResponse.json(body);
    }

    const vr = parseVrButtonValue(value);
    if (vr) {
      const userObj = (payload.user || {}) as Record<string, unknown>;
      const result = await handleVrBlockAction({
        action: vr.action,
        triageId: vr.id,
        triggerId,
        channelId,
        messageTs,
        actorId: String(userObj.id || userObj.username || ""),
      });
      if (result.kind === "modal_opened") {
        return new NextResponse("", { status: 200 });
      }
      if (result.kind === "ephemeral" || result.kind === "error") {
        return NextResponse.json({
          response_type: "ephemeral",
          text: result.text,
        });
      }
      const body = {
        replace_original: true,
        text: result.text,
        blocks: result.blocks,
      };
      if (responseUrl) {
        await postResponseUrl(responseUrl, body);
      }
      return NextResponse.json(body);
    }

    // 見送り後の理由タグ／「次からも？」の答え
    const followup = await handleMaFollowupAction(value);
    if (followup) {
      const body = { replace_original: true, text: followup.text, blocks: followup.blocks };
      if (responseUrl) {
        await postResponseUrl(responseUrl, body);
      }
      return NextResponse.json(body);
    }

    const ma = parseMaButtonValue(value);
    if (ma) {
      const result = await handleMaBlockAction({
        action: ma.action,
        triageId: ma.id,
        triggerId,
        channelId,
        messageTs,
        messageBlocks: (payload.message as { blocks?: unknown } | undefined)?.blocks,
        messageThreadTs: (payload.message as { thread_ts?: string } | undefined)?.thread_ts,
        userId: (payload.user as { id?: string } | undefined)?.id,
      });
      if (result.kind === "modal_opened") {
        if (result.run) after(result.run);
        return new NextResponse("", { status: 200 });
      }
      if (result.kind === "ephemeral" || result.kind === "error") {
        return NextResponse.json({
          response_type: "ephemeral",
          text: result.text,
        });
      }
      // 見送り: 元カードを削除（チャンネル上に残さない）
      if (result.kind === "delete") {
        const body = {
          delete_original: true,
          text: result.text,
        };
        if (responseUrl) {
          await postResponseUrl(responseUrl, body);
        }
        return NextResponse.json(body);
      }
      const body = {
        replace_original: true,
        text: result.text,
        blocks: result.blocks,
      };
      if (responseUrl) {
        await postResponseUrl(responseUrl, body);
      }
      // 「資料を集めて後回し」: 準備中に差し替えた後、資料探し＋回答案を走らせる
      if (result.run) after(result.run);
      return NextResponse.json(body);
    }

    const m = value.match(/^(yes|no):([0-9a-f-]{36})$/i);
    if (!m) {
      return NextResponse.json({ ok: false, error: "bad action value" }, { status: 400 });
    }
    const action = parseAction(m[1])!;
    const dealId = m[2];
    const result = await applyGate(dealId, action, "slack_button");
    const ok = result.ok;
    const icon = ok ? "✅" : "❌";
    const title =
      action === "yes"
        ? ok
          ? "問合せ送信を受け付けました"
          : "問合せ受付に失敗"
        : ok
          ? "見送りにしました"
          : "見送り更新に失敗";
    // 保留リマインド（複数件）では押した行だけ差し替え、他の件のボタンを残す
    const replaceBody = {
      replace_original: true,
      text: `${icon} ${result.message}`,
      blocks: gateReplaceBlocks({
        messageBlocks: messageObj.blocks,
        blockId: String(act.block_id || ""),
        icon,
        title,
        message: result.message,
        jobId: result.job_id,
      }),
    };
    if (responseUrl) {
      await postResponseUrl(responseUrl, replaceBody);
    }
    return NextResponse.json(replaceBody);
  }

  return NextResponse.json({ ok: false, error: "unsupported content-type" }, { status: 415 });
}

export async function HEAD() {
  return new NextResponse(null, { status: 200 });
}
