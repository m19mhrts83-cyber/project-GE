/**
 * お礼・了解だけのメールか（アイテム826・756 の続き）。当たった時は下書きを自動で始めない（手で始めるボタンは残す）。
 * 迷う物は false（今までどおり自動で始める）。質問・依頼・期限らしい言葉が1つでもあれば false。
 */
const QUOTE = /^(?:\s*[>＞]|\s*-{2,}\s*(?:original message|元のメッセージ|転送)|\s*(?:from|差出人)\s*[:：]|\s*on .+wrote:|\s*20\d{2}[年\/-].+[:：]\s*$)/i;
const SIGN = /^\s*(?:[-─━=＝*＊_~～]{3,}|〒|tel|fax|e?-?mail|https?:)/i;
const THANKS = /[^。\n]*(?:ありがとう(?:ございます|ございました)?|有難うございま(?:す|した)|感謝(?:いた|申し上げ)|お礼申し上げ)[^。\n]*/g;
const ACK = /かしこまりました|承知(?:いた|致)?しました|了解(?:いた|致)?しました|承りました/;
const ASK = /[?？]|ください|下さい|お願い(?:でき|した[いく]|があ)|(?:を|で|に|の(?:ほど|程)?)お願い|いただけ(?:ます|ない|れば|ると)|頂け(?:ます|ない|れば|ると)|幸いです|でしょうか|ますか|ませんか|までに|期限|締切|至急|ご返信|ご回答|ご返答|お知らせ|ご確認|ご検討|ご用意|ご準備|添付|見積|請求|振込|入金|必要|不足|変更|訂正|ただし|なお|また、/;

/** お礼・了解・挨拶・宛名・名乗りとして数えない文。残りが短ければ「お礼・了解だけ」とみなす */
const POLITE = /ありがとう|有難う|感謝|お礼申し上げ|かしこまりました|承知|了解|承りました|お世話に|お疲れ|おはよう|こんにちは|こんばんは|よろしく|宜しく/;
const NAME_LINE = /(?:様|さん|御中)[、,\s]*$|と申します/;
const MAX_REST = 20;

export function mainText(body: string): string {
  const out: string[] = [];
  const text = body.replace(/<summary>[\s\S]*?<\/summary>/gi, "").replace(/<[^>\n]+>/g, "").replace(/^\s*20\d{2}[年/-]\d+[月/-]\d+日?\s+\d+:\d+\s+\S+/gm, "").replace(/\r\n?/g, "\n").trim();
  for (const line of text.split("\n")) {
    if (QUOTE.test(line) || SIGN.test(line)) break;
    out.push(line);
  }
  return out.join("\n").trim();
}

export function isCourtesyOnly(body: string | null | undefined): boolean {
  const text = mainText(String(body || ""));
  if (!text || text.length > 200) return false;
  const thanks = text.match(THANKS) ?? [];
  if (!thanks.length && !ACK.test(text)) return false;
  // お礼の文の中の「ご確認いただきありがとう」などは依頼ではない。ただし、お礼の文に質問が混ざる時は依頼とみなす
  if (thanks.some((s) => /[?？]|でしょうか|ますか/.test(s))) return false;
  if (ASK.test(text.replace(THANKS, ""))) return false;
  // 用件（日程の変更・振込の予定など）が残っていれば、お礼が付いていても用件のあるメール
  const lines = text.split("\n").map((l) => l.trim()).filter(Boolean);
  // 末尾の名乗り（会社名・氏名。句点の無い短い行）は2行まで外す
  for (let i = 0; i < 2 && lines.length > 1 && lines.at(-1)!.length <= 25 && !/[。！!]/.test(lines.at(-1)!) && !POLITE.test(lines.at(-1)!); i++) lines.pop();
  const rest = lines
    .filter((l) => !NAME_LINE.test(l))
    .flatMap((l) => l.split(/[。！!]/))
    .filter((s) => !POLITE.test(s))
    .join("")
    .replace(/[\s、,]/g, "");
  return rest.length <= MAX_REST;
}
