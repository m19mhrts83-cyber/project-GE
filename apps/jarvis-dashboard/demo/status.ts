/** 状態の言い換えと色（社員ページ app/agent-team/[id]/page.tsx と同じ言葉） */
export const STATUS_PLAIN: Record<string, string> = {
  候補: "まだ案",
  設計中: "作っている途中",
  運用確認: "試運転中",
  運用: "動いている",
  停止: "止めている",
};
export const STATUS_TONE: Record<string, string> = { 運用: "run", 運用確認: "trial", 設計中: "build", 候補: "idea", 停止: "stop" };
export const IMPL_TONE: Record<string, string> = { 実装済: "done", 一部: "part", 手動: "manual", 未実装: "todo", 未確認: "unk" };
export const ACTOR_WORD: Record<string, string> = { 人: "人", AI: "AI", プログラム: "決まった手順", 外部サービス: "外のサービス", 未確認: "確かめていない" };
