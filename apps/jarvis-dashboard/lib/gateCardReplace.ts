/**
 * 物件進行ゲートの Yes/No ボタンを押した後の差し替え。
 *
 * 保留リマインド（1通に複数件のボタン）で1件押すと、以前はメッセージ全体を
 * 結果1行に置き換えていたため、残りの件のボタンが消えていた（2026-12-21 松野さん FB）。
 * 押した行（actions ブロック）だけを結果の1行に差し替え、他の件はそのまま残す。
 */

export type SlackBlock = Record<string, unknown>;

export type GateReplaceInput = {
  /** 押されたメッセージの blocks（payload.message.blocks） */
  messageBlocks: unknown;
  /** 押したボタンの block_id（payload.actions[0].block_id） */
  blockId: string;
  icon: string;
  title: string;
  message: string;
  jobId?: string | null;
};

/** 1件だけのカード（従来の差し替え）。行が見つからない時の代わり。 */
export function gateSingleResultBlocks(input: GateReplaceInput): SlackBlock[] {
  const { icon, title, message, jobId } = input;
  return [
    {
      type: "section",
      text: {
        type: "mrkdwn",
        text: `${icon} *${title}*\n${message}${jobId ? `\njob_id=\`${jobId}\`` : ""}`,
      },
    },
  ];
}

/**
 * 押した行だけを結果に差し替えた blocks を返す。
 * 他にボタン行が残らない（1件だけのカード）・行が見つからない時は従来どおり1件の結果にする。
 */
export function gateReplaceBlocks(input: GateReplaceInput): SlackBlock[] {
  const blocks = Array.isArray(input.messageBlocks)
    ? (input.messageBlocks as SlackBlock[])
    : [];
  const idx = input.blockId
    ? blocks.findIndex((b) => b && b.type === "actions" && b.block_id === input.blockId)
    : -1;
  if (idx < 0) return gateSingleResultBlocks(input);
  const otherActions = blocks.filter((b, i) => i !== idx && b && b.type === "actions").length;
  if (otherActions === 0) return gateSingleResultBlocks(input);
  const line = `${input.icon} ${input.title}（${input.message}）`.slice(0, 2900);
  const out = blocks.slice();
  out[idx] = {
    type: "context",
    block_id: input.blockId,
    elements: [{ type: "mrkdwn", text: line }],
  };
  return out;
}
