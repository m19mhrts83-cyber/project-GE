/**
 * Slack の生の書き方（<@U…>・<#C…|名前>・<https://…|文字>・<!here>・&amp;）を、画面で読める文にする。
 * 表示専用。保存する値・送る値・キー・検索に使う元の文には使わない。
 */

/** 呼び名の正本は docs/AIエージェントチーム/62_ の「Slack で呼ぶ名前」。ボットが増えたらここにも足す */
const NAMES: Record<string, string> = {
  U0CLH5AARJT: "シャア大佐",
  U0CL28WBAA2: "こんぶ隊長",
  U0CKVN9L2BC: "ラス隊長",
  U0CLCPC7XU7: "ペド隊長",
  U0CL1QRK0SV: "ラコ隊長",
  U0CM0MLFBGT: "番頭さん",
  U0C7X79N4P7: "松野さん",
};

export const CALL_ONLY = "（呼びかけだけ）";

const ENTITIES: Record<string, string> = { "&lt;": "<", "&gt;": ">", "&amp;": "&" };

/** 呼びかけ（人・グループ・全体）1つ分 */
const MENTION = "<(?:@[UW][A-Z0-9]+|!(?:here|channel|everyone)|!subteam\\^[A-Z0-9]+)(?:\\|[^<>]*)?>";
const LEAD_MENTIONS = new RegExp(`^(?:\\s|[、,，:：]|${MENTION})+`);

function token(inner: string): string {
  const bar = inner.indexOf("|");
  const head = bar < 0 ? inner : inner.slice(0, bar);
  const label = bar < 0 ? "" : inner.slice(bar + 1);
  if (head.startsWith("@")) return `@${NAMES[head.slice(1)] ?? "メンバー"}`;
  if (head.startsWith("#")) return `#${label || "チャンネル"}`;
  if (head.startsWith("!subteam^")) return label ? `@${label.replace(/^@/, "")}` : "@グループ";
  if (head.startsWith("!date^")) return label || "日時";
  if (head.startsWith("!")) return `@${head.slice(1)}`;
  return label || head.replace(/^mailto:/, "");
}

/** 途中の呼びかけ・チャンネル・リンク・記号を読める形にする。ふつうの文は変わらない */
export function readableSlack(text: string): string {
  return (
    text
      .replace(/<((?:[@#!]|https?:|mailto:)[^<>]*)>/g, (_, inner: string) => token(inner))
      // 元の文が途中で切られて閉じていないもの（例: <@U0CL…）は落とす
      .replace(/<(?:[@#!]|https?:)[^<>\n…」]*(?=…|」|\n|$)/g, "")
      .replace(/&(?:lt|gt|amp);/g, (e) => ENTITIES[e])
  );
}

/** 先頭の呼びかけを外して読める文にする。呼びかけしか無ければ「（呼びかけだけ）」 */
export function slackTitle(text: string): string {
  const body = text.replace(LEAD_MENTIONS, "");
  const out = readableSlack(body).trim();
  if (out && out !== "…") return out;
  return text.trim() ? CALL_ONLY : "";
}

/**
 * お題（312）の短い題名。「[Slack #名前 11/2 00:38・依頼] 本文\n既存：…」の本文の1行目を使う。
 * 本文が呼びかけだけなら、札どうしを見分けられるようにチャンネルと日時を添える（添えた分は切らない）。
 */
export function topicHeadline(topicText: string, max: number): string {
  const head = topicText.match(/^\[([^\]]*)\]\s*/);
  const body = topicText.slice(head?.[0].length ?? 0).split(/\n(?:既存|相手)：/)[0];
  const line =
    body
      .replace(LEAD_MENTIONS, "")
      .split("\n")
      .map((l) => readableSlack(l.replace(LEAD_MENTIONS, "")).trim())
      .find((l) => l && l !== "…") ?? "";
  const main = line.replace(/^(todoist(へ|に)?(追加し|入れ)て(おいて|ください)?[。、,\s]*|起票して[。、,\s]*)/i, "");
  if (!main) {
    const from = (head?.[1] ?? "").split("・")[0].replace(/^Slack\s+/, "").trim();
    return from ? `${CALL_ONLY}${from}` : CALL_ONLY;
  }
  const chars = Array.from(main);
  return chars.length > max ? `${chars.slice(0, max).join("")}…` : main;
}
