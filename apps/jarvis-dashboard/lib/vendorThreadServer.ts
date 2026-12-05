/**
 * 業者開拓のやり取りをスレッドで読む（サーバ側だけ・読むだけ）。
 *
 * 1. estate Gmail から、その業者アドレスとの送受信を直接読む（過去 1 年・最大 40 通）
 * 2. Gmail が読めない時は triage_items（同じ差出人の業者返信）と送信済みの下書きで代わりにする
 *
 * 表示は /partners/[name]（パートナーのやり取り）と同じ CommItem＋components/CommTimeline。
 */
import type { gmail_v1 } from "googleapis";
import type { CommItem } from "@/lib/commHistory";
import { gmailClientFromEnv } from "@/lib/gmail/clientFromEnv";
import { createServiceClient } from "@/lib/supabase/admin";
import { countMyReplies, htmlToText, isSharedSender, toCommItems, type VendorMail } from "@/lib/vendorThread";

const MAX_MESSAGES = 40;

export type VendorThreadResult = {
  items: CommItem[];
  myReplies: number;
  source: "gmail" | "triage";
  notice?: string;
  /** 共用の配信アドレス: スレッドを作らない（notice だけ出す） */
  shared?: boolean;
};

type Part = gmail_v1.Schema$MessagePart;

function header(part: Part | undefined, name: string): string {
  for (const h of part?.headers || []) {
    if ((h.name || "").toLowerCase() === name) return h.value || "";
  }
  return "";
}

function addr(raw: string): string {
  const m = raw.match(/<([^>]+)>/);
  return (m ? m[1] : raw).trim().toLowerCase();
}

function decode(data: string | null | undefined): string {
  if (!data) return "";
  try {
    return Buffer.from(data.replace(/-/g, "+").replace(/_/g, "/"), "base64").toString("utf8");
  } catch {
    return "";
  }
}

function bodyText(root: Part | undefined): string {
  const plain: string[] = [];
  const html: string[] = [];
  const stack: Part[] = root ? [root] : [];
  while (stack.length) {
    const p = stack.shift()!;
    const mime = (p.mimeType || "").toLowerCase();
    if (p.body?.data) {
      if (mime.includes("text/plain")) plain.push(decode(p.body.data));
      else if (mime.includes("text/html")) html.push(decode(p.body.data));
    }
    stack.push(...(p.parts || []));
  }
  if (plain.length) return plain.join("\n");
  return html.length ? htmlToText(html.join("\n")) : "";
}

async function fromGmail(vendorEmail: string): Promise<VendorThreadResult | { error: string }> {
  const client = gmailClientFromEnv("estate");
  if (!client.ok) return { error: "estate の Gmail トークンが無い" };
  const gmail = client.gmail;
  const prof = await gmail.users.getProfile({ userId: "me" });
  const me = String(prof.data.emailAddress || "").toLowerCase();
  const list = await gmail.users.messages.list({
    userId: "me",
    q: `(from:${vendorEmail} OR to:${vendorEmail}) newer_than:365d`,
    maxResults: MAX_MESSAGES,
  });
  const refs = list.data.messages || [];
  const mails: VendorMail[] = [];
  await Promise.all(
    refs.map(async (r) => {
      if (!r.id) return;
      const full = await gmail.users.messages.get({ userId: "me", id: r.id, format: "full" });
      const labels = new Set(full.data.labelIds || []);
      if (labels.has("DRAFT") || labels.has("SPAM") || labels.has("TRASH")) return;
      const pl = full.data.payload;
      const from = addr(header(pl, "from"));
      const rcpt = `${header(pl, "to")},${header(pl, "cc")}`.toLowerCase();
      let direction: VendorMail["direction"];
      if (from === me && rcpt.includes(vendorEmail)) direction = "outbound";
      else if (from === vendorEmail) direction = "inbound";
      else return;
      mails.push({
        id: String(full.data.id),
        at: new Date(Number(full.data.internalDate || 0)).toISOString(),
        direction,
        subject: header(pl, "subject"),
        body: bodyText(pl).slice(0, 20000),
      });
    }),
  );
  return { items: toCommItems(mails), myReplies: countMyReplies(mails), source: "gmail" };
}

/** Gmail が読めない時: 取り込み済みの業者返信（受信）と、送った下書き（送信）から組み立てる */
async function fromTriage(vendorEmail: string, notice: string): Promise<VendorThreadResult> {
  const sb = createServiceClient();
  if (!sb) return { items: [], myReplies: 0, source: "triage", notice: `${notice}。Supabase も未設定` };
  const { data } = await sb
    .from("triage_items")
    .select("id,status,subject,original_body,draft_text,received_at,updated_at,payload")
    .eq("from_email", vendorEmail)
    .order("received_at", { ascending: false })
    .limit(MAX_MESSAGES);
  const mails: VendorMail[] = [];
  for (const row of data || []) {
    const pl = (row.payload || {}) as Record<string, unknown>;
    const recv = parseJstStamp(String(row.received_at || "")) || String(row.updated_at || "");
    if (row.original_body) {
      mails.push({ id: `${row.id}:in`, at: recv, direction: "inbound", subject: row.subject || "", body: row.original_body });
    }
    const sentAt = typeof pl.vendor_reply_sent_at === "string" ? pl.vendor_reply_sent_at : typeof pl.sent_at === "string" ? pl.sent_at : "";
    if (row.status === "sent" && sentAt && row.draft_text) {
      mails.push({ id: `${row.id}:out`, at: sentAt, direction: "outbound", subject: `Re: ${row.subject || ""}`, body: row.draft_text });
    }
  }
  return {
    items: toCommItems(mails),
    myReplies: countMyReplies(mails),
    source: "triage",
    notice: `${notice}。取り込み済みの業者返信と送った返信だけで表示しています`,
  };
}

/** "2026/12/03 09:20"（JST）→ ISO */
function parseJstStamp(s: string): string {
  const m = s.match(/^(\d{4})\/(\d{2})\/(\d{2}) (\d{2}):(\d{2})/);
  if (!m) return "";
  return new Date(Date.UTC(+m[1], +m[2] - 1, +m[3], +m[4] - 9, +m[5])).toISOString();
}

export async function loadVendorThread(vendorEmail: string | null | undefined): Promise<VendorThreadResult> {
  const email = String(vendorEmail || "").trim().toLowerCase();
  if (!/^[^\s()"'<>]+@[^\s()"'<>]+$/.test(email)) {
    return { items: [], myReplies: 0, source: "triage", notice: "差出人アドレスが無い" };
  }
  if (isSharedSender(email)) {
    return {
      items: [],
      myReplies: 0,
      source: "triage",
      shared: true,
      notice: `${email} は複数の会社が使う自動配信のアドレスのため、業者ごとのやり取りは表示できません（他社のメールが混ざるため）`,
    };
  }
  try {
    const r = await fromGmail(email);
    if ("error" in r) return fromTriage(email, r.error);
    return r;
  } catch (e) {
    return fromTriage(email, `Gmail 読取失敗: ${e instanceof Error ? e.message : String(e)}`.slice(0, 120));
  }
}
