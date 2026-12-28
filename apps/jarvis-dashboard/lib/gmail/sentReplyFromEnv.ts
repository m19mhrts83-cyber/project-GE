/**
 * ［送る］の直前に、別の経路（ボットの直接の返信・Gmail）で返信済みかを見る（2026-12-29・アイテム738）。読むだけ。
 */
import { gmailClientFromEnv, hasOwnGmailToken } from "@/lib/gmail/clientFromEnv";
import { sentReplyOf, type SentMessage } from "@/lib/maMgmtRoute";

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
