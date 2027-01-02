/**
 * 814 の「Mac の応答がない／戻った」判定（アイテム881）。
 * 同じ last_poll_at を Mac 見張り（/api/mac-watch、2回連続で知らせ）も見ているので、
 * 814 は状態を記録するだけで Slack には出さない（#ops への二重連投をやめる）。
 * Obsidian 固有の異常（未保存レビュー・Drive 未到達）は route.ts 側で今まで通り知らせる。
 */
export type PollState = "unknown" | "online" | "offline";

export type PollTransition =
  | { action: "none" }
  | { action: "init" } // unknown → online の初回。記録だけ
  | { action: "record"; next: PollState }; // 状態の変化を記録だけ（知らせない）

export function pollTransition(previous: PollState, observed: "online" | "offline"): PollTransition {
  if (observed === previous) return { action: "none" };
  if (previous === "unknown" && observed === "online") return { action: "init" };
  return { action: "record", next: observed };
}
