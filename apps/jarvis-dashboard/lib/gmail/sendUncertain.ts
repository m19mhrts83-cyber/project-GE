/** Gmail へ送る要求を出した後、送れたか分からない（返事なし・5xx・id なし）。送り直してはいけない（アイテム835）。 */
export class SendUncertainError extends Error {
  constructor() {
    super("Gmail の返事を受け取れず、送れたか確かめられていません。相手に届いている場合があるので、送り直さないでください");
    this.name = "SendUncertainError";
  }
}

/** Gmail がはっきり断った（4xx。408 を除く）時だけ「送っていない」と言える */
export function refusedByGmail(e: unknown): boolean {
  const x = e as { response?: { status?: unknown }; status?: unknown; code?: unknown } | null;
  const s = Number(x?.response?.status ?? x?.status ?? x?.code);
  return s >= 400 && s < 500 && s !== 408;
}

export const SENT_BUT_NOT_SAVED = "送信はできましたが、送信済みの記録に失敗しました。もう一度送らないでください";
