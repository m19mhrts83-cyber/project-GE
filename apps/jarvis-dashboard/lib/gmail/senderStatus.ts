/**
 * 送信元ごとに「本当にその名義で送れるか」を確かめる（AI は使わない・Gmail の getProfile だけ）。
 * 返信欄を開いたときに呼ぶ。10 分だけ覚えておく。トークン値はログにも返り値にも出さない。
 */
import { gmailClientFromEnv, hasOwnGmailToken } from "@/lib/gmail/clientFromEnv";
import { SENDER_KEYS, markDuplicateSenders, type SenderKey, type SenderStatus } from "./senderAccounts";

const TTL_MS = 10 * 60_000;
let cache: { at: number; list: SenderStatus[] } | null = null;

async function checkOne(key: SenderKey): Promise<SenderStatus> {
  if (!hasOwnGmailToken(key)) return { key, ok: false, reason: `${key} の送信トークンが未設定です` };
  const client = gmailClientFromEnv(key);
  if (!client.ok) return { key, ok: false, reason: "送信の設定が足りません" };
  try {
    const p = await client.gmail.users.getProfile({ userId: "me" });
    return { key, ok: true, email: String(p.data.emailAddress || "").toLowerCase() || undefined };
  } catch (e) {
    const msg = (e instanceof Error ? e.message : String(e)).toLowerCase();
    const reason =
      msg.includes("invalid_grant") || msg.includes("invalid_rapt")
        ? `${key} のトークンが失効しています（再同意が必要）`
        : `${key} の Gmail に接続できません`;
    return { key, ok: false, reason };
  }
}

export async function senderStatuses(force = false): Promise<SenderStatus[]> {
  if (!force && cache && Date.now() - cache.at < TTL_MS) return cache.list;
  const list = markDuplicateSenders(await Promise.all(SENDER_KEYS.map((k) => checkOne(k))));
  cache = { at: Date.now(), list };
  return list;
}
