/** Slack に原文を表示する。カード側の全文は同じスレッドに分割投稿する。 */
export function originalBodyConfirmed(row: { original_body?: string | null; payload?: Record<string, unknown> | null }): boolean {
  const body = String(row.original_body || "");
  const pl = row.payload || {};
  const length = Array.from(body).length;
  if (!body.trim() || pl.original_body_truncated || pl.original_body_complete === false) return false;
  if (pl.original_body_length != null && pl.original_body_length !== length) return false;
  return !([3500, 8000].includes(length) && (pl.original_body_version !== 2 || pl.original_body_complete !== true));
}

type MailSource = { original_body?: string | null; payload?: Record<string, unknown> | null };

export function isInquiryReminder(row: MailSource): boolean {
  const reminder = row.payload?.inquiry_reminder;
  return !!reminder && typeof reminder === "object" && !Array.isArray(reminder);
}

export function mailDecisionAllowed(row: MailSource): boolean {
  return isInquiryReminder(row) || originalBodyConfirmed(row);
}

export function canReplyWithFullText(row: MailSource): boolean {
  return isInquiryReminder(row) || (originalBodyConfirmed(row) && String(row.original_body || "").length <= FULL_TEXT_MAX);
}


const SECRET_LABEL_PATTERN = String.raw`認証コード|確認コード|ワンタイム(?:パスワード|コード)?|パスワード|password\b|passcode\b|\bOTP\b|verification[ -]?code|security[ -]?code|(?:access[ _-]?)?token\b|api[ _-]?key\b|トークン|API[ 　]?キー|one[ -]?time[ -]?(?:code|password)`;
const TOKEN = String.raw`[A-Za-z0-9０-９_][A-Za-z0-9０-９_.~+/=@!#$%^&*?\-]*`;
const VALUE = String.raw`(?:[0-9０-９]+(?:[ \t　]+[0-9０-９]+)+(?![A-Za-z0-9０-９_.~+/=@!#$%^&*?\-])|${TOKEN})`;
const PREFIX = String.raw`[ \t　]*[】\]）)]?[ \t　]*(?:[（(][^）)\r\n]{0,24}[）)][ \t　]*)?(?:(?:は|is\b)[ \t　]*)?[:：=]?[ \t　]*`;
const INLINE_VALUE = new RegExp(String.raw`^${PREFIX}["'「『]?(?<value>${VALUE})`, "i");
const NEXT_VALUE = new RegExp(String.raw`^[ \t]*["'「『]?(?<value>${VALUE})["'」』]?[ \t]*$`);
const INTRO = new RegExp(String.raw`^${PREFIX}(?:(?:以下|下記|次).{0,24}|(?:as follows|below))?[。.:： \t]*$`, "i");
const REVERSE_VALUE = new RegExp(String.raw`(?<![A-Za-z0-9０-９/.\-])(?<value>[0-9０-９]+(?:[ \t　]+[0-9０-９]+)*)[ \t　]*(?:が|は)[ \t　]*$`);
const DATE = /^[0-9０-９]{1,4}[/.-][0-9０-９]{1,2}(?:[/.-][0-9０-９]{1,4})?\.?$/;
const NUMBER_UNIT = /^[ \t　]*[月年日時分秒件円桁]/;
const PROSE = new Set(["is", "are", "will", "be", "sent", "send", "separately", "provided", "available", "the", "as", "follows", "below", "please"]);

function secretKind(label: string): string {
  if (/token|key|トークン|キー/i.test(label)) return "トークン";
  if (/パスワード|password/i.test(label) && !/ワンタイム|one[ -]?time/i.test(label)) return "パスワード";
  return "認証コード";
}

export function redactCredentials(text: string): string {
  const parts = text.split(/(\r\n|\r|\n)/);
  let pending: string | null = null;
  for (let index = 0; index < parts.length; index += 2) {
    let line = parts[index];
    const protectedSpans = [...line.matchAll(/【伏せ：[^】]*】/g)].map(m => [m.index, m.index + m[0].length]);
    const labels = [...line.matchAll(new RegExp(SECRET_LABEL_PATTERN, "gi"))]
      .filter(m => !protectedSpans.some(([a, b]) => a <= m.index && m.index < b));
    const replacements: Array<{start: number; end: number; kind: string}> = [];
    if (pending && line.trim()) {
      const value = NEXT_VALUE.exec(line);
      const token = value?.groups?.value;
      if (value && token && !DATE.test(token)) {
        const start = line.indexOf(token);
        const end = start + token.length - Number(token.endsWith("."));
        parts[index] = line.slice(0, start) + `【伏せ：${pending}】` + line.slice(end);
        pending = null;
        continue;
      }
      pending = null;
    }
    for (const label of labels) {
      if (replacements.some(r => r.start <= label.index && label.index < r.end)) continue;
      const after = label.index + label[0].length;
      const tail = line.slice(after);
      const kind = secretKind(label[0]);
      const value = INLINE_VALUE.exec(tail);
      const token = value?.groups?.value;
      pending = null;
      const before = REVERSE_VALUE.exec(line.slice(0, label.index));
      if (before?.groups?.value && /^(?:です|になります|として使|としてご利用)/.test(tail) && !replacements.some(r => r.start < before.index + before.groups!.value.length && before.index < r.end)) {
        replacements.push({start: before.index, end: before.index + before.groups.value.length, kind});
      }
      if (value && token && !DATE.test(token) && !(/^[0-9０-９ \t　]+$/.test(token) && NUMBER_UNIT.test(tail.slice(value[0].length))) && (!PROSE.has(token.toLowerCase().replace(/\.$/, "")) || /[:：="'「『]/.test(value[0].slice(0, -token.length)))) {
        const start = after + value[0].length - token.length;
        replacements.push({start, end: start + token.length - Number(token.endsWith(".")), kind});
      } else if (INTRO.test(tail)) {
        pending = kind;
      }
    }
    for (const {start, end, kind} of replacements.sort((a, b) => b.start - a.start)) {
      line = line.slice(0, start) + `【伏せ：${kind}】` + line.slice(end);
    }
    parts[index] = line;
  }
  return parts.join("");
}

export const MA_FULL_CALLBACK = "mail_action_full_modal";

/** 1 ブロックに載せる字数（section 上限 3000 の手前） */
const CHUNK = 2800;
/** モーダル 1 枚に載せる本文の上限。超過時は判断を止め、カードのスレッドへ案内 */
export const FULL_TEXT_MAX = 12000;

/** 空白・改行を保ち、UTF-16 のペアを壊さず size 字以内に分ける。 */
export function splitBodyChunks(text: string, size = CHUNK, maxTotal = FULL_TEXT_MAX): {
  chunks: string[];
  truncated: boolean;
} {
  if (size < 2) throw new RangeError("size must be at least 2");
  const src = String(text || "");
  const truncated = src.length > maxTotal;
  const body = truncated ? src.slice(0, maxTotal) : src;
  const chunks: string[] = [];
  let i = 0;
  while (i < body.length) {
    // UTF-16 サロゲートペアの途中で分けない。
    let end = Math.min(i + size, body.length);
    if (end < body.length && /[\uD800-\uDBFF]/.test(body[end - 1])) end--;
    chunks.push(body.slice(i, end));
    i = end;
  }
  return { chunks, truncated };
}

function mrkdwnEscape(s: string): string {
  return String(s || "").replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");
}

/** 本文を plain_text の section に並べる（mrkdwn の * や _ で崩れないよう plain_text） */
export function bodyTextBlocks(text: string, opts: { maxTotal?: number; moreUrl?: string } = {}) {
  const { chunks, truncated } = splitBodyChunks(redactCredentials(text), CHUNK, opts.maxTotal ?? FULL_TEXT_MAX);
  const blocks: Array<Record<string, unknown>> = chunks.length
    ? chunks.map((c) => ({ type: "section", text: { type: "plain_text", text: c, emoji: false } }))
    : [{ type: "section", text: { type: "plain_text", text: "(本文なし)", emoji: false } }];
  if (truncated) {
    blocks.push({
      type: "context",
      elements: [
        {
          type: "mrkdwn",
          text: opts.moreUrl
            ? `✂️ 長いので途中まで表示しています。続きは <${opts.moreUrl}|Dashboard> で`
            : "✂️ 長いので途中まで表示しています",
        },
      ],
    });
  }
  return blocks;
}

export type FullTextMeta = { id: string; channel?: string; message_ts?: string };

export type FullTextViewInput = {
  meta: FullTextMeta;
  who: string;
  subject: string;
  from?: string;
  received?: string;
  /** "メール" / "Chatwork" / "LINE" など */
  channelLabel: string;
  body: string;
  /** メールなら「返信する」で返信モーダルへ進める */
  canReply: boolean;
  bodyConfirmed?: boolean;
  /** チャットのアプリを開く URL（任意） */
  app?: { url: string; text: string } | null;
  /** Dashboard の詳細ページ（添付・長文の続き） */
  detailUrl?: string;
};

export function buildFullTextView(input: FullTextViewInput) {
  const confirmed = input.bodyConfirmed !== false && !!input.body.trim() && input.body.length <= FULL_TEXT_MAX;
  const canReply = input.canReply && confirmed;
  const headLines = [
    `*${mrkdwnEscape(input.who).slice(0, 80)}*（${mrkdwnEscape(input.channelLabel)}）`,
    `*件名:* ${mrkdwnEscape(input.subject || "(件名なし)").slice(0, 150)}`,
  ];
  if (input.from) headLines.push(`*From:* ${mrkdwnEscape(input.from).slice(0, 120)}`);
  if (input.received) headLines.push(`*受信:* ${mrkdwnEscape(input.received).slice(0, 40)}`);
  const blocks: Array<Record<string, unknown>> = [
    { type: "section", text: { type: "mrkdwn", text: redactCredentials(headLines.join("\n")) } },
    { type: "divider" },
    ...(confirmed ? bodyTextBlocks(input.body, { moreUrl: input.detailUrl }) : [
      { type: "section", text: { type: "plain_text", text: "原文未確認（原文なし・途中切れ、またはモーダルの表示上限超過）。判断を止めています。全文はカードのスレッドで確認してください。", emoji: false } },
    ]),
    { type: "divider" },
  ];
  const elements: Array<Record<string, unknown>> = [];
  if (confirmed && input.app?.url) {
    elements.push({
      type: "button",
      text: { type: "plain_text", text: input.app.text.slice(0, 30), emoji: true },
      url: input.app.url,
      action_id: "mail_action_open_app",
    });
  }
  if (input.detailUrl) {
    elements.push({
      type: "button",
      text: { type: "plain_text", text: "添付・履歴（Dashboard）", emoji: true },
      url: input.detailUrl,
      action_id: "mail_action_open_detail",
    });
  }
  if (elements.length) blocks.push({ type: "actions", elements });
  blocks.push({
    type: "context",
    elements: [
      {
        type: "mrkdwn",
        text: !confirmed ? "原文未確認。再取得・全文確認が必要です。" : canReply
          ? "読んだら「返信する」で返信画面へ（下書き・誤字チェック・送信まで Slack で完結）。不要なら閉じてカードの「見送り」"
          : "読んだら閉じて、カードの「✍️ 返信案を作る」か「見送り」へ",
      },
    ],
  });
  return {
    type: "modal",
    callback_id: MA_FULL_CALLBACK,
    private_metadata: JSON.stringify(input.meta).slice(0, 2900),
    title: { type: "plain_text", text: confirmed ? "本文（全文）" : "原文未確認" },
    ...(canReply ? { submit: { type: "plain_text", text: "返信する" } } : {}),
    close: { type: "plain_text", text: "閉じる" },
    blocks: blocks.slice(0, 100),
  };
}
