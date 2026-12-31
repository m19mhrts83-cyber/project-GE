/** 返信欄に出す、承認の版（version 0 は直接の送信）の状態。送った・送れたか不明の時に「まだ送っていません」と言わない（アイテム835） */
export function approvalNote(a: { version: number; state: string }): { text: string; locked: boolean } {
  const v = a.version ? `v${a.version}` : "この返信";
  switch (a.state) {
    case "waiting":
      return { text: `${v}（承認待ち）。まだ送っていません。`, locked: false };
    case "pressed":
      return { text: `${v} は承認画面で押されました。これから送ります。ここからは送らないでください。`, locked: true };
    case "sending":
      return { text: `${v} を送っている途中です。ここからは送らないでください。`, locked: true };
    case "unknown":
      return { text: `${v} は、送れたか確かめられていません。相手に届いている場合があります。確かめが済むまで、送り直さないでください。`, locked: true };
    default:
      return { text: `${v} の状態を確かめられません。画面を開き直すまで、送らないでください。`, locked: true };
  }
}
