/**
 * ［送る］の直前に、別の経路（ボットの直接の返信・Gmail）で返信済みかを見る（2026-12-29・アイテム738）。読むだけ。
 */
import { gmailClientFromEnv, hasOwnGmailToken } from "@/lib/gmail/clientFromEnv";
import { sentReplyOf, type SentMessage } from "@/lib/maMgmtRoute";
import { dioActivityAfter, type DioActivityHit, type DioMailSeen } from "@/lib/maDioRequest";

/** 返信に使う箱。両方を見る */
const SENT_ACCOUNTS = ["estate", "admin"];

export type SentReplyCheck =
  | { state: "clear" }
  | { state: "sent"; account: string; at: number; messageId: string }
  | { state: "unknown"; account: string };

/** 確かめられない箱があれば unknown（呼ぶ側は送らない。二重に送るより、もう一度押してもらう）。 */
export async function checkSentReply(q: {
  to: string[];
  since: number;
  subject: string;
  threadId?: string | null;
}): Promise<SentReplyCheck> {
  const search = `in:sent after:${Math.floor(q.since / 1000)} {${q.to.map((a) => `to:${a}`).join(" ")}}`;
  const results = await Promise.all(
    SENT_ACCOUNTS.map(async (account): Promise<SentReplyCheck> => {
      const client = hasOwnGmailToken(account) ? gmailClientFromEnv(account) : null;
      if (!client?.ok) return { state: "unknown", account };
      try {
        const list = await client.gmail.users.messages.list({ userId: "me", q: search, maxResults: 20 });
        const sent = await Promise.all(
          (list.data.messages || []).map(async (m): Promise<SentMessage> => {
            const full = await client.gmail.users.messages.get({
              userId: "me",
              id: String(m.id),
              format: "metadata",
              metadataHeaders: ["To", "Cc", "Subject"],
            });
            const h = (name: string) =>
              (full.data.payload?.headers || []).find((x) => x.name?.toLowerCase() === name)?.value || "";
            return {
              id: String(full.data.id || m.id),
              threadId: String(full.data.threadId || ""),
              at: Number(full.data.internalDate || 0),
              to: `${h("to")} ${h("cc")}`,
              subject: h("subject"),
            };
          }),
        );
        const hit = sentReplyOf(sent, q);
        return hit ? { state: "sent", account, at: hit.at, messageId: hit.id } : { state: "clear" };
      } catch {
        return { state: "unknown", account };
      }
    }),
  );
  return (
    results.find((r) => r.state === "sent") || results.find((r) => r.state === "unknown") || { state: "clear" }
  );
}

export type ActivityCheck = { state: "clear" } | { state: "hit"; hit: DioActivityHit } | { state: "unknown"; account: string };

/**
 * ［送る］の直前の見直し（2027-01-03・アイテム593）: 案を作った後に、同じ宛先（アドレス・会社のドメイン）へ
 * こちらから送った物、相手から届いた物、元のスレッドに増えた物が無いか。estate・admin の両方を読む。読むだけ。
 * 読めない箱があれば unknown（呼ぶ側は送らない。読めたことにしない）。
 */
export async function checkActivityAfterProposal(q: {
  addresses: string[];
  domain: string;
  since: number;
  /** 元のメールのスレッドと、それがある箱 */
  threadId?: string | null;
  threadAccount?: string | null;
}): Promise<ActivityCheck> {
  const who = [...q.addresses, ...(q.domain ? [q.domain] : [])];
  if (!who.length || !Number.isFinite(q.since)) return { state: "unknown", account: "宛先・案の日時" };
  const search = `after:${Math.floor(q.since / 1000)} {${who.map((a) => `to:${a} from:${a}`).join(" ")}}`;
  const threadId = String(q.threadId || "").trim();
  const threadBox = String(q.threadAccount || "").trim().toLowerCase();
  // 元のスレッドがある箱が estate・admin のどちらでもない時も、その箱を読む
  const boxes = [...new Set([...SENT_ACCOUNTS, ...(threadId && threadBox ? [threadBox] : [])])];
  const results = await Promise.all(
    boxes.map(async (account): Promise<ActivityCheck> => {
      const client = hasOwnGmailToken(account) ? gmailClientFromEnv(account) : null;
      if (!client?.ok) return { state: "unknown", account };
      try {
        const ids = new Set<string>();
        const list = await client.gmail.users.messages.list({ userId: "me", q: search, maxResults: 30 });
        for (const m of list.data.messages || []) if (m.id) ids.add(m.id);
        if (threadId && account === threadBox) {
          const t = await client.gmail.users.threads.get({ userId: "me", id: threadId, format: "minimal" });
          for (const m of t.data.messages || []) {
            if (m.id && Number(m.internalDate || 0) >= q.since) ids.add(m.id);
          }
        }
        const seen = await Promise.all(
          [...ids].map(async (id): Promise<DioMailSeen> => {
            const full = await client.gmail.users.messages.get({
              userId: "me",
              id,
              format: "metadata",
              metadataHeaders: ["From", "To", "Cc"],
            });
            const h = (name: string) =>
              (full.data.payload?.headers || []).find((x) => x.name?.toLowerCase() === name)?.value || "";
            return {
              id,
              threadId: String(full.data.threadId || ""),
              at: Number(full.data.internalDate || 0),
              from: h("from"),
              to: `${h("to")} ${h("cc")}`,
              labels: full.data.labelIds || [],
              box: account,
            };
          }),
        );
        const hit = dioActivityAfter(seen, {
          since: q.since,
          addresses: q.addresses,
          domain: q.domain,
          threadIds: threadId && account === threadBox ? [threadId] : [],
        });
        return hit ? { state: "hit", hit } : { state: "clear" };
      } catch {
        return { state: "unknown", account };
      }
    }),
  );
  return results.find((r) => r.state === "hit") || results.find((r) => r.state === "unknown") || { state: "clear" };
}
