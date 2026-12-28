/** 控え先の判定だけを行う。認証・送信は行わない。 */
export const ARCHIVE_BCC = "admin@livingsupport-matsu.co.jp"; // public-ok: 本人指定の業務メール控え先

function addresses(value: string): string[] {
  return (value.match(/(?:"(?:\\.|[^"\\])*"|[^,])+/g) || []).flatMap((part) => {
    part = part.replace(/"(?:\\.|[^"\\])*"/g, "");
    const angle = part.match(/<([^<>]+)>/);
    const addr = angle ? angle[1] : part.replace(/"(?:\\.|[^"\\])*"/g, "").trim();
    return [addr.trim().toLowerCase()];
  });
}

export function archiveBcc(account: string, to: string, cc = "", bcc = ""): string {
  if (!["estate"].includes(account.toLowerCase())) return bcc;
  if ([to, cc, bcc].flatMap(addresses).includes(ARCHIVE_BCC)) return bcc;
  return [bcc, ARCHIVE_BCC].filter(Boolean).join(", ");
}

/** 承認済みの保存下書きは変更せず、控えが無ければ再確認へ戻す。 */
export function assertDraftArchiveBcc(account: string, mime: string): void {
  const headers = mime.split(/\r?\n\r?\n/, 1)[0].replace(/\r?\n[ \t]+/g, " ");
  const values = (name: string) => [...headers.matchAll(new RegExp(`^${name}:([^\\r\\n]*)`, "gim"))].map((m) => m[1]).join(", ");
  const bcc = values("bcc");
  if (archiveBcc(account, values("to"), values("cc"), bcc) !== bcc) {
    throw new Error("archive_bcc_missing: 控え先を含む下書きを作り直し、送信前に再確認してください。");
  }
}
