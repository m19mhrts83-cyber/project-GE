/**
 * 116 メール要対応 →「ディオに依頼」の画面側（Slack のボタンを受ける所）。
 * 形と文言は lib/maDioRequest.ts、Mac 側は scripts/jarvis_mail_action_dio.py。
 * ここからは Orca を呼べないので、依頼は triage_items.payload.dio に置き、Mac の係が拾う。
 */
import { deleteGmailDraftViaEnv } from "@/lib/gmail/sendFromEnv";
import { checkActivityAfterProposal, checkSentReply } from "@/lib/gmail/sentReplyFromEnv";
import { applyMailActionSlack, fetchMailActionTriage } from "@/lib/mailActionSlackAction";
import {
  DIO_NICKNAME,
  dioActivityReason,
  dioProposalBlocker,
  dioProposalBlocks,
  dioRequestBlocker,
  dioRecipientBlocker,
  dioRequestedCardBlocks,
  dioSendRowBlocker,
  dioSentLine,
  dioWatchDomain,
  dioReviseView,
  dioStateOf,
  type DioState,
  type MaDioAction,
} from "@/lib/maDioRequest";
import { addressesOf, receivedAtMs } from "@/lib/maMgmtRoute";
import { mailboxAccount } from "@/lib/mailbox";
import { createServiceClient } from "@/lib/supabase/admin";

type Block = Record<string, unknown>;

export type MaDioResult = {
  kind: "replace" | "ephemeral" | "modal_opened" | "error";
  text: string;
  blocks?: Block[];
};

function jstLabel(d = new Date()): string {
  return new Intl.DateTimeFormat("ja-JP", {
    timeZone: "Asia/Tokyo",
    month: "numeric",
    day: "numeric",
    hour: "2-digit",
    minute: "2-digit",
    hour12: false,
  }).format(d);
}

async function slackApi(method: string, body: Record<string, unknown>): Promise<{ ok: boolean; error?: string }> {
  const bot = (process.env.SLACK_BOT_TOKEN || "").trim();
  if (!bot) return { ok: false, error: "SLACK_BOT_TOKEN 未設定" };
  try {
    const res = await fetch(`https://slack.com/api/${method}`, {
      method: "POST",
      headers: { Authorization: `Bearer ${bot}`, "Content-Type": "application/json; charset=utf-8" },
      body: JSON.stringify(body),
    });
    const j = (await res.json()) as { ok?: boolean; error?: string };
    return j.ok ? { ok: true } : { ok: false, error: j.error || `${method} failed` };
  } catch (e) {
    return { ok: false, error: e instanceof Error ? e.message : String(e) };
  }
}

/** payload.dio だけを書き換える（直前に読み直して、ほかのキーを巻き戻さない）。 */
async function patchDio(id: string, patch: Record<string, unknown>): Promise<string> {
  const sb = createServiceClient();
  if (!sb) return "Supabase が未設定です";
  const { data, error } = await sb.from("triage_items").select("payload").eq("id", id).maybeSingle();
  if (error || !data) return error?.message || "対象の要対応が見つかりません";
  const payload =
    data.payload && typeof data.payload === "object" && !Array.isArray(data.payload)
      ? ({ ...(data.payload as Record<string, unknown>) } as Record<string, unknown>)
      : {};
  const cur = payload.dio && typeof payload.dio === "object" ? (payload.dio as Record<string, unknown>) : {};
  payload.dio = { ...cur, ...patch };
  const up = await sb.from("triage_items").update({ payload }).eq("id", id);
  return up.error ? up.error.message : "";
}

/** 管理会社・仲介の受信の下のボタンを、結果の1行に差し替える（原文は別の投稿なので残る）。 */
async function closeReceipt(d: DioState, messageTs: string, text: string): Promise<void> {
  if (!d.mgmt || !d.channel || !d.card_ts || d.card_ts === messageTs) return;
  await slackApi("chat.update", {
    channel: d.channel,
    ts: d.card_ts,
    text: text.replace(/\*/g, ""),
    blocks: [{ type: "section", text: { type: "mrkdwn", text } }],
  });
}

export async function handleMaDioAction(opts: {
  action: MaDioAction;
  triageId: string;
  triggerId?: string;
  channelId?: string;
  messageTs?: string;
  messageThreadTs?: string;
  messageBlocks?: unknown;
  userId?: string;
}): Promise<MaDioResult> {
  const { action, triageId: id } = opts;
  const channel = String(opts.channelId || "");
  const messageTs = String(opts.messageTs || "");
  const row = await fetchMailActionTriage(id);
  if (!row) return { kind: "error", text: "対象のメール要対応が見つかりません" };
  const d = dioStateOf(row.payload);
  const who = String(row.partner || row.from_email || "相手");

  // カードの［🎨 ディオに依頼］: 依頼を置くだけ（送らない）。渡すのは Mac の係
  if (action === "dio") {
    const no = dioRequestBlocker(String(row.status || ""), String(row.kind || ""), d);
    if (no) return { kind: "ephemeral", text: `🎨 ${no}` };
    if (!channel || !messageTs) return { kind: "ephemeral", text: "❌ カードの場所が分からないので依頼できません" };
    const err = await patchDio(id, {
      status: "queued",
      requested_at: new Date().toISOString(),
      requested_by: opts.userId || null,
      channel,
      card_ts: messageTs,
      // 案は同じスレッド（カードの下）に出す。カードが本線にある時はカードの下に出す
      thread_ts: String(opts.messageThreadTs || messageTs),
      revise_note: "",
      error: null,
      stale_notified_at: null,
    });
    if (err) return { kind: "ephemeral", text: `❌ 依頼を置けませんでした: ${err}` };
    return {
      kind: "replace",
      text: `${DIO_NICKNAME}に依頼しました（${who}）`,
      blocks: dioRequestedCardBlocks(opts.messageBlocks, jstLabel()),
    };
  }

  const no = dioProposalBlocker(d, messageTs);
  if (no) return { kind: "ephemeral", text: `🎨 ${no}` };
  const p = d!.proposal!;
  const base = { id, who, round: d!.round, proposal: p };

  // ［直す］: 一言もらう窓を開く（受けは handleMaDioReviseSubmit）
  if (action === "diorevise") {
    if (!opts.triggerId) return { kind: "ephemeral", text: "❌ 窓を開けませんでした（もう一度押してください）" };
    const opened = await slackApi("views.open", {
      trigger_id: opts.triggerId,
      view: dioReviseView({ id, channel, message_ts: messageTs }),
    });
    return opened.ok
      ? { kind: "modal_opened", text: "直しの窓を開きました" }
      : { kind: "ephemeral", text: `❌ 窓を開けませんでした（${opened.error}）` };
  }

  // 管理会社・仲介の受信はほかにカードが無いので、［見送る］で受信ごと閉じる。
  // 「見送り」の学習（2回で差出人を隠す）は掛けない（次の返信が届かなくなるため）
  if (action === "dioskip" && d!.mgmt) {
    const closed = await applyMailActionSlack(id, "done", { source: "slack_dio_skip" });
    if (!closed.ok) return { kind: "ephemeral", text: `❌ 閉じられませんでした: ${closed.message}` };
    await patchDio(id, { status: "dismissed", dismissed_at: new Date().toISOString() });
    const done = "🚫 *見送りました*（送っていません）。この受信は閉じました";
    await closeReceipt(d!, messageTs, done);
    return { kind: "replace", text: `${DIO_NICKNAME}の案を見送りました`, blocks: dioProposalBlocks({ ...base, done }) };
  }

  // ［見送る］: 案を閉じるだけ。Gmail の下書きは消さない。元のカードはそのまま
  if (action === "dioskip") {
    const err = await patchDio(id, { status: "dismissed", dismissed_at: new Date().toISOString() });
    if (err) return { kind: "ephemeral", text: `❌ 記録できませんでした: ${err}` };
    return {
      kind: "replace",
      text: `${DIO_NICKNAME}の案を見送りました`,
      blocks: dioProposalBlocks({
        ...base,
        done: "🚫 *この案は見送りました*（送っていません）。Gmail の下書きは残っています。元のカードのボタンはそのまま使えます",
      }),
    };
  }

  // ［送る］の直前の守り（2027-01-03 松野さん）: 閉じた要対応は送らない・宛先は元の差出人だけ
  const stop = dioSendRowBlocker(String(row.status || "")) || dioRecipientBlocker(row.from_email, p.to);
  if (stop) return { kind: "ephemeral", text: `❌ ${stop}` };

  // ［送る］→ 確認ダイアログの「送信する」= この1通の了承。見せた文をそのまま、116 の返信と同じ経路で送る。
  // その前に、別の経路（ボットの直接の返信・Gmail）で返信済みでないかを estate・admin の両方で確かめる
  const since = receivedAtMs(row.received_at) ?? Date.parse(d!.requested_at);
  const check = Number.isFinite(since)
    ? await checkSentReply({
        to: addressesOf(`${row.from_email || ""} ${p.to}`),
        since,
        subject: String(row.subject || ""),
        threadId: row.gmail_thread_id,
      })
    : ({ state: "unknown", account: "受信日時" } as const);
  if (check.state === "unknown") {
    return {
      kind: "ephemeral",
      text: `❌ 送っていません。もう返信済みかを確かめられませんでした（${check.account}）。少し待ってもう一度押してください`,
    };
  }
  if (check.state === "sent") {
    const at = new Date(check.at);
    await applyMailActionSlack(id, "done", { source: "slack_dio_sent_elsewhere" });
    await patchDio(id, {
      status: "sent",
      sent_at: at.toISOString(),
      sent_elsewhere: { account: check.account, message_id: check.messageId, at: at.toISOString() },
    });
    const done = `✅ *送信済み*（${jstLabel(at)}・Gmail の別の経路）\nここからは送っていません`;
    await closeReceipt(d!, messageTs, done);
    return { kind: "replace", text: "もう返信済みです（送っていません）", blocks: dioProposalBlocks({ ...base, done }) };
  }
  // 案を作った後に、同じ宛先へ送った物・相手から届いた物が無いか（estate・admin の両方）。あれば案が古い
  const after = await checkActivityAfterProposal({
    addresses: addressesOf(p.to),
    domain: dioWatchDomain(p.to),
    since: Date.parse(p.at),
    threadId: row.gmail_thread_id,
    threadAccount: mailboxAccount(row),
  });
  if (after.state === "unknown") {
    return {
      kind: "ephemeral",
      text: `❌ 送っていません。案を作った後の送信・新着を確かめられませんでした（${after.account}）。読めるようになってから、もう一度押してください`,
    };
  }
  if (after.state === "hit") {
    const reason = dioActivityReason(after.hit, jstLabel(new Date(after.hit.at)));
    await patchDio(id, {
      send_blocked: { at: new Date().toISOString(), reason, kind: after.hit.kind, box: after.hit.box, message_id: after.hit.id },
    });
    return {
      kind: "replace",
      text: "送信を止めました（送っていません）",
      blocks: dioProposalBlocks({
        ...base,
        notice: `⛔ *送信を止めました*（送っていません・${jstLabel()}）\n${reason}。\nこの案は古い可能性があります。［直す］で作り直すか、［見送る］を選んでください`,
      }),
    };
  }
  const result = await applyMailActionSlack(id, "reply", {
    body: p.body,
    to: p.to,
    account: p.account,
    source: "slack_dio",
    fullTextShown: d!.mgmt,
  });
  if (!result.ok) return { kind: "ephemeral", text: `❌ 送れませんでした: ${result.message}` };
  await patchDio(id, { status: "sent", sent_at: new Date().toISOString() });
  // 同じ文の下書きを残さない（残ると Gmail から二重に送れてしまう）。失敗しても送信の結果は変えない
  const cleaned = p.draft_id ? await deleteGmailDraftViaEnv({ draftId: p.draft_id, account: p.account }) : false;
  // 管理会社とのやり取りのスレッドに出した案は、送った記録を1行残す（そのスレッドを見れば済んだと分かるように）
  if (p.external_thread && p.channel && p.thread_ts) {
    await slackApi("chat.postMessage", {
      channel: p.channel,
      thread_ts: p.thread_ts,
      text: dioSentLine(jstLabel(), p.from),
      unfurl_links: false,
    });
  }
  if (d!.channel && d!.card_ts && d!.card_ts !== messageTs) {
    await slackApi("chat.update", {
      channel: d!.channel,
      ts: d!.card_ts,
      text: `✅ ${result.message}`,
      blocks: [
        {
          type: "section",
          text: { type: "mrkdwn", text: `✅ *返信を送信しました*（${DIO_NICKNAME}の案）\n${result.message}` },
        },
      ],
    });
  }
  return {
    kind: "replace",
    text: `✅ ${result.message}`,
    blocks: dioProposalBlocks({
      ...base,
      done:
        `✅ *送信しました*（${jstLabel()}）\n${result.message}` +
        (cleaned ? "" : "\n⚠️ Gmail の下書きは消せませんでした。同じ文が下書きに残っているので、Gmail からは送らないでください"),
    }),
  };
}

/** ［直す］の窓の「頼む」: 直しの一言を置いて Mac の係に渡す。案のメッセージはボタンを外す。 */
export async function handleMaDioReviseSubmit(opts: {
  triageId: string;
  channel: string;
  messageTs: string;
  note: string;
}): Promise<{ ok: boolean; text: string }> {
  const note = String(opts.note || "").trim();
  if (!note) return { ok: false, text: "どこをどう直すかを書いてください" };
  const row = await fetchMailActionTriage(opts.triageId);
  if (!row) return { ok: false, text: "対象のメール要対応が見つかりません" };
  const d = dioStateOf(row.payload);
  const no = dioProposalBlocker(d, opts.messageTs);
  if (no) return { ok: false, text: no.slice(0, 100) };
  const err = await patchDio(opts.triageId, {
    status: "revise_queued",
    revise_note: note.slice(0, 1500),
    revise_requested_at: new Date().toISOString(),
    stale_notified_at: null,
  });
  if (err) return { ok: false, text: err.slice(0, 100) };
  await slackApi("chat.update", {
    channel: opts.channel,
    ts: opts.messageTs,
    text: `${DIO_NICKNAME}に直しを依頼しました`,
    blocks: dioProposalBlocks({
      id: opts.triageId,
      who: String(row.partner || row.from_email || "相手"),
      round: d!.round,
      proposal: d!.proposal!,
      done: `✍️ *直しを依頼しました*（送っていません）\n>${note.slice(0, 600).replace(/\n/g, "\n>")}\n新しい案はこのスレッドに出ます`,
    }),
  });
  return { ok: true, text: "直しを依頼しました" };
}
