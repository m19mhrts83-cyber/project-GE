/**
 * 116 メール要対応 →「ディオに依頼」（空室対策のメール・2026-12-23 松野さん依頼・アイテム593）。
 *
 * 流れ:
 *   1. カードの［🎨 ディオに依頼］→ triage_items.payload.dio を queued にする（ここ）
 *   2. Mac の係（scripts/jarvis_mail_action_dio.py worker）が Orca のボットへ渡す（handed）
 *   3. ボットが案を作り、同じ係の propose で Gmail の下書き＋同じスレッドに案を出す（proposed）
 *   4. 松野さんが［送る］（確認ダイアログ＝1通ごとの了承）／［直す］／［見送る］
 * 自動では送らない。送るのは［送る］を押したその1通だけ。
 *
 * ここは純粋関数だけ（テストから直接読む）。設定の正は config/mail_action_dio.yaml。
 * 【差し替え】呼び名を変える時は DIO_NICKNAME と yaml の bot.nickname を揃える。
 */

export const DIO_NICKNAME = "ディオ";

export const MA_DIO_ACTION_IDS = {
  dio: "mail_action_dio",
  diosend: "mail_action_dio_send",
  diorevise: "mail_action_dio_revise",
  dioskip: "mail_action_dio_skip",
} as const;

export type MaDioAction = keyof typeof MA_DIO_ACTION_IDS;

export const MA_DIO_REVISE_CALLBACK = "mail_action_dio_revise_modal";
export const MA_DIO_REVISE_BLOCK = "ma_dio_revise_block";
export const MA_DIO_REVISE_INPUT = "ma_dio_revise_note";

export function isMaDioAction(s: string): s is MaDioAction {
  return Object.prototype.hasOwnProperty.call(MA_DIO_ACTION_IDS, s);
}

/** queued=押した / handed=ボットへ渡した / proposed=案が出た / revise_queued=直し待ち / sent / dismissed / failed */
export type DioStatus = "queued" | "handed" | "proposed" | "revise_queued" | "sent" | "dismissed" | "failed";

export type DioProposal = {
  draft_id: string;
  account: string;
  from: string;
  to: string;
  subject: string;
  body: string;
  msg_ts: string;
  draft_open: string;
  note: string;
  at: string;
  /** 案を出した場所。external_thread=カードのスレッドではなく、管理会社とのやり取りのスレッドに出した */
  channel: string;
  thread_ts: string;
  external_thread: boolean;
  /** 受信した箱と差出の箱が違い、元のメールのスレッドに付かない（確認の窓に一言出す） */
  unthreaded: boolean;
};

export type DioState = {
  status: DioStatus;
  round: number;
  requested_at: string;
  channel: string;
  card_ts: string;
  thread_ts: string;
  revise_note: string;
  /** 管理会社・仲介の受信（ボタンを待たずに渡した物。#consult にカードは無い・アイテム738） */
  mgmt: boolean;
  proposal: DioProposal | null;
};

const STATUSES: DioStatus[] = ["queued", "handed", "proposed", "revise_queued", "sent", "dismissed", "failed"];

function str(v: unknown): string {
  return typeof v === "string" ? v : v == null ? "" : String(v);
}

/** payload.dio を読む（形が違う・無いは null）。 */
export function dioStateOf(payload: unknown): DioState | null {
  const d = (payload as { dio?: unknown } | null | undefined)?.dio;
  if (!d || typeof d !== "object" || Array.isArray(d)) return null;
  const o = d as Record<string, unknown>;
  const status = str(o.status) as DioStatus;
  if (!STATUSES.includes(status)) return null;
  const p = o.proposal && typeof o.proposal === "object" ? (o.proposal as Record<string, unknown>) : null;
  return {
    status,
    round: Number.isFinite(Number(o.round)) ? Number(o.round) : 0,
    requested_at: str(o.requested_at),
    channel: str(o.channel),
    card_ts: str(o.card_ts),
    thread_ts: str(o.thread_ts),
    revise_note: str(o.revise_note),
    mgmt: o.mgmt === true,
    proposal: p
      ? {
          draft_id: str(p.draft_id),
          account: str(p.account),
          from: str(p.from),
          to: str(p.to),
          subject: str(p.subject),
          body: str(p.body),
          msg_ts: str(p.msg_ts),
          draft_open: str(p.draft_open),
          note: str(p.note),
          at: str(p.at),
          channel: str(p.channel),
          thread_ts: str(p.thread_ts),
          external_thread: p.external_thread === true,
          unthreaded: p.unthreaded === true,
        }
      : null,
  };
}

/** 今たのめるか。頼めない時は理由（Slack にそのまま出す）。 */
export function dioRequestBlocker(rowStatus: string, kind: string, d: DioState | null): string {
  if (String(rowStatus || "") === "sent") return "もう返信済みです（依頼していません）";
  if (String(kind || "").toLowerCase() === "chat") return "チャットの要対応は Gmail で送れないので、依頼できません";
  if (!d) return "";
  if (d.status === "queued" || d.status === "handed") return `もう${DIO_NICKNAME}に依頼済みです。案はこのスレッドに出ます`;
  if (d.status === "revise_queued") return `${DIO_NICKNAME}が直している所です。新しい案はこのスレッドに出ます`;
  if (d.status === "proposed") return `${DIO_NICKNAME}の案がこのスレッドに出ています。そちらで 送る／直す／見送る を選んでください`;
  if (d.status === "sent") return "この案はもう送信済みです";
  return "";
}

/**
 * 案のメッセージのボタンを受けてよいか。
 * 古い案のメッセージ（直しの前の版など）のボタンでは動かさない（見た文と違う物を送らないため）。
 */
export function dioProposalBlocker(d: DioState | null, messageTs: string): string {
  if (!d || !d.proposal) return `${DIO_NICKNAME}の案が見つかりません`;
  if (d.status === "sent") return "この案はもう送信済みです（二重には送りません）";
  if (d.status === "dismissed") return "この案は見送り済みです";
  if (d.status === "revise_queued") return `${DIO_NICKNAME}が直している所です。新しい案を待ってください`;
  if (d.status !== "proposed") return "この案は今は操作できません";
  if (!d.proposal.msg_ts || d.proposal.msg_ts !== String(messageTs || "")) {
    return "これは古い案です。スレッドのいちばん新しい案で操作してください";
  }
  if (!d.proposal.body.trim()) return "案の本文が空です";
  return "";
}

/** ［送る］の直前: 要対応そのものが閉じている時は送らない（見送った後に古い案を送らない）。 */
export function dioSendRowBlocker(rowStatus: string): string {
  const st = String(rowStatus || "");
  if (st === "skipped") return "送っていません。この要対応は見送り済みです（見送った物は、ここからは送りません）";
  if (st === "done") return "送っていません。この要対応は対応済みで閉じています";
  return "";
}

const ADDR_RE = /[\w.+\-']+@[\w-]+(?:\.[\w-]+)+/g;

function addrs(text: string | null | undefined): string[] {
  return [...new Set((String(text || "").match(ADDR_RE) || []).map((a) => a.toLowerCase()))];
}

/** ［送る］の直前: 案の宛先が、元のメールの差出人と同じか。違う・確かめられない時は理由。 */
export function dioRecipientBlocker(fromEmail: string | null | undefined, to: string): string {
  const from = addrs(fromEmail);
  const dest = addrs(to);
  if (!dest.length) return "送っていません。案の宛先が読めません";
  if (!from.length) return "送っていません。元のメールの差出人が記録に無く、宛先が合っているか確かめられません";
  if (dest.length !== 1 || !from.includes(dest[0])) {
    return `送っていません。案の宛先（${dest.join(", ")}）が、元のメールの差出人（${from.join(", ")}）と違います`;
  }
  return "";
}

/** だれでも使うメールのドメイン。ここはドメインでは見ず、アドレスだけで見る。 */
const SHARED_MAIL_DOMAINS = new Set([
  "gmail.com", "googlemail.com", "yahoo.co.jp", "yahoo.com", "ymail.ne.jp", "icloud.com", "me.com", "mac.com",
  "outlook.com", "outlook.jp", "hotmail.com", "hotmail.co.jp", "live.jp", "live.com", "msn.com",
  "docomo.ne.jp", "ezweb.ne.jp", "au.com", "softbank.ne.jp", "i.softbank.jp", "nifty.com", "ocn.ne.jp",
  "biglobe.ne.jp", "so-net.ne.jp", "plala.or.jp", "aol.com", "proton.me", "protonmail.com",
]);

/** 同じ会社あての送信を見るためのドメイン（共用のメールは空＝アドレスだけで見る）。 */
export function dioWatchDomain(address: string): string {
  const dom = String(address || "").trim().toLowerCase().split("@")[1] || "";
  return dom && !SHARED_MAIL_DOMAINS.has(dom) ? dom : "";
}

export type DioMailSeen = {
  id: string;
  threadId: string;
  at: number;
  from: string;
  to: string;
  labels: string[];
  /** 見つけた箱（estate / admin） */
  box: string;
};

export type DioActivityHit = { kind: "sent" | "received"; at: number; box: string; id: string };

function touches(text: string, q: { addresses: string[]; domain: string }): boolean {
  return addrs(text).some((a) => q.addresses.includes(a) || (!!q.domain && a.endsWith(`@${q.domain}`)));
}

/**
 * 案を作った後の動き: 同じ宛先（アドレス・同じ会社のドメイン）へこちらから送った物、
 * 相手から届いた物、元のスレッドに増えた物。下書きは数えない。いちばん古い1件を返す。
 */
export function dioActivityAfter(
  seen: DioMailSeen[],
  q: { since: number; addresses: string[]; domain: string; threadIds: string[] },
): DioActivityHit | null {
  const hits: DioActivityHit[] = [];
  for (const m of seen) {
    if (!(m.at >= q.since) || m.labels.includes("DRAFT")) continue;
    const inThread = !!m.threadId && q.threadIds.includes(m.threadId);
    if (m.labels.includes("SENT")) {
      if (inThread || touches(m.to, q)) hits.push({ kind: "sent", at: m.at, box: m.box, id: m.id });
    } else if (inThread || touches(m.from, q)) {
      hits.push({ kind: "received", at: m.at, box: m.box, id: m.id });
    }
  }
  return hits.sort((a, b) => a.at - b.at)[0] || null;
}

/** 止めた理由（Slack に出す・payload.dio.send_blocked に残す）。 */
export function dioActivityReason(hit: DioActivityHit, whenLabel: string): string {
  return hit.kind === "sent"
    ? `案を作った後（${whenLabel}）に、同じ宛先へこちらからメールを送っています（${hit.box} の送信済み）`
    : `案を作った後（${whenLabel}）に、相手から新しいメールが届いています（${hit.box} の受信）`;
}

/** 確認の窓に出す一言（スレッドに付かない時だけ）。Python の写し: scripts/jarvis_mail_action_dio.py の UNTHREADED_NOTE。 */
export const DIO_UNTHREADED_NOTE = "※元のメールの続きには付かず、件名 Re: の新しいメールとして届きます（受信と差出の箱が違うため）";

type Block = Record<string, unknown>;

/** カードから［ディオに依頼］を外し、依頼済みの1行を足す（ほかのボタンはそのまま使える）。 */
export function dioRequestedCardBlocks(blocks: unknown, whenLabel: string): Block[] {
  const src = Array.isArray(blocks) ? (blocks as Block[]) : [];
  const out: Block[] = [];
  for (const b of src) {
    if (b?.type === "actions" && Array.isArray(b.elements)) {
      const els = (b.elements as Block[]).filter((e) => e?.action_id !== MA_DIO_ACTION_IDS.dio);
      if (els.length) out.push({ ...b, elements: els });
      continue;
    }
    if (b?.block_id === "ma_dio_note") continue;
    out.push(b);
  }
  out.push({
    type: "context",
    block_id: "ma_dio_note",
    elements: [
      {
        type: "mrkdwn",
        text: `🎨 ${DIO_NICKNAME}に依頼しました（${whenLabel}）。案はこのスレッドに出ます。送るのは案の［送る］を押した1通だけ`,
      },
    ],
  });
  return out;
}

function fence(body: string, n: number): string {
  const t = String(body || "").trim().replace(/```/g, "'''");
  return "```" + (t.length > n ? `${t.slice(0, n - 1)}…` : t) + "```";
}

/**
 * 案のメッセージ（scripts/jarvis_mail_action_dio.py の proposal_blocks と同じ形）。
 * 画面側は、操作の後に結果へ差し替える時に使う（done を渡すとボタンを外す）。
 */
export function dioProposalBlocks(input: {
  id: string;
  who: string;
  round: number;
  proposal: Pick<DioProposal, "to" | "from" | "subject" | "body" | "draft_open" | "note"> & { unthreaded?: boolean };
  /** 結果の1行（送信しました／見送りました／直しを依頼しました）。あればボタンを出さない */
  done?: string;
  /** 送信を止めた理由。ボタンは残す（［直す］［見送る］で進められるように） */
  notice?: string;
}): Block[] {
  const p = input.proposal;
  const head =
    `🎨 *${DIO_NICKNAME}の返信案*（${String(input.who || "").slice(0, 40)}・第${input.round || 1}案）\n` +
    `*宛先:* \`${p.to}\` · *差出人:* \`${p.from}\`\n*件名:* ${String(p.subject || "").slice(0, 120)}`;
  const blocks: Block[] = [
    { type: "section", text: { type: "mrkdwn", text: head.slice(0, 2900) } },
    { type: "section", text: { type: "mrkdwn", text: fence(p.body, 2600) } },
  ];
  if (String(p.note || "").trim()) {
    blocks.push({
      type: "context",
      elements: [{ type: "mrkdwn", text: `💬 ${DIO_NICKNAME}のメモ: ${String(p.note).trim().slice(0, 600)}` }],
    });
  }
  if (input.done) {
    blocks.push({ type: "section", text: { type: "mrkdwn", text: input.done.slice(0, 2900) } });
    return blocks;
  }
  if (input.notice) {
    blocks.push({ type: "section", text: { type: "mrkdwn", text: input.notice.slice(0, 2900) } });
  }
  const preview = p.body.trim().length > 200 ? `${p.body.trim().slice(0, 200)}…` : p.body.trim();
  const lead = `${p.to} に、この文面をそのまま送ります。` + (p.unthreaded ? `\n${DIO_UNTHREADED_NOTE}` : "");
  const elements: Block[] = [
    {
      type: "button",
      text: { type: "plain_text", text: "送る", emoji: true },
      style: "primary",
      action_id: MA_DIO_ACTION_IDS.diosend,
      value: `ma:diosend:${input.id}`,
      confirm: {
        title: { type: "plain_text", text: "この案を送信" },
        text: {
          type: "plain_text",
          text: `${lead}\n\n${preview}`.slice(0, 300),
        },
        confirm: { type: "plain_text", text: "送信する" },
        deny: { type: "plain_text", text: "やめる" },
      },
    },
    {
      type: "button",
      text: { type: "plain_text", text: "直す", emoji: true },
      action_id: MA_DIO_ACTION_IDS.diorevise,
      value: `ma:diorevise:${input.id}`,
    },
    {
      type: "button",
      text: { type: "plain_text", text: "見送る", emoji: true },
      style: "danger",
      action_id: MA_DIO_ACTION_IDS.dioskip,
      value: `ma:dioskip:${input.id}`,
    },
  ];
  if (p.draft_open) {
    elements.push({
      type: "button",
      text: { type: "plain_text", text: "Gmailで開く", emoji: true },
      url: p.draft_open,
      action_id: "mail_action_open_app",
    });
  }
  blocks.push({ type: "actions", block_id: `ma_dio_actions_${input.id.slice(0, 24)}`, elements });
  blocks.push({
    type: "context",
    elements: [
      {
        type: "mrkdwn",
        text: "送るのは［送る］→「送信する」を押したこの1通だけ。同じ文が Gmail の下書きにもあります（Gmail で直した分はここからは送りません）",
      },
    ],
  });
  return blocks;
}

/** ［直す］で開く窓。どこをどう直すかを一言もらって、ディオへ渡す。 */
export function dioReviseView(meta: { id: string; channel: string; message_ts: string }): Block {
  return {
    type: "modal",
    callback_id: MA_DIO_REVISE_CALLBACK,
    private_metadata: JSON.stringify(meta),
    title: { type: "plain_text", text: `${DIO_NICKNAME}に直しを頼む` },
    submit: { type: "plain_text", text: "頼む" },
    close: { type: "plain_text", text: "やめる" },
    blocks: [
      {
        type: "input",
        block_id: MA_DIO_REVISE_BLOCK,
        label: { type: "plain_text", text: "どこをどう直すか" },
        element: {
          type: "plain_text_input",
          action_id: MA_DIO_REVISE_INPUT,
          multiline: true,
          max_length: 1500,
          placeholder: { type: "plain_text", text: "例: もっと短く。条件の話は次回にして、まず内見の数を聞く" },
        },
      },
    ],
  };
}

export function parseDioReviseMeta(raw: string): { id: string; channel: string; message_ts: string } | null {
  try {
    const j = JSON.parse(String(raw || "")) as Record<string, unknown>;
    const id = str(j.id).trim();
    const channel = str(j.channel).trim();
    const message_ts = str(j.message_ts).trim();
    return id && channel && message_ts ? { id, channel, message_ts } : null;
  } catch {
    return null;
  }
}

export function dioReviseNoteOf(view: unknown): string {
  const values = (view as { state?: { values?: Record<string, Record<string, { value?: string }>> } } | null)?.state
    ?.values;
  return str(values?.[MA_DIO_REVISE_BLOCK]?.[MA_DIO_REVISE_INPUT]?.value).trim();
}

/**
 * 送った後にスレッドへ残す1行（12/23 松野さん決定: 管理会社とのやり取りのスレッドには「送信済み 日時・経路」を1行）。
 * 案をそのスレッドに出した時だけ使う。
 */
export function dioSentLine(whenLabel: string, from: string): string {
  return `送信済み ${whenLabel}・Gmail（${from || "差出人不明"}）・${DIO_NICKNAME}の案を松野さんが了承`;
}
