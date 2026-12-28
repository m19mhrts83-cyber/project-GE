/**
 * Slack Interactivity — メール要対応（返信／見送り／Todoist）
 */
import {
  applyMailActionSlack,
  dashboardBase,
  fetchMailActionTriage,
  isMailActionTriageId,
  guessMailReplyTo,
  MAIL_SEND_ACCOUNTS,
  maActionUrl,
  normalizeMailAccount,
  parseMaAction,
  saveMailActionDraft,
  saveMailActionPrep,
  saveChatDraftMsgRef,
  enqueueImessageSend,
  type MailActionSlackAction,
} from "@/lib/mailActionSlackAction";
import { signLink } from "@/lib/actionKeys";
import { loadPartyPhones } from "@/lib/commHistoryServer";
import {
  chatDraftHowTo,
  chatDraftMsgRef,
  imsendButton,
  imsendQueuedBlocks,
  isImessageChannel,
  plainDraftMessage,
} from "@/lib/maChatDraftCopy";
import { composeDraft, proofreadDraft, reviseDraft } from "@/lib/mailDraftCheck";
import { retrieveYoritooriForAsk } from "@/lib/onedrive/retrieveYoritoori";
import { searchMaterialFiles } from "@/lib/materialFiles";
import {
  candidateValue,
  documentTermsFromText,
  humanSize,
  parseCandidateValue,
  searchTermsFromItems,
  type MaterialCandidate,
} from "@/lib/materialFileSearch";
import { extractMaterialRequests } from "@/lib/materialRequest";
import {
  MA_LATER_TAGS,
  MA_REASON_TAGS,
  loggedLine,
  maLaterFollowupBlocks,
  maSkipFollowupBlocks,
  parseMaMuteValue,
  parseMaReasonValue,
  type MaLaterTag,
  type MaReasonTag,
} from "@/lib/maDecisionBlocks";
import { decideSenderMute, tagSkipReason, weekDecisionCount } from "@/lib/maDecisionLog";
import { isMuteAskPending } from "@/lib/mailActionSkipMute";
import { mailDecisionAllowed, canReplyWithFullText, isInquiryReminder, originalBodyConfirmed, bodyTextBlocks, buildFullTextView } from "@/lib/maFullTextView";
import { isMaDioAction, type MaDioAction } from "@/lib/maDioRequest";
import { handleMaDioAction } from "@/lib/maDioSlack";
import { isMaMgmtAction, type MaMgmtAction } from "@/lib/maMgmtRoute";
import { handleMaMgmtAction } from "@/lib/maMgmtSlack";

export const MA_ACTION_IDS = {
  reply: "mail_action_reply",
  skip: "mail_action_skip",
  todoist: "mail_action_todoist",
  done: "mail_action_done",
  prep: "mail_action_prep",
  chatdraft: "mail_action_chatdraft",
  /** 2026-11-14: 本文の全文をモーダルで見る（Slack にトグル部品が無いのでドリルダウン） */
  full: "mail_action_full",
} as const;

export const MA_MODAL_CALLBACK = "mail_action_reply_modal";

export type MaModalMeta = {
  id: string;
  channel?: string;
  message_ts?: string;
  /** モーダルを開いた時刻（ms）。判断ログの「決めるまでの時間」 */
  o?: number;
  /** 誤字脱字チェック／指示で見直し／資料を探す を押した回数 */
  pr?: number;
  rv?: number;
  ff?: number;
};

/** 判断ログに渡す、モーダルで測ったこと */
export function maTimingFromMeta(meta: MaModalMeta) {
  return { openedAt: meta.o, proofread: meta.pr, revise: meta.rv, findFiles: meta.ff };
}

/** カードのボタン。prep =「過去資料で回答案（後回し）」: 資料探し＋下書き＋Todoist */
export type MaButtonAction = MailActionSlackAction | "prep" | "chatdraft" | "full" | "imsend" | MaDioAction | MaMgmtAction;

/** value: ma:reply|skip|todoist|done|prep:{triage_id}（dio… は「ディオに依頼」。lib/maDioRequest.ts） */
export function parseMaButtonValue(
  value: string,
): { action: MaButtonAction; id: string } | null {
  const m = String(value || "")
    .trim()
    .match(/^ma:(reply|skip|todoist|done|prep|chatdraft|full|imsend|dio|diosend|diorevise|dioskip|mgmtback|mgmtmove):([a-zA-Z0-9_.:-]{6,80})$/i);
  if (!m) return null;
  const extra = m[1].toLowerCase();
  if (extra === "prep" || extra === "chatdraft" || extra === "full" || extra === "imsend" || isMaDioAction(extra) || isMaMgmtAction(extra)) {
    return isMailActionTriageId(m[2]) ? { action: extra, id: m[2] } : null;
  }
  const action = parseMaAction(m[1]);
  const id = m[2];
  if (!action || !isMailActionTriageId(id)) return null;
  return { action, id };
}

export function parseMaModalMeta(raw: string): MaModalMeta | null {
  const s = String(raw || "").trim();
  if (!s) return null;
  if (isMailActionTriageId(s)) return { id: s };
  try {
    const j = JSON.parse(s) as Record<string, unknown>;
    const id = String(j.id || "").trim();
    if (!isMailActionTriageId(id)) return null;
    const num = (v: unknown) => (Number.isFinite(Number(v)) && Number(v) > 0 ? Number(v) : undefined);
    return {
      id,
      channel: String(j.channel || "").trim() || undefined,
      message_ts: String(j.message_ts || j.ts || "").trim() || undefined,
      o: num(j.o),
      pr: num(j.pr),
      rv: num(j.rv),
      ff: num(j.ff),
    };
  } catch {
    return null;
  }
}

export function maDoneBlocks(title: string, detail: string, ok: boolean) {
  const icon = ok ? "✅" : "❌";
  return [
    {
      type: "section",
      text: {
        type: "mrkdwn" as const,
        text: `${icon} *${title}*\n${detail}`,
      },
    },
  ];
}

/** モーダル内ボタン（誤字脱字チェック／見直し） */
export const MA_MODAL_ACTION_IDS = {
  proofread: "mail_action_modal_proofread",
  revise: "mail_action_modal_revise",
  findFiles: "mail_action_modal_find_files",
} as const;

type MaModalState = {
  body: string;
  to: string;
  account: string;
  instruction: string;
  /** 資料の検索語（任意） */
  fileQuery: string;
  /** 添付に選んだ候補（od:{id} / gd:{id}） */
  files: string[];
};

const EMPTY_STATE: MaModalState = {
  body: "", to: "", account: "", instruction: "", fileQuery: "", files: [],
};

type ReplyViewInput = {
  meta: MaModalMeta;
  who: string;
  inbound: string;
  state: MaModalState;
  /** 本文ブロックの版。上げると initial_value が反映される（Slack は同じ block_id の入力を保持する） */
  version: number;
  notice?: string;
  busy?: boolean;
  /** 依頼された資料（本文から抽出） */
  materials?: string[];
  /** 探した添付候補（private_metadata に持ち回る） */
  candidates?: MaterialCandidate[];
  /** 依頼品目がなくても検索語欄を出す */
  showFileQuery?: boolean;
};

const SOURCE_LABEL = { od: "OneDrive", gd: "Google Drive" } as const;

function fileOption(c: MaterialCandidate) {
  const size = humanSize(c.z);
  return {
    text: { type: "plain_text" as const, text: c.n.slice(0, 75) },
    description: {
      type: "plain_text" as const,
      text: [SOURCE_LABEL[c.s], size, (c.m || "").slice(0, 10)].filter(Boolean).join("・"),
    },
    value: candidateValue(c),
  };
}

/** private_metadata は 3000 字まで。候補名は短くして持つ */
function packMeta(meta: MaModalMeta, version: number, cands: MaterialCandidate[]): string {
  const c = cands.map((x) => ({ s: x.s, id: x.id, n: x.n.slice(0, 60), z: x.z, m: (x.m || "").slice(0, 10) }));
  let raw = JSON.stringify({ ...meta, v: version, c });
  while (raw.length > 2900 && c.length) {
    c.pop();
    raw = JSON.stringify({ ...meta, v: version, c });
  }
  return raw;
}

function metaCandidates(metaRaw: string): MaterialCandidate[] {
  try {
    const j = JSON.parse(metaRaw) as { c?: unknown };
    if (!Array.isArray(j.c)) return [];
    return j.c
      .map((x) => x as MaterialCandidate)
      .filter((x) => (x.s === "od" || x.s === "gd") && typeof x.id === "string" && typeof x.n === "string");
  } catch {
    return [];
  }
}

function metaVersion(metaRaw: string): number {
  try {
    return Number((JSON.parse(metaRaw) as { v?: number }).v || 1) || 1;
  } catch {
    return 1;
  }
}

function buildReplyView(input: ReplyViewInput) {
  const { meta, state, version } = input;
  const accountOptions = MAIL_SEND_ACCOUNTS.map((a) => ({
    text: { type: "plain_text" as const, text: a.label },
    value: a.key,
  }));
  const initialAccount =
    accountOptions.find((o) => o.value === state.account) || accountOptions[0];
  const blocks: Array<Record<string, unknown>> = [
    {
      type: "section",
      text: { type: "mrkdwn", text: `*相手:* ${input.who.slice(0, 80)}　*届いた本文（全文）*` },
    },
    // 2026-11-14: 見ずに返さない — 受信本文は切らずに全部載せる（2800字ずつのブロック）
    ...bodyTextBlocks(input.inbound || ""),
    { type: "divider" },
    {
      type: "input",
      block_id: "mail_reply_from_block",
      label: { type: "plain_text", text: "送信元" },
      element: {
        type: "static_select",
        action_id: "mail_reply_from",
        options: accountOptions,
        initial_option: initialAccount,
      },
    },
    {
      type: "input",
      block_id: "mail_reply_to_block",
      label: { type: "plain_text", text: "宛先" },
      element: {
        type: "plain_text_input",
        action_id: "mail_reply_to",
        ...(state.to ? { initial_value: state.to } : {}),
        placeholder: { type: "plain_text", text: "name@example.com" },
      },
    },
    {
      type: "input",
      block_id: `mail_reply_body_block_v${version}`,
      label: { type: "plain_text", text: "返信本文（直接修正できます）" },
      element: {
        type: "plain_text_input",
        action_id: "mail_reply_body",
        multiline: true,
        initial_value: state.body || "",
      },
    },
    {
      type: "input",
      block_id: `mail_reply_instr_block_v${version}`,
      optional: true,
      label: { type: "plain_text", text: "見直し指示（任意）" },
      element: {
        type: "plain_text_input",
        action_id: "mail_reply_instr",
        ...(state.instruction ? { initial_value: state.instruction } : {}),
        placeholder: {
          type: "plain_text",
          text: "例: もう少し柔らかく／日程候補を3つ提示する形に",
        },
      },
    },
    {
      type: "actions",
      block_id: "mail_reply_tools",
      elements: [
        {
          type: "button",
          action_id: MA_MODAL_ACTION_IDS.proofread,
          text: { type: "plain_text", text: "誤字脱字チェック" },
          value: "proofread",
        },
        {
          type: "button",
          action_id: MA_MODAL_ACTION_IDS.revise,
          text: { type: "plain_text", text: "指示で見直し" },
          value: "revise",
        },
        {
          type: "button",
          action_id: MA_MODAL_ACTION_IDS.findFiles,
          text: { type: "plain_text", text: "📎 資料を探す" },
          value: "find_files",
        },
      ],
    },
  ];
  const materials = input.materials || [];
  const cands = input.candidates || [];
  if (materials.length || cands.length || state.fileQuery || input.showFileQuery) {
    if (materials.length) {
      blocks.push({
        type: "context",
        elements: [
          {
            type: "mrkdwn",
            text: `📎 *依頼された資料:* ${materials.map((m) => m.slice(0, 40)).join(" ／ ")}`.slice(0, 2900),
          },
        ],
      });
    }
    blocks.push({
      type: "input",
      block_id: "mail_reply_fquery_block",
      optional: true,
      label: { type: "plain_text", text: "資料の検索語（任意・空なら依頼品目で探す）" },
      element: {
        type: "plain_text_input",
        action_id: "mail_reply_fquery",
        ...(state.fileQuery ? { initial_value: state.fileQuery } : {}),
        placeholder: { type: "plain_text", text: "例: 謄本 2025 試算表" },
      },
    });
  }
  if (cands.length) {
    const options = cands.map(fileOption);
    const initial = options.filter((o) => state.files.includes(o.value));
    blocks.push({
      type: "input",
      block_id: `mail_reply_files_block_v${version}`,
      optional: true,
      label: { type: "plain_text", text: "添付する資料（チェックしたものを添付）" },
      element: {
        type: "checkboxes",
        action_id: "mail_reply_files",
        options,
        ...(initial.length ? { initial_options: initial } : {}),
      },
    });
  }
  if (input.notice) {
    blocks.push({
      type: "context",
      elements: [{ type: "mrkdwn", text: input.notice.slice(0, 2900) }],
    });
  }
  return {
    type: "modal",
    callback_id: MA_MODAL_CALLBACK,
    private_metadata: packMeta(meta, version, cands),
    title: { type: "plain_text", text: "メール返信" },
    submit: { type: "plain_text", text: input.busy ? "送信（点検中）" : "送信" },
    close: { type: "plain_text", text: "キャンセル" },
    blocks,
  };
}

async function slackApi(
  token: string,
  method: string,
  body: Record<string, unknown>,
): Promise<{ ok: boolean; error?: string; viewId?: string; ts?: string; channel?: string }> {
  const res = await fetch(`https://slack.com/api/${method}`, {
    method: "POST",
    headers: {
      Authorization: `Bearer ${token}`,
      "Content-Type": "application/json; charset=utf-8",
    },
    body: JSON.stringify(body),
  });
  const j = (await res.json()) as { ok?: boolean; error?: string; view?: { id?: string }; ts?: string; channel?: string };
  return j.ok
    ? { ok: true, viewId: j.view?.id, ts: j.ts, channel: j.channel }
    : { ok: false, error: j.error || `${method} failed` };
}

type MaTriageRow = NonNullable<Awaited<ReturnType<typeof fetchMailActionTriage>>>;

/**
 * 返信モーダルの初期画面と、本文が空のときの下書き作成（開いた後に views.update）。
 * カードの「返信する」（views.open）と全文モーダルの「返信する」（response_action=update）で共用。
 */
function prepareReplyModal(
  row: MaTriageRow,
  where: { channelId?: string; messageTs?: string },
): { view: ReturnType<typeof buildReplyView>; compose?: (bot: string, viewId: string) => Promise<void> } {
  const triageId = row.id;
  const who = String(row.partner || row.from_email || "相手");
  const inbound = isInquiryReminder(row) ? "こちらから送る催促です（相手の受信原文はありません）。" : String(row.original_body || "");
  const to = guessMailReplyTo(row);
  const account = normalizeMailAccount(row.account) || "estate";
  const composing = !String(row.draft_text || "").trim() && Boolean(inbound.trim());
  const candidates = storedCandidates(row.payload);
  const materials = extractMaterialRequests(inbound);
  const meta: MaModalMeta = { id: triageId, channel: where.channelId, message_ts: where.messageTs, o: Date.now() };
  const view = buildReplyView({
    meta,
    who,
    inbound,
    state: { ...EMPTY_STATE, body: String(row.draft_text || ""), to, account },
    version: 1,
    materials,
    candidates,
    showFileQuery: Boolean(candidates.length),
    busy: composing,
    notice: composing
      ? "⏳ これまでのやり取りを踏まえて下書きを作成中…（1分ほど）"
      : candidates.length
        ? "📎 過去資料の候補です。添付するものにチェックして「送信」"
        : undefined,
  });
  if (!composing) return { view };
  return {
    view,
    compose: async (bot: string, viewId: string) => {
      const history = await retrieveYoritooriForAsk({
        lane: row.lane,
        title: row.subject,
        summary: row.summary,
        payload: { ...(row.payload || {}), partner: row.partner, folder: row.folder },
      }).catch(() => null);
      const result = await composeDraft({
        who,
        subject: String(row.subject || ""),
        inbound,
        history: history?.ok ? history.promptBlock : "",
        materials,
      });
      let body = "";
      let notice: string;
      if (result.ok) {
        body = result.text;
        await saveMailActionDraft(triageId, body, "slack_compose").catch(() => {});
        notice = history?.ok && history.chars
          ? "✍️ これまでのやり取りを踏まえた下書きです。確認・修正してから「送信」"
          : "✍️ 届いたメールから作った下書きです（やり取り履歴なし）。確認・修正してから「送信」";
      } else {
        notice = `❌ 下書きを作れませんでした（${result.error}）。本文を入力して送信できます`;
      }
      // 作成中に入力していたら上書きしない: 版を上げずに本文だけ差し込むと Slack が入力を保つので、版を上げる
      await slackApi(bot, "views.update", {
        view_id: viewId,
        view: buildReplyView({
          meta,
          who,
          inbound,
          state: { ...EMPTY_STATE, body, to, account },
          version: 2,
          materials,
          notice,
        }),
      });
    },
  };
}

function channelLabelOf(row: MaTriageRow): { label: string; chat: boolean } {
  const ch = String(row.channel || "");
  if (ch.startsWith("Chatwork")) return { label: "Chatwork", chat: true };
  if (ch.startsWith("LINE")) return { label: "LINE", chat: true };
  if (String(row.kind || "") === "chat") return { label: ch || "チャット", chat: true };
  return { label: "メール", chat: false };
}

/** カードの「📄 全文を見る」: 届いた本文を全部モーダルに出す。メールは「返信する」で返信画面へ進める */
async function openFullTextModal(opts: {
  triageId: string;
  triggerId?: string;
  channelId?: string;
  messageTs?: string;
  messageBlocks?: unknown;
}): Promise<{ kind: "modal_opened" | "ephemeral" | "error"; text: string }> {
  const detail = `${dashboardBase()}/mail/${opts.triageId}`;
  const bot = (process.env.SLACK_BOT_TOKEN || "").trim();
  const row = await fetchMailActionTriage(opts.triageId);
  if (!row) return { kind: "error", text: "対象の要対応が見つかりません" };
  if (!bot || !opts.triggerId) {
    return { kind: "ephemeral", text: originalBodyConfirmed(row)
      ? `全文はカードのスレッド、または Dashboard で見られます: ${detail}`
      : "原文未確認。再取得するまで判断できません。" };
  }
  const { label, chat } = channelLabelOf(row);
  const app = chat
    ? findAppReplyButton(opts.messageBlocks) || (label === "LINE" ? { url: LINE_CHATS_URL, text: "LINEで返信" } : null)
    : null;
  const received = String(row.received_at || "");
  const view = buildFullTextView({
    meta: { id: row.id, channel: opts.channelId, message_ts: opts.messageTs },
    who: String(row.partner || row.from_email || "相手"),
    subject: String(row.subject || ""),
    from: String(row.from_email || ""),
    received: received ? received.replace("T", " ").slice(0, 16) : "",
    channelLabel: label,
    body: String(row.original_body || ""),
    bodyConfirmed: originalBodyConfirmed(row),
    canReply: originalBodyConfirmed(row) && !chat && String(row.status || "") !== "sent",
    app,
    detailUrl: detail,
  });
  const opened = await slackApi(bot, "views.open", { trigger_id: opts.triggerId, view });
  return opened.ok
    ? { kind: "modal_opened", text: "全文を開きました" }
    : { kind: "ephemeral", text: `全文を開けませんでした（${opened.error}）。Dashboard: ${detail}` };
}

/**
 * 全文モーダルの「返信する」（view_submission）: 同じ窓を返信モーダルに差し替える。
 * 本文が空なら差し替え後に下書きを作る（view.id は update 後も同じ）。
 */
export async function handleMaFullSubmit(payload: Record<string, unknown>): Promise<{
  view?: ReturnType<typeof buildReplyView>;
  error?: string;
  run?: () => Promise<void>;
}> {
  const view = (payload.view || {}) as Record<string, unknown>;
  const meta = parseMaModalMeta(String(view.private_metadata || ""));
  if (!meta) return { error: "対象 ID が不正です" };
  const row = await fetchMailActionTriage(meta.id);
  if (!row) return { error: "対象のメール要対応が見つかりません" };
  if (!canReplyWithFullText(row)) return { error: "原文未確認。再取得するまで判断できません。" };
  if (String(row.status || "") === "sent") return { error: "すでに送信済みです" };
  const prepared = prepareReplyModal(row, { channelId: meta.channel, messageTs: meta.message_ts });
  const viewId = String(view.id || "");
  const bot = (process.env.SLACK_BOT_TOKEN || "").trim();
  const compose = prepared.compose;
  return {
    view: prepared.view,
    run: compose && viewId && bot ? () => compose(bot, viewId) : undefined,
  };
}

/** view.state から入力値を拾う（本文・指示ブロックは版付き block_id） */
export function extractMaModalState(payload: Record<string, unknown>): MaModalState {
  const view = (payload.view || {}) as Record<string, unknown>;
  const state = (view.state || {}) as Record<string, unknown>;
  const values = (state.values || {}) as Record<
    string,
    Record<string, Record<string, unknown>>
  >;
  const out: MaModalState = { ...EMPTY_STATE, files: [] };
  for (const [blockId, block] of Object.entries(values)) {
    for (const [actionId, el] of Object.entries(block || {})) {
      if (actionId === "mail_reply_body" && blockId.startsWith("mail_reply_body_block")) {
        out.body = String(el.value || "").trim();
      } else if (actionId === "mail_reply_instr") {
        out.instruction = String(el.value || "").trim();
      } else if (actionId === "mail_reply_to") {
        out.to = String(el.value || "").trim();
      } else if (actionId === "mail_reply_from") {
        const sel = (el.selected_option || {}) as Record<string, unknown>;
        out.account = String(sel.value || "").trim();
      } else if (actionId === "mail_reply_fquery") {
        out.fileQuery = String(el.value || "").trim();
      } else if (actionId === "mail_reply_files") {
        const sel = (el.selected_options || []) as Array<Record<string, unknown>>;
        out.files = sel.map((o) => String(o.value || "")).filter(Boolean);
      }
    }
  }
  return out;
}

export function extractMaModalBody(payload: Record<string, unknown>): string {
  return extractMaModalState(payload).body;
}

/** 現在の本文ブロック id（入力エラーの表示先） */
export function maBodyBlockId(payload: Record<string, unknown>): string {
  const view = (payload.view || {}) as Record<string, unknown>;
  const values = ((view.state || {}) as Record<string, unknown>).values || {};
  return (
    Object.keys(values as Record<string, unknown>).find((k) =>
      k.startsWith("mail_reply_body_block"),
    ) || "mail_reply_body_block_v1"
  );
}

/**
 * モーダル内の「誤字脱字チェック」「指示で見直し」。
 * Slack には 3 秒以内に応答が要るため、点検中表示だけ先に出して本処理は後で views.update する。
 */
export function isMaModalAction(actionId: string): boolean {
  return (
    actionId === MA_MODAL_ACTION_IDS.proofread ||
    actionId === MA_MODAL_ACTION_IDS.revise ||
    actionId === MA_MODAL_ACTION_IDS.findFiles
  );
}

type ModalCtx = {
  bot: string;
  viewId: string;
  meta: MaModalMeta;
  version: number;
  who: string;
  inbound: string;
  materials: string[];
  candidates: MaterialCandidate[];
  state: MaModalState;
  /** 本文が空のときに下書きを作るための元メール情報 */
  row: NonNullable<Awaited<ReturnType<typeof fetchMailActionTriage>>>;
};

async function loadModalCtx(
  payload: Record<string, unknown>,
): Promise<ModalCtx | { error: string }> {
  const bot = (process.env.SLACK_BOT_TOKEN || "").trim();
  if (!bot) return { error: "SLACK_BOT_TOKEN 未設定" };
  const view = (payload.view || {}) as Record<string, unknown>;
  const viewId = String(view.id || "");
  const metaRaw = String(view.private_metadata || "");
  const meta = parseMaModalMeta(metaRaw);
  if (!viewId || !meta) return { error: "モーダル情報が不正です" };
  const row = await fetchMailActionTriage(meta.id);
  if (!row) return { error: "対象のメール要対応が見つかりません" };
  if (!canReplyWithFullText(row)) return { error: "原文未確認。再取得するまで判断できません。" };
  const inbound = isInquiryReminder(row) ? "こちらから送る催促です（相手の受信原文はありません）。" : String(row.original_body || "");
  return {
    bot,
    viewId,
    meta,
    version: metaVersion(metaRaw),
    who: String(row.partner || row.from_email || "相手"),
    inbound,
    materials: extractMaterialRequests(inbound),
    candidates: metaCandidates(metaRaw),
    state: extractMaModalState(payload),
    row,
  };
}

function viewFrom(
  ctx: ModalCtx,
  patch: Partial<ReplyViewInput> & { version: number },
) {
  return buildReplyView({
    meta: ctx.meta,
    who: ctx.who,
    inbound: ctx.inbound,
    state: ctx.state,
    materials: ctx.materials,
    candidates: ctx.candidates,
    ...patch,
  });
}

export async function handleMaModalAction(opts: {
  actionId: string;
  payload: Record<string, unknown>;
}): Promise<{ run: () => Promise<void> } | { error: string }> {
  const ctx = await loadModalCtx(opts.payload);
  if ("error" in ctx) return ctx;
  // 押した回数を private_metadata に持ち回り、送信時に判断ログへ
  const counter =
    opts.actionId === MA_MODAL_ACTION_IDS.proofread
      ? "pr"
      : opts.actionId === MA_MODAL_ACTION_IDS.revise
        ? "rv"
        : "ff";
  ctx.meta = { ...ctx.meta, [counter]: (ctx.meta[counter] || 0) + 1 };
  const { bot, viewId, state, version } = ctx;
  const update = (view: Record<string, unknown>) =>
    slackApi(bot, "views.update", { view_id: viewId, view });

  if (opts.actionId === MA_MODAL_ACTION_IDS.findFiles) {
    const terms = searchTermsFromItems(state.fileQuery ? [] : ctx.materials, state.fileQuery);
    if (!terms.length) {
      // 検索語欄を出して入力を促す
      await update(
        viewFrom(ctx, {
          version: version + 1,
          showFileQuery: true,
          notice: "⚠️ 依頼品目が見つかりませんでした。資料の検索語を入れて、もう一度「📎 資料を探す」",
        }),
      );
      return { run: async () => {} };
    }
    const busyVersion = version + 1;
    await update(
      viewFrom(ctx, { version: busyVersion, busy: true, notice: `⏳ 資料を探しています（${terms.join("・")}）…` }),
    );
    return {
      run: async () => {
        const found = await searchMaterialFiles(terms);
        // 既に選んだものは残し、新しい候補を後ろに足す（最大10件）
        const kept = ctx.candidates.filter((c) => state.files.includes(candidateValue(c)));
        const merged = [...kept];
        for (const c of found.candidates) {
          if (merged.length >= 10) break;
          if (!merged.some((m) => m.s === c.s && m.id === c.id)) merged.push(c);
        }
        let notice = merged.length
          ? `📎 候補 ${found.candidates.length} 件（検索語: ${terms.join("・")}）。添付するものにチェックして「送信」`
          : `📎 見つかりませんでした（検索語: ${terms.join("・")}）。検索語を変えてもう一度どうぞ`;
        if (found.notes.length) notice += `\n${found.notes.map((n) => `⚠️ ${n}`).join("\n")}`;
        await update(
          viewFrom(ctx, {
            version: busyVersion + 1,
            candidates: merged,
            state: { ...state, fileQuery: state.fileQuery || terms.join(" ") },
            notice,
          }),
        );
      },
    };
  }

  const mode = opts.actionId === MA_MODAL_ACTION_IDS.proofread ? "proofread" : "revise";

  // 本文が空なら、指示の有無にかかわらず、やり取り履歴と届いたメール（＋指示）から下書きを作る
  if (mode === "revise" && !state.body.trim()) {
    const busyVersion = version + 1;
    await update(
      viewFrom(ctx, {
        version: busyVersion,
        busy: true,
        notice: "⏳ これまでのやり取りを踏まえて下書きを作成中…（1分ほど）",
      }),
    );
    return {
      run: async () => {
        const row = ctx.row;
        const history = await retrieveYoritooriForAsk({
          lane: row.lane,
          title: row.subject,
          summary: row.summary,
          payload: { ...(row.payload || {}), partner: row.partner, folder: row.folder },
        }).catch(() => null);
        const result = await composeDraft({
          who: ctx.who,
          subject: String(row.subject || ""),
          inbound: ctx.inbound,
          history: history?.ok ? history.promptBlock : "",
          materials: ctx.materials,
          instruction: state.instruction,
        });
        let next = state;
        let notice: string;
        if (result.ok) {
          next = { ...state, body: result.text, instruction: "" };
          await saveMailActionDraft(ctx.meta.id, result.text, "slack_revise_empty").catch(() => {});
          notice = state.instruction
            ? "✍️ 指示とこれまでのやり取りを踏まえた下書きです。確認・修正してから「送信」"
            : "✍️ これまでのやり取りを踏まえた下書きです。確認・修正してから「送信」";
        } else {
          notice = `❌ 下書きを作れませんでした（${result.error}）。本文を入力して送信できます`;
        }
        await update(viewFrom(ctx, { version: busyVersion + 1, state: next, notice }));
      },
    };
  }

  if (mode === "revise" && !state.instruction) {
    await update(
      viewFrom(ctx, {
        version: version + 1,
        notice: "⚠️ 見直し指示を入力してから「指示で見直し」を押してください",
      }),
    );
    return { run: async () => {} };
  }

  const busyVersion = version + 1;
  await update(
    viewFrom(ctx, {
      version: busyVersion,
      busy: true,
      notice: mode === "proofread" ? "⏳ 誤字脱字をチェック中…" : "⏳ 指示どおり見直し中…",
    }),
  );

  return {
    run: async () => {
      const result =
        mode === "proofread"
          ? await proofreadDraft(state.body)
          : await reviseDraft(state.body, state.instruction);
      let notice: string;
      let next = state;
      if (!result.ok) {
        notice = `❌ ${mode === "proofread" ? "誤字脱字チェック" : "見直し"}に失敗しました: ${result.error}（本文はそのままです）`;
      } else {
        next = { ...state, body: result.text, instruction: mode === "revise" ? "" : state.instruction };
        const label = mode === "proofread" ? "✅ 誤字脱字チェック済み" : "✅ 見直し済み";
        notice = result.changes.length
          ? `${label}（${result.changes.length}件）\n` +
            result.changes.map((c) => `• ${c}`).join("\n")
          : `${label} — ${mode === "proofread" ? "直す箇所はありませんでした" : "本文を更新しました"}`;
        notice += "\n内容を確認して、必要なら直接直してから「送信」";
      }
      await update(viewFrom(ctx, { version: busyVersion + 1, state: next, notice }));
    },
  };
}

/** 選んだ添付（od:/gd: 値）を参照に直す */
export function maSelectedFiles(state: { files: string[] }) {
  return state.files
    .map(parseCandidateValue)
    .filter((x): x is NonNullable<ReturnType<typeof parseCandidateValue>> => Boolean(x));
}

/**
 * 添付ありの送信。ファイル取得に時間がかかるので、すぐ「送信中」に切り替えて後で送る。
 * 失敗したら入力内容を保ったままフォームに戻す。
 */
export async function prepareMaModalSubmitWithFiles(
  payload: Record<string, unknown>,
): Promise<{ view: Record<string, unknown>; run: () => Promise<void> } | { error: string }> {
  const ctx = await loadModalCtx(payload);
  if ("error" in ctx) return ctx;
  const refs = maSelectedFiles(ctx.state);
  const names = ctx.candidates
    .filter((c) => ctx.state.files.includes(candidateValue(c)))
    .map((c) => `• ${c.n}`);
  const sendingView = {
    type: "modal",
    callback_id: `${MA_MODAL_CALLBACK}_sending`,
    title: { type: "plain_text", text: "メール返信" },
    close: { type: "plain_text", text: "閉じる" },
    blocks: [
      {
        type: "section",
        text: {
          type: "mrkdwn",
          text: `⏳ 添付 ${refs.length} 件を付けて送信しています…\n${names.join("\n")}`.slice(0, 2900),
        },
      },
    ],
  };
  return {
    view: sendingView,
    run: async () => {
      const result = await handleMaModalSubmit({
        triageId: ctx.meta.id,
        body: ctx.state.body,
        to: ctx.state.to,
        account: ctx.state.account,
        attachments: refs,
        channelId: ctx.meta.channel,
        messageTs: ctx.meta.message_ts,
        timing: maTimingFromMeta(ctx.meta),
      });
      const view = result.ok
        ? {
            type: "modal",
            callback_id: `${MA_MODAL_CALLBACK}_done`,
            title: { type: "plain_text", text: "メール返信" },
            close: { type: "plain_text", text: "閉じる" },
            blocks: maDoneBlocks("返信を送信しました", result.text, true),
          }
        : viewFrom(ctx, {
            version: ctx.version + 1,
            notice: `❌ 送信できませんでした: ${result.text}`,
          });
      await slackApi(ctx.bot, "views.update", { view_id: ctx.viewId, view });
    },
  };
}

export async function handleMaModalSubmit(opts: {
  triageId: string;
  body: string;
  to?: string;
  account?: string;
  attachments?: Array<{ s: "od" | "gd"; id: string }>;
  /** エラー表示先の本文ブロック（版付き） */
  bodyBlockId?: string;
  channelId?: string;
  messageTs?: string;
  timing?: ReturnType<typeof maTimingFromMeta>;
}): Promise<{
  ok: boolean;
  text: string;
  errors?: Record<string, string>;
}> {
  if (!opts.body.trim()) {
    return {
      ok: false,
      text: "本文が空です",
      errors: { [opts.bodyBlockId || "mail_reply_body_block_v1"]: "返信本文を入力してください" },
    };
  }
  const result = await applyMailActionSlack(opts.triageId, "reply", {
    body: opts.body,
    to: opts.to,
    account: opts.account,
    attachments: opts.attachments,
    source: "slack_modal",
    timing: opts.timing,
  });
  if (!result.ok) {
    const onTo = /宛先/.test(result.message);
    return {
      ok: false,
      text: result.message,
      errors: onTo
        ? { mail_reply_to_block: result.message.slice(0, 100) }
        : { [opts.bodyBlockId || "mail_reply_body_block_v1"]: result.message.slice(0, 100) },
    };
  }
  const bot = (process.env.SLACK_BOT_TOKEN || "").trim();
  if (bot && opts.channelId && opts.messageTs) {
    await fetch("https://slack.com/api/chat.update", {
      method: "POST",
      headers: {
        Authorization: `Bearer ${bot}`,
        "Content-Type": "application/json; charset=utf-8",
      },
      body: JSON.stringify({
        channel: opts.channelId,
        ts: opts.messageTs,
        text: `✅ ${result.message}`,
        blocks: withLoggedLine(
          maDoneBlocks("返信を送信しました", result.message, true),
          await weekDecisionCount(),
        ),
      }),
    });
  }
  return { ok: true, text: result.message };
}

export async function handleMaBlockAction(opts: {
  action: MaButtonAction;
  triageId: string;
  triggerId?: string;
  channelId?: string;
  messageTs?: string;
  /** 押されたカードのブロック（チャットの「○○で返信」URL を引き継ぐ） */
  messageBlocks?: unknown;
  /** カードがスレッド内ならその親の ts（返信案の本文を同じスレッドに出す） */
  messageThreadTs?: string;
  /** 押した人（Slack user id。iMessage 送信の記録用） */
  userId?: string;
}): Promise<{
  kind: "replace" | "delete" | "ephemeral" | "modal_opened" | "error";
  text: string;
  blocks?: ReturnType<typeof maDoneBlocks>;
  slack_deleted?: boolean;
  /** 応答後に走らせる処理（下書き作成） */
  run?: () => Promise<void>;
}> {
  const { action, triageId, triggerId, channelId, messageTs } = opts;
  // 出し先を直すだけ（返信・見送りの判断ではない）
  if (isMaMgmtAction(action)) {
    const r = await handleMaMgmtAction(action, triageId);
    return { kind: r.kind, text: r.text, blocks: r.blocks as ReturnType<typeof maDoneBlocks> | undefined };
  }
  if (action !== "full") {
    const original = await fetchMailActionTriage(triageId);
    if (!original || !mailDecisionAllowed(original) || (action === "reply" && !canReplyWithFullText(original))) return { kind: "ephemeral", text: "原文未確認。再取得するまで判断できません。" };
  }

  if (action === "prep") {
    return startMaterialPrep({ triageId, channelId, messageTs });
  }
  // ［🎨 ディオに依頼］と、ディオの案の［送る］［直す］［見送る］
  if (isMaDioAction(action)) {
    const r = await handleMaDioAction({
      action,
      triageId,
      triggerId,
      channelId,
      messageTs,
      messageThreadTs: opts.messageThreadTs,
      messageBlocks: opts.messageBlocks,
      userId: opts.userId,
    });
    return { kind: r.kind, text: r.text, blocks: r.blocks as ReturnType<typeof maDoneBlocks> | undefined };
  }
  if (action === "chatdraft") {
    return startChatDraft({
      triageId,
      channelId,
      messageTs,
      messageBlocks: opts.messageBlocks,
      threadTs: opts.messageThreadTs,
    });
  }

  // ［📤 iMessageで送る］→ 確認ダイアログの「送信する」= 1通ごとの了承。送るのは Mac の係
  if (action === "imsend") {
    const q = await enqueueImessageSend(triageId, {
      requestedBy: opts.userId,
      slackChannel: channelId,
      slackTs: messageTs,
    });
    if (!q.ok) return { kind: "ephemeral", text: `❌ ${q.message}` };
    return {
      kind: "replace",
      text: `iMessage 送信待ち（${q.who}）`,
      blocks: imsendQueuedBlocks({ who: q.who, handle: q.handle, draft: q.body }) as ReturnType<typeof maDoneBlocks>,
    };
  }

  if (action === "full") {
    return openFullTextModal({ triageId, triggerId, channelId, messageTs, messageBlocks: opts.messageBlocks });
  }

  if (action === "reply") {
    const row = await fetchMailActionTriage(triageId);
    if (!row) {
      return { kind: "error", text: "対象のメール要対応が見つかりません" };
    }
    const bot = (process.env.SLACK_BOT_TOKEN || "").trim();
    if (bot && triggerId) {
      const prepared = prepareReplyModal(row, { channelId, messageTs });
      const opened = await slackApi(bot, "views.open", { trigger_id: triggerId, view: prepared.view });
      if (opened.ok) {
        const viewId = opened.viewId;
        if (!prepared.compose || !viewId) {
          return { kind: "modal_opened", text: "返信モーダルを開きました" };
        }
        const compose = prepared.compose;
        return {
          kind: "modal_opened",
          text: "返信モーダルを開きました（下書き作成中）",
          run: () => compose(bot, viewId),
        };
      }
      return {
        kind: "ephemeral",
        text: `モーダルを開けませんでした（${opened.error}）。編集ページ: ${maActionUrl(triageId, "reply")}`,
      };
    }
    return {
      kind: "ephemeral",
      text: `返信ページを開いてください: ${maActionUrl(triageId, "reply")}`,
    };
  }

  const result = await applyMailActionSlack(triageId, action, {
    source: "slack_block_actions",
    keepCard: Boolean(channelId && messageTs),
  });

  // 見送り成功 → 返信案の「本文だけ」メッセージは消す（古い案を残さない）
  if (action === "skip" && result.ok) await removeChatDraftMsg(triageId).catch(() => {});

  // 見送り成功 → カードを1行に縮め、理由タグ（任意）と送り手の確認を出す
  if (action === "skip" && result.ok) {
    if (!channelId || !messageTs) {
      return { kind: "delete", text: result.message, slack_deleted: result.slack_deleted };
    }
    const row = await fetchMailActionTriage(triageId);
    return {
      kind: "replace",
      text: result.message,
      blocks: maSkipFollowupBlocks({
        id: triageId,
        who: String(row?.partner || row?.from_email || ""),
        weekCount: await weekDecisionCount(),
        askMute: result.mute_ask || null,
      }) as ReturnType<typeof maDoneBlocks>,
    };
  }

  // Todoist 登録成功 → 結果の1行に理由タグ（任意）を添える
  if (action === "todoist" && result.ok && channelId && messageTs) {
    const row = await fetchMailActionTriage(triageId);
    return {
      kind: "replace",
      text: result.message,
      blocks: maLaterFollowupBlocks({
        id: triageId,
        who: String(row?.partner || row?.from_email || ""),
        detail: result.message,
        weekCount: await weekDecisionCount(),
      }) as ReturnType<typeof maDoneBlocks>,
    };
  }

  const title =
    action === "done"
      ? result.ok
        ? "返信済み"
        : "返信済みの記録に失敗"
      : result.ok
        ? "Todoist 登録"
        : "Todoist 登録失敗";
  return {
    kind: result.ok ? "replace" : "error",
    text: result.message,
    blocks: result.ok
      ? withLoggedLine(maDoneBlocks(title, result.message, true), await weekDecisionCount())
      : maDoneBlocks(title, result.message, false),
  };
}

/** カードの「○○で返信」URL ボタン（action_id=mail_action_open_app）を拾う */
export function findAppReplyButton(blocks: unknown): { url: string; text: string } | null {
  if (!Array.isArray(blocks)) return null;
  for (const b of blocks) {
    const els = (b as { elements?: unknown })?.elements;
    if (!Array.isArray(els)) continue;
    for (const e of els) {
      const el = e as { action_id?: string; url?: string; text?: { text?: string } };
      if (el?.action_id === "mail_action_open_app" && el.url) {
        return { url: el.url, text: String(el.text?.text || "アプリで返信") };
      }
    }
  }
  return null;
}

/** LINE はトーク一覧を開く（個人トークを外から直接開く URL は LINE に無い） */
export const LINE_CHATS_URL = "https://line.me/R/nv/chat";

/** 返信案つきのチャットカード: 案（コピー用）＋［○○で返信］［返信済みにする］［作り直す］［見送り］ */
export function maChatDraftBlocks(input: {
  id: string;
  who: string;
  channel: string;
  draft: string;
  error?: string;
  app?: { url: string; text: string } | null;
  /** iMessage: 本文入りでメッセージ app を開くページ（/api/g/sms/{id}） */
  smsUrl?: string | null;
  /** 同じスレッドに「案の本文だけ」のメッセージを出せたか（案内文を変える） */
  plainPosted?: boolean;
  /** iMessage の宛先が名簿で1つに決まる時だけ［📤 iMessageで送る］を出す */
  imsendHandle?: string | null;
}): Array<Record<string, unknown>> {
  const head = `✍️ *${input.channel}の返信案*（${input.who.slice(0, 40)}）`;
  const text = input.draft.trim()
    ? `${head}\n\`\`\`${input.draft.trim().slice(0, 2600)}\`\`\``
    : `${head}\n❌ 返信案を作れませんでした（${input.error || "不明"}）。「作り直す」でもう一度どうぞ`;
  const elements: Array<Record<string, unknown>> = [];
  const sms = Boolean(input.smsUrl && input.draft.trim());
  if (sms) {
    elements.push({
      type: "button",
      text: { type: "plain_text", text: "iMessageで開く", emoji: true },
      style: "primary",
      url: input.smsUrl,
      action_id: "mail_action_open_sms",
    });
  }
  if (input.imsendHandle && input.draft.trim()) {
    elements.push(imsendButton({ id: input.id, who: input.who, draft: input.draft, handle: input.imsendHandle }));
  }
  if (input.app && !sms) {
    elements.push({
      type: "button",
      text: { type: "plain_text", text: input.app.text, emoji: true },
      style: "primary",
      url: input.app.url,
      action_id: "mail_action_open_app",
    });
  }
  elements.push(
    {
      type: "button",
      text: { type: "plain_text", text: "返信済みにする", emoji: true },
      action_id: MA_ACTION_IDS.done,
      value: `ma:done:${input.id}`,
    },
    {
      type: "button",
      text: { type: "plain_text", text: "📄 全文を見る", emoji: true },
      action_id: MA_ACTION_IDS.full,
      value: `ma:full:${input.id}`,
    },
    {
      type: "button",
      text: { type: "plain_text", text: "作り直す", emoji: true },
      action_id: MA_ACTION_IDS.chatdraft,
      value: `ma:chatdraft:${input.id}`,
    },
    {
      type: "button",
      text: { type: "plain_text", text: "見送り", emoji: true },
      style: "danger",
      action_id: MA_ACTION_IDS.skip,
      value: `ma:skip:${input.id}`,
    },
  );
  const howTo = chatDraftHowTo({
    channel: input.channel,
    appText: input.app?.text,
    sms,
    plainPosted: Boolean(input.plainPosted && input.draft.trim()),
    imsend: Boolean(input.imsendHandle && input.draft.trim()),
  });
  return [
    { type: "section", text: { type: "mrkdwn", text: text.slice(0, 2900) } },
    { type: "context", elements: [{ type: "mrkdwn", text: howTo }] },
    { type: "actions", elements },
  ];
}

/**
 * チャット（LINE／Chatwork）の「✍️ 返信案を作る」: すぐ「作成中」に差し替え、
 * やり取り履歴を踏まえた短い返信案を作ってカードに出す。送信は本人がアプリで行う。
 */
async function startChatDraft(opts: {
  triageId: string;
  channelId?: string;
  messageTs?: string;
  messageBlocks?: unknown;
  threadTs?: string;
}): Promise<{
  kind: "replace" | "error";
  text: string;
  blocks?: ReturnType<typeof maDoneBlocks>;
  run?: () => Promise<void>;
}> {
  const { triageId, channelId, messageTs } = opts;
  const bot = (process.env.SLACK_BOT_TOKEN || "").trim();
  const row = await fetchMailActionTriage(triageId);
  if (!row) return { kind: "error", text: "対象の要対応が見つかりません" };
  const who = String(row.partner || row.from_email || "相手");
  const channelRaw = String(row.channel || "");
  const channel = channelRaw.startsWith("Chatwork") ? "Chatwork" : channelRaw.startsWith("LINE") ? "LINE" : channelRaw || "チャット";
  const app =
    findAppReplyButton(opts.messageBlocks) ||
    (channel === "LINE" ? { url: LINE_CHATS_URL, text: "LINEで返信" } : null);
  const busy = [
    {
      type: "section",
      text: { type: "mrkdwn" as const, text: `⏳ *${channel}の返信案を作っています…*（${who.slice(0, 40)}）\n1分ほどでこのカードに案が出ます（Macの定額AIで作成）。` },
    },
  ];
  return {
    kind: "replace",
    text: "返信案を作っています…",
    blocks: busy as ReturnType<typeof maDoneBlocks>,
    run: async () => {
      const inbound = String(row.original_body || row.summary || "");
      const history = await retrieveYoritooriForAsk({
        lane: row.lane,
        title: row.subject,
        summary: row.summary,
        payload: { ...(row.payload || {}), partner: row.partner, folder: row.folder },
      }).catch(() => null);
      const draft = inbound.trim()
        ? await composeDraft({
            who,
            subject: String(row.subject || ""),
            inbound,
            history: history?.ok ? history.promptBlock : "",
            chat: channel,
          }).catch((e) => ({ ok: false as const, error: String(e) }))
        : { ok: false as const, error: "届いたメッセージの本文がありません" };
      if (draft.ok) {
        await saveMailActionPrep(triageId, { draft: draft.text, candidates: [], terms: [] }).catch(() => {});
      }
      // iPhone で本文だけコピーできるよう、同じスレッドに「案の本文だけ」を出す（作り直しは差し替え）
      let plainPosted = false;
      if (bot && channelId && messageTs) {
        plainPosted = await upsertChatDraftMsg({
          bot,
          triageId,
          channelId,
          threadTs: opts.threadTs || messageTs,
          draft: draft.ok ? draft.text : "",
        }).catch(() => false);
      }
      let smsLink: string | null = null;
      let imsendHandle: string | null = null;
      if (draft.ok && isImessageChannel(channelRaw)) {
        const phones = await loadPartyPhones(row.folder).catch(() => [] as string[]);
        const sig = phones.length ? signLink("mail", `ma:${triageId}:sms`) : "";
        if (sig) smsLink = `${dashboardBase()}/api/g/sms/${encodeURIComponent(triageId)}?s=${encodeURIComponent(sig)}`;
        // 段階2: 宛先が1つに決まる時だけ Slack から送れる（JARVIS_IMESSAGE_SEND=0 で出さない）
        if (phones.length === 1 && (process.env.JARVIS_IMESSAGE_SEND || "1").trim() !== "0") imsendHandle = phones[0];
      }
      const blocks = maChatDraftBlocks({
        id: triageId,
        who,
        channel,
        draft: draft.ok ? draft.text : "",
        error: draft.ok ? undefined : draft.error,
        app,
        smsUrl: smsLink,
        plainPosted,
        imsendHandle,
      });
      if (bot && channelId && messageTs) {
        await slackApi(bot, "chat.update", {
          channel: channelId,
          ts: messageTs,
          text: `${channel}の返信案（${who}）`,
          blocks,
        });
      }
    },
  };
}

/**
 * 返信案の「本文だけ」メッセージを出す／差し替える。案が無ければ前の分を消す。
 * 前の分は消して出し直す。場所は payload.chat_draft_msg。
 */
async function upsertChatDraftMsg(opts: {
  bot: string;
  triageId: string;
  channelId: string;
  threadTs: string;
  draft: string;
}): Promise<boolean> {
  const { bot, triageId, channelId, threadTs } = opts;
  const row = await fetchMailActionTriage(triageId);
  const prev = chatDraftMsgRef(row?.payload);
  const draft = opts.draft.trim();
  if (!draft) {
    if (prev) await removeChatDraftMsg(triageId).catch(() => {});
    return false;
  }
  // chat.update は mrkdwn を切れないので、前の分は消して出し直す（スレッドの一番下に新しい案）
  if (prev) await slackApi(bot, "chat.delete", { channel: prev.channel, ts: prev.ts }).catch(() => null);
  const posted = await slackApi(bot, "chat.postMessage", { channel: channelId, thread_ts: threadTs, ...plainDraftMessage(draft) });
  if (!posted.ok || !posted.ts) {
    if (prev) await saveChatDraftMsgRef(triageId, null).catch(() => {});
    return false;
  }
  await saveChatDraftMsgRef(triageId, { channel: posted.channel || channelId, ts: posted.ts }).catch(() => {});
  return true;
}

/** 返信案の「本文だけ」メッセージを消し、payload からも外す（見送り・案が作れなかった時） */
async function removeChatDraftMsg(triageId: string): Promise<void> {
  const bot = (process.env.SLACK_BOT_TOKEN || "").trim();
  const row = await fetchMailActionTriage(triageId);
  const prev = chatDraftMsgRef(row?.payload);
  if (!prev) return;
  if (bot) await slackApi(bot, "chat.delete", { channel: prev.channel, ts: prev.ts }).catch(() => null);
  await saveChatDraftMsgRef(triageId, null);
}

/** 「過去資料で回答案」で保存した候補（payload.material_candidates） */
function storedCandidates(payload: unknown): MaterialCandidate[] {
  const raw = (payload as Record<string, unknown> | null)?.material_candidates;
  if (!Array.isArray(raw)) return [];
  return raw
    .map((x) => x as MaterialCandidate)
    .filter((x) => x && (x.s === "od" || x.s === "gd") && typeof x.id === "string" && typeof x.n === "string")
    .slice(0, 10);
}

/** 準備できたカード: 候補・下書きの頭・Todoist・［返信する］［見送り］ */
export function maPrepResultBlocks(input: {
  id: string;
  who: string;
  candidates: MaterialCandidate[];
  terms: string[];
  draft: string;
  draftError?: string;
  todoistUrl?: string;
  notes?: string[];
}): Array<Record<string, unknown>> {
  const lines: string[] = [`📎 *過去資料で回答案を用意しました*（${input.who.slice(0, 40)}）`];
  if (input.candidates.length) {
    lines.push(`*資料の候補 ${input.candidates.length} 件*（返信画面でチェックすると添付できます）`);
    for (const c of input.candidates.slice(0, 5)) {
      const meta = [SOURCE_LABEL[c.s], (c.m || "").slice(0, 10)].filter(Boolean).join("・");
      lines.push(`• ${c.n.slice(0, 60)}（${meta}）`);
    }
    if (input.candidates.length > 5) lines.push(`…ほか ${input.candidates.length - 5} 件`);
  } else if (input.terms.length) {
    lines.push(`過去の資料は見つかりませんでした（探した語: ${input.terms.join("・")}）。返信画面の「📎 資料を探す」で語を変えて探せます`);
  } else {
    lines.push("メールから資料名を拾えなかったので、資料探しはしていません（返信画面の「📎 資料を探す」で探せます）");
  }
  for (const n of input.notes || []) lines.push(`⚠️ ${n}`);
  if (input.draft.trim()) {
    const head = input.draft.trim().replace(/\n{2,}/g, "\n").slice(0, 300);
    lines.push(`*回答案（冒頭）*\n>${head.replace(/\n/g, "\n>")}${input.draft.trim().length > 300 ? "…" : ""}`);
  } else if (input.draftError) {
    lines.push(`❌ 回答案は作れませんでした（${input.draftError}）。返信画面で「指示で見直し」から作れます`);
  }
  const blocks: Array<Record<string, unknown>> = [
    { type: "section", text: { type: "mrkdwn", text: lines.join("\n").slice(0, 2900) } },
  ];
  if (input.todoistUrl) {
    blocks.push({
      type: "context",
      elements: [{ type: "mrkdwn", text: `🗂 忘れないよう Todoist にも入れました（返信すると自動で閉じます）: ${input.todoistUrl}` }],
    });
  }
  blocks.push({
    type: "actions",
    elements: [
      {
        type: "button",
        text: { type: "plain_text", text: "返信する", emoji: true },
        style: "primary",
        action_id: MA_ACTION_IDS.reply,
        value: `ma:reply:${input.id}`,
      },
      {
        type: "button",
        text: { type: "plain_text", text: "📄 全文を見る", emoji: true },
        action_id: MA_ACTION_IDS.full,
        value: `ma:full:${input.id}`,
      },
      {
        type: "button",
        text: { type: "plain_text", text: "見送り", emoji: true },
        style: "danger",
        action_id: MA_ACTION_IDS.skip,
        value: `ma:skip:${input.id}`,
      },
    ],
  });
  return blocks;
}

/**
 * 「資料を集めて後回し」: すぐ「準備中」に差し替え、後で
 * ① Todoist に入れる（忘れ防止。返信したら閉じる）② 過去資料を OneDrive / Google Drive で探す
 * ③ やり取り履歴＋候補で回答案を作る ④ カードを「返信する」付きに差し替える。
 * 新しい資料は作らない（既にあるファイルを探すだけ）。
 */
async function startMaterialPrep(opts: {
  triageId: string;
  channelId?: string;
  messageTs?: string;
}): Promise<{
  kind: "replace" | "error";
  text: string;
  blocks?: ReturnType<typeof maDoneBlocks>;
  run?: () => Promise<void>;
}> {
  const { triageId, channelId, messageTs } = opts;
  const bot = (process.env.SLACK_BOT_TOKEN || "").trim();
  const row = await fetchMailActionTriage(triageId);
  if (!row) return { kind: "error", text: "対象のメール要対応が見つかりません" };
  if (String(row.status || "") === "sent") return { kind: "error", text: "すでに送信済みです" };
  const who = String(row.partner || row.from_email || "相手");
  const busy = maDoneBlocks(
    "過去の資料を探して回答案を作っています…",
    "30秒ほどでこのカードが「返信する」付きに変わります。Todoist にも入れておきます。",
    true,
  ).map((b) => ({ ...b, text: { ...b.text, text: b.text.text.replace("✅", "⏳") } }));

  return {
    kind: "replace",
    text: "過去の資料を探して回答案を作っています…",
    blocks: busy as ReturnType<typeof maDoneBlocks>,
    run: async () => {
      const todo = await applyMailActionSlack(triageId, "todoist", {
        source: "slack_prep",
        keepCard: true,
      }).catch((e) => ({ ok: false, message: String(e), todoist_url: undefined }));
      const inbound = String(row.original_body || "");
      const materials = extractMaterialRequests(inbound);
      let terms = searchTermsFromItems(materials);
      if (!terms.length) terms = documentTermsFromText(inbound);
      const [found, history] = await Promise.all([
        terms.length
          ? searchMaterialFiles(terms).catch((e) => ({
              candidates: [] as MaterialCandidate[],
              notes: [`資料を探せませんでした（${e instanceof Error ? e.message : e}）`],
            }))
          : Promise.resolve({ candidates: [] as MaterialCandidate[], notes: [] as string[] }),
        retrieveYoritooriForAsk({
          lane: row.lane,
          title: row.subject,
          summary: row.summary,
          payload: { ...(row.payload || {}), partner: row.partner, folder: row.folder },
        }).catch(() => null),
      ]);
      const cands = found.candidates.slice(0, 10);
      const instruction = cands.length
        ? `手元の過去資料に次の候補がある: ${cands.slice(0, 5).map((c) => c.n).join("、")}。` +
          "該当する資料を添付してお送りする前提で書く。ただし確実に揃うと言い切らず、足りないものは「確認のうえ追ってお送りします」とする。新しい資料を作る約束はしない。"
        : materials.length
          ? "手元の過去資料では見つからなかった。資料は確認のうえ追ってお送りする旨を書く。新しい資料を作る約束はしない。"
          : "";
      const draft = inbound.trim()
        ? await composeDraft({
            who,
            subject: String(row.subject || ""),
            inbound,
            history: history?.ok ? history.promptBlock : "",
            materials,
            instruction,
          }).catch((e) => ({ ok: false as const, error: String(e) }))
        : { ok: false as const, error: "元のメール本文がありません" };
      await saveMailActionPrep(triageId, {
        draft: draft.ok ? draft.text : "",
        candidates: cands,
        terms,
      }).catch(() => {});
      const todoUrl =
        todo.ok && "todoist_url" in todo ? String(todo.todoist_url || "") : "";
      const notes = [...found.notes];
      if (!todo.ok) notes.push(`Todoist に入れられませんでした（${todo.message}）`);
      const blocks = maPrepResultBlocks({
        id: triageId,
        who,
        candidates: cands,
        terms,
        draft: draft.ok ? draft.text : "",
        draftError: draft.ok ? undefined : draft.error,
        todoistUrl: todoUrl || undefined,
        notes,
      });
      if (bot && channelId && messageTs) {
        await slackApi(bot, "chat.update", {
          channel: channelId,
          ts: messageTs,
          text: `過去資料で回答案を用意しました（${who}）`,
          blocks,
        });
      }
    },
  };
}

function withLoggedLine(blocks: ReturnType<typeof maDoneBlocks>, weekCount: number | null) {
  return [
    ...blocks,
    { type: "context", elements: [{ type: "mrkdwn", text: loggedLine(weekCount) }] },
  ] as unknown as ReturnType<typeof maDoneBlocks>;
}

/**
 * 見送り後のカードで押された理由タグ／送り手の確認。
 * 返すブロックで元カードを置き換える。
 */
export async function handleMaFollowupAction(
  value: string,
): Promise<{ text: string; blocks: Array<Record<string, unknown>> } | null> {
  const reason = parseMaReasonValue(value);
  if (reason) {
    const tagged = await tagSkipReason(reason.id, reason.tag);
    if (reason.tag in MA_LATER_TAGS) {
      const laterTag = reason.tag as MaLaterTag;
      return {
        text: `後回しの理由: ${laterTag}`,
        blocks: maLaterFollowupBlocks({
          id: reason.id,
          who: tagged.who,
          detail: tagged.todoistUrl ? `Todoist に登録しました: ${tagged.todoistUrl}` : "Todoist に登録しました",
          weekCount: await weekDecisionCount(),
          tagged: laterTag,
        }),
      };
    }
    const skipTag = reason.tag as MaReasonTag;
    const ask = tagged.fromEmail ? await isMuteAskPending(tagged.fromEmail) : { pending: false, skips: 0 };
    return {
      text: `見送りの理由: ${skipTag}`,
      blocks: maSkipFollowupBlocks({
        id: reason.id,
        who: tagged.who,
        weekCount: await weekDecisionCount(),
        tagged: skipTag,
        askMute: ask.pending ? { skips: ask.skips } : null,
      }),
    };
  }
  const mute = parseMaMuteValue(value);
  if (mute) {
    const res = await decideSenderMute(mute.id, mute.choice);
    const row = await fetchMailActionTriage(mute.id);
    const tags = (row?.payload as Record<string, unknown> | null)?.skip_reason_tags;
    const tag = Array.isArray(tags) && tags.length ? (String(tags[0]) as MaReasonTag) : null;
    return {
      text: res.ok ? "送り手の扱いを記録しました" : "送り手の扱いを記録できませんでした",
      blocks: maSkipFollowupBlocks({
        id: mute.id,
        who: res.who,
        weekCount: await weekDecisionCount(),
        tagged: tag && tag in MA_REASON_TAGS ? tag : null,
        muteDone: res.ok ? mute.choice : null,
      }),
    };
  }
  return null;
}
