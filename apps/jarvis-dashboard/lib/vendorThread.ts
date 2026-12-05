/**
 * 業者開拓のやり取り（estate Gmail）を、パートナーのやり取り画面（/partners/[name]）と同じ
 * CommItem の形にそろえる純粋関数。読み出しは lib/vendorThreadServer.ts。
 *
 * 本文の整え方（引用・署名を省く）は scripts/jarvis_vendor_mail_text.py と同じ規則。
 * 2026-12-04 松野さん: ダッシュボードでも過去のやり取りがスレッド形式でわかるように。
 */
import type { CommItem } from "@/lib/commHistory";

export type VendorMail = {
  id: string;
  at: string; // ISO
  direction: "inbound" | "outbound";
  subject: string;
  body: string;
};

export type CleanedMail = { text: string; quotedLines: number; signatureLines: number };

const QUOTE_HEADER_RES = [
  /^\s*-{2,}\s*Original Message\s*-{2,}\s*$/i,
  /^\s*-{2,}\s*(元のメッセージ|転送されたメッセージ|Forwarded message)\s*-{2,}\s*$/i,
  /^\s*On .{4,200}wrote:\s*$/i,
  /^\s*\d{4}年\d{1,2}月\d{1,2}日.{0,40}\d{1,2}:\d{2}.{0,120}(<[^>]+@[^>]+>|@).{0,10}[:：]?\s*$/,
  /^\s*\d{4}[/-]\d{1,2}[/-]\d{1,2}.{0,40}\d{1,2}:\d{2}.{0,120}<[^>]+@[^>]+>.{0,20}[:：]\s*$/,
];
const FROM_LINE_RE = /^\s*(From|差出人|送信者)\s*[:：]/i;
const FROM_FOLLOW_RE = /^\s*(Sent|Date|To|Subject|送信日時|日時|宛先|件名)\s*[:：]/i;
const SEPARATOR_RE = /^\s*[━─—－\-=＝_＿*＊~〜・･]{8,}\s*$/;
const SIG_MARK_RE = /(TEL|ＴＥＬ|電話|〒|FAX|ＦＡＸ|URL|http|MAIL|E-mail|株式会社|有限会社|\(株\)|（株）)/i;
const SIG_MAX_LINES = 15;

/** 業者の一斉配信（メルマガ）。scripts/jarvis_kurashift_vendor_reply_triage.py の NEWSLETTER_RE と同じ */
const NEWSLETTER_RE =
  /(メルマガ|メールマガジン|配信停止|配信解除|配信を停止|バックナンバー|unsubscribe|毎号|今回の記事は|本メールでは[\s\S]{0,60}お届け)/i;

/**
 * 複数の会社が同じアドレスで送る自動配信（アットホームの noreplyto@ など）。
 * アドレスで集めると他社のメールが混ざるので、業者ごとのスレッドは作らない。
 * scripts/jarvis_vendor_thread_folder.py の SHARED_SENDER_RE と同じ。
 */
const SHARED_SENDER_RE = /^(no[-_.]?reply|do[-_.]?not[-_.]?reply)[^@]*@/i;

export function isSharedSender(email: string): boolean {
  return SHARED_SENDER_RE.test(email.trim());
}

export function isVendorNewsletter(subject: string, body: string): boolean {
  return NEWSLETTER_RE.test(`${subject || ""}\n${body || ""}`);
}

export function htmlToText(body: string): string {
  return body
    .replace(/<(script|style|head)[^>]*>[\s\S]*?<\/\1>/gi, "")
    .replace(/<br\s*\/?>/gi, "\n")
    .replace(/<\/(p|div|tr|li|h\d)>/gi, "\n")
    .replace(/<[^>]+>/g, "")
    .replace(/&nbsp;/g, " ")
    .replace(/&lt;/g, "<")
    .replace(/&gt;/g, ">")
    .replace(/&quot;/g, '"')
    .replace(/&#39;/g, "'")
    .replace(/&amp;/g, "&")
    .replace(/\n{3,}/g, "\n\n");
}

function looksHtml(body: string): boolean {
  const head = body.slice(0, 2000).toLowerCase();
  return head.includes("<html") || head.includes("<body") || (head.match(/<\/?(div|p|br|table|td|span)\b/g) || []).length >= 5;
}

function isQuoteHeader(lines: string[], i: number): boolean {
  const ln = lines[i];
  if (QUOTE_HEADER_RES.some((r) => r.test(ln))) return true;
  if (FROM_LINE_RE.test(ln)) return lines.slice(i + 1, i + 5).some((n) => FROM_FOLLOW_RE.test(n));
  return false;
}

/** 引用（過去メール）と署名を外した本文。外した行数も返す */
export function cleanMailBody(body: string | null | undefined): CleanedMail {
  let raw = String(body || "").replace(/\r\n?/g, "\n");
  if (looksHtml(raw)) raw = htmlToText(raw);
  let lines = raw.split("\n");

  let cut = lines.length;
  for (let i = 0; i < lines.length; i++) {
    if (isQuoteHeader(lines, i)) {
      cut = i;
      break;
    }
  }
  let quoted = lines.slice(cut).filter((l) => l.trim()).length;
  lines = lines.slice(0, cut);
  lines = lines.filter((l) => {
    if (/^\s*[>＞]/.test(l)) {
      quoted += 1;
      return false;
    }
    return true;
  });

  let sigCut = lines.findIndex((l) => l.trimEnd() === "--");
  if (sigCut < 0) {
    for (let i = lines.length - 1; i >= 0; i--) {
      if (!SEPARATOR_RE.test(lines[i])) continue;
      const rest = lines.slice(i + 1).filter((x) => x.trim() && !SEPARATOR_RE.test(x));
      if (rest.length && rest.length <= SIG_MAX_LINES && rest.some((x) => SIG_MARK_RE.test(x))) {
        sigCut = i;
        break;
      }
    }
  }
  let signature = 0;
  if (sigCut >= 0) {
    signature = lines.slice(sigCut).filter((l) => l.trim() && !SEPARATOR_RE.test(l)).length;
    lines = lines.slice(0, sigCut);
  }
  const text = lines.join("\n").replace(/[ \t]+\n/g, "\n").replace(/\n{3,}/g, "\n\n").trim();
  if (!text) return { text: String(body || "").trim(), quotedLines: 0, signatureLines: 0 };
  return { text, quotedLines: quoted, signatureLines: signature };
}

export function foldedNote(c: CleanedMail): string {
  const parts: string[] = [];
  if (c.quotedLines) parts.push(`過去メールの引用 ${c.quotedLines} 行`);
  if (c.signatureLines) parts.push(`署名 ${c.signatureLines} 行`);
  return parts.length ? `${parts.join("・")}を省略` : "";
}

/** 業者から最初に届いた後の、自分（estate）からの送信数。最初の問合せは数えない */
export function countMyReplies(mails: VendorMail[]): number {
  const sorted = [...mails].sort((a, b) => Date.parse(a.at) - Date.parse(b.at));
  const firstIn = sorted.find((m) => m.direction === "inbound");
  if (!firstIn) return 0;
  const t0 = Date.parse(firstIn.at);
  return sorted.filter((m) => m.direction === "outbound" && Date.parse(m.at) > t0).length;
}

/** メルマガ・二重配信を外し、新しい順の CommItem（パートナーのやり取り画面と同じ形）にする */
export function toCommItems(mails: VendorMail[]): CommItem[] {
  const seen = new Set<string>();
  const out: CommItem[] = [];
  const sorted = [...mails].sort((a, b) => Date.parse(a.at) - Date.parse(b.at));
  for (const m of sorted) {
    if (m.direction === "inbound" && isVendorNewsletter(m.subject, m.body)) continue;
    const c = cleanMailBody(m.body);
    const key = `${m.at.slice(0, 16)}|${m.direction}|${m.subject.trim()}|${c.text.slice(0, 500)}`;
    if (seen.has(key)) continue;
    seen.add(key);
    const note = foldedNote(c);
    out.push({
      id: m.id,
      party_id: null,
      channel: "gmail",
      direction: m.direction,
      occurred_at: m.at,
      subject: m.subject || null,
      summary: c.text.replace(/\s+/g, " ").slice(0, 120),
      body_text: note ? `${c.text}\n\n（${note}）` : c.text,
    });
  }
  return out.reverse();
}
